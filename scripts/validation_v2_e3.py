"""E3 (validation v2): agentic multi-hop E2E, decisive experiment.

Arms: native tools only; native + Colmena curated MCP; native +
@sdsrs/code-graph MCP (pinned version). Same model (manifest protocol),
temperature 0, 3 repetitions per task/arm, max 12 turns. Scoring per
preregistered task rules from the frozen manifest (sha256 verified
before any model call). Runs append JSONL records and are resumable.

Reproduce:
  python scripts/validation_v2_e3.py --manifest docs/validation/v2/e3_task_manifest.json \
    --repo click=/path/click --repo zod=/path/zod ... \
    --out docs/validation/v2/e3_runs.jsonl
API keys come from NVIDIA_API_KEY* env vars and are never written out.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import benchmark_llm_e2e as smoke  # noqa: E402

SEED_VALUES = [0, 1, 2]


def _chat(key, model, messages, tools, max_tokens, seed):
    url = os.environ.get(
        "NVIDIA_CHAT_URL", "https://integrate.api.nvidia.com/v1/chat/completions"
    )
    body: dict[str, Any] = {
        "model": model, "messages": messages, "temperature": 0,
        "max_tokens": max_tokens,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    seed_sent = False
    if seed is not None:
        body["seed"] = seed
        seed_sent = True
    for attempt_seed in ([seed] if seed_sent else [None]) + ([None] if seed_sent else []):
        payload = dict(body)
        if attempt_seed is None:
            payload.pop("seed", None)
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as response:
                return json.load(response), attempt_seed is not None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "ignore")[:200]
            if attempt_seed is not None and exc.code == 400:
                continue  # provider rejected seed: retry without (recorded)
            raise RuntimeError(f"chat HTTP {exc.code}: {detail}") from exc
    raise RuntimeError("chat failed")


def _extract_json(text: str) -> dict | None:
    if not text:
        return None
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(text[start:i + 1])
                    return obj if isinstance(obj, dict) else None
                except ValueError:
                    return None
    return None


def _norm(p: str) -> str:
    return str(p).replace("\\", "/").lstrip("./")


def score_task(task: dict, answer: dict | None) -> dict:
    cat = task["category"]
    gt = task["ground_truth"]
    if answer is None:
        return {"success": False, "parse_error": True}
    if cat in ("blast_radius", "pr_risk"):
        pred = {_norm(f) for f in answer.get("files", []) if isinstance(f, str)}
        truth = {_norm(f) for f in gt["files"]}
        tp = len(pred & truth)
        precision = tp / len(pred) if pred else 0.0
        recall = tp / len(truth) if truth else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        return {"success": f1 >= 0.5, "precision": precision, "recall": recall, "f1": f1,
                "predicted_n": len(pred), "gt_n": len(truth)}
    if cat == "test_selection":
        pred = {_norm(f) for f in answer.get("test_files", []) if isinstance(f, str)}
        truth = {_norm(f) for f in gt["test_files"]}
        tp = len(pred & truth)
        recall = tp / len(truth) if truth else 0.0
        precision = tp / len(pred) if pred else 0.0
        return {"success": recall >= 0.8, "precision": precision, "recall": recall,
                "predicted_n": len(pred), "gt_n": len(truth)}
    if cat == "trivial_lookup":
        pred = _norm(answer.get("file", ""))
        truth = _norm(gt["file"])
        return {"success": pred == truth, "predicted": pred, "expected": truth}
    return {"success": False, "unknown_category": cat}


async def answer_task(key, model, repo: Path, task, session, tool_defs, seed, max_steps, max_tokens):
    messages = [
        {"role": "system", "content": (
            "You are a coding agent answering questions about the target repository. "
            "Use tools when useful; finish with a concise final answer containing "
            "ONLY the JSON object the question asks for."
        )},
        {"role": "user", "content": task["prompt"]},
    ]
    native_names = {"list_files", "grep_files", "read_file"}
    total_prompt = total_completion = 0
    tool_calls_log: list[str] = []
    started = time.perf_counter()
    final = ""
    steps = 0
    seed_sent_any = False
    for step in range(1, max_steps + 1):
        steps = step
        response, sent = await asyncio.to_thread(
            _chat, key, model, messages, tool_defs, max_tokens, seed
        )
        seed_sent_any = seed_sent_any or sent
        usage = response.get("usage") or {}
        total_prompt += int(usage.get("prompt_tokens", 0) or 0)
        total_completion += int(usage.get("completion_tokens", 0) or 0)
        message = response["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            final = str(message.get("content") or "")
            break
        assistant_msg: dict[str, Any] = {
            "role": "assistant", "content": message.get("content"), "tool_calls": calls,
        }
        if message.get("reasoning_content"):
            assistant_msg["reasoning_content"] = message["reasoning_content"]
        messages.append(assistant_msg)
        for call in calls:
            fn = call.get("function") or {}
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            tool_calls_log.append(name)
            if name in native_names:
                output = smoke._run_native(repo, name, args)
            elif session is not None:
                try:
                    result = await session.call_tool(name, args)
                    output = "\n".join(
                        item.text for item in result.content if hasattr(item, "text")
                    )
                except Exception as exc:
                    output = f"error: {type(exc).__name__}: {exc}"
            else:
                output = "error: tool unavailable"
            messages.append({
                "role": "tool", "tool_call_id": call.get("id", ""),
                "content": output[:6000],
            })
    parsed = _extract_json(final)
    scored = score_task(task, parsed)
    return {
        "task_id": task["id"], "category": task["category"], "repo": task["repo"],
        "seed": seed, "seed_sent": seed_sent_any,
        "success": scored.get("success", False),
        "score": scored,
        "steps_turns": steps,
        "tool_calls": tool_calls_log,
        "prompt_tokens": total_prompt,
        "completion_tokens": total_completion,
        "total_tokens": total_prompt + total_completion,
        "elapsed_s": round(time.perf_counter() - started, 2),
        "answer_excerpt": final[:400],
    }


async def run_repo_arm(key, model, repo, tasks, arm, seeds, max_steps, max_tokens, emit, budget):
    """Run all (task, seed) for one repo+arm. emit(record)->bool keep_going."""
    if arm == "native":
        tools = smoke._native_tool_schemas()
        for task in tasks:
            for seed in seeds:
                if not await emit(key, model, repo, task, None, tools, seed, arm, max_steps, max_tokens, budget):
                    return False
        return True
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if arm == "colmena":
        env = dict(os.environ)
        env.pop("COLMENA_MCP_FULL", None)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        env["COLMENA_TARGET_REPO"] = str(repo)
        params = StdioServerParameters(
            command=sys.executable, args=["-P", "-m", "app.mcp_server_full"],
            cwd=str(repo), env=env,
        )
    elif arm == "codegraph":
        cmd = os.environ.get("CODE_GRAPH_BIN", "npx")
        args = ["-y", "@sdsrs/code-graph@0.205.0"] if cmd == "npx" else []
        params = StdioServerParameters(command=cmd, args=args, cwd=str(repo), env=dict(os.environ))
    else:
        raise ValueError(arm)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            mcp_tools = (await session.list_tools()).tools
            tools = smoke._native_tool_schemas() + [smoke._mcp_tool_to_openai(t) for t in mcp_tools]
            print(f"  arm={arm} repo={repo.name} tools={len(tools)}", flush=True)
            for task in tasks:
                for seed in seeds:
                    if not await emit(key, model, repo, task, session, tools, seed, arm, max_steps, max_tokens, budget):
                        return False
    return True


def aggregate(records: list[dict]) -> dict:
    by_arm_cat: dict[tuple, list[dict]] = {}
    for r in records:
        by_arm_cat.setdefault((r["arm"], r["category"]), []).append(r)
    summary = {}
    for (arm, cat), rows in sorted(by_arm_cat.items()):
        summary[f"{arm}:{cat}"] = {
            "n": len(rows),
            "success_rate": round(statistics.mean(1.0 if r["success"] else 0.0 for r in rows), 4),
            "mean_total_tokens": round(statistics.mean(r["total_tokens"] for r in rows), 1),
            "mean_turns": round(statistics.mean(r["steps_turns"] for r in rows), 2),
            "mean_elapsed_s": round(statistics.mean(r["elapsed_s"] for r in rows), 2),
        }
    # paired deltas on multi-hop (task, seed) present in both arms
    def paired(arm_a, arm_b, key_fn):
        idx_a = {(r["task_id"], r["seed"]): r for r in records if r["arm"] == arm_a and r["category"] != "trivial_lookup"}
        idx_b = {(r["task_id"], r["seed"]): r for r in records if r["arm"] == arm_b and r["category"] != "trivial_lookup"}
        tasks = sorted({t for t, _s in idx_a} & {t for t, _s in idx_b})
        deltas = []  # per-task mean delta
        for t in tasks:
            ds = [key_fn(idx_a[(t, s)]) - key_fn(idx_b[(t, s)]) for (tt, s) in idx_a if tt == t and (tt, s) in idx_b]
            if ds:
                deltas.append(statistics.mean(ds))
        if not deltas:
            return {"n_tasks": 0}
        rng = random.Random(20261218)
        reps = sorted(
            statistics.mean(deltas[rng.randrange(len(deltas))] for _ in range(len(deltas)))
            for _ in range(10000)
        )
        return {
            "n_tasks": len(deltas),
            "mean_delta": round(statistics.mean(deltas), 4),
            "ci95": [reps[int(0.025 * len(reps))], reps[int(0.975 * len(reps)) - 1]],
        }

    def success_rate(arm):
        rows = [r for r in records if r["arm"] == arm and r["category"] != "trivial_lookup"]
        return statistics.mean(1.0 if r["success"] else 0.0 for r in rows) if rows else None

    tok = paired("native", "colmena", lambda r: float(r["total_tokens"]))
    turns = paired("native", "colmena", lambda r: float(r["steps_turns"]))
    def _mean(rows, key):
        return statistics.mean(r[key] for r in rows) if rows else 0

    native_mh = [r for r in records if r["arm"] == "native" and r["category"] != "trivial_lookup"]
    colmena_mh = [r for r in records if r["arm"] == "colmena" and r["category"] != "trivial_lookup"]
    base_tok = _mean(native_mh, "total_tokens")
    col_tok = _mean(colmena_mh, "total_tokens")
    base_turns = _mean(native_mh, "steps_turns")
    col_turns = _mean(colmena_mh, "steps_turns")
    return {
        "by_arm_category": summary,
        "gate_G3": {
            "token_reduction_pct_vs_native": (
                round(100.0 * (base_tok - col_tok) / base_tok, 2) if base_tok else None),
            "turn_reduction_pct_vs_native": (
                round(100.0 * (base_turns - col_turns) / base_turns, 2) if base_turns else None),
            "success_native_multihop": success_rate("native"),
            "success_colmena_multihop": success_rate("colmena"),
            "success_codegraph_multihop": success_rate("codegraph"),
            "paired_token_delta_native_minus_colmena": tok,
            "paired_turn_delta_native_minus_colmena": turns,
            "hypothesis": "tokens -30% and turns -25% with success non-inferior (10pp margin)",
        },
    }


async def amain(args) -> int:
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    expected_sha = manifest.pop("manifest_sha256", None)
    recomputed = hashlib.sha256(
        json.dumps(manifest, indent=2, sort_keys=True).encode()
    ).hexdigest()
    if expected_sha and recomputed != expected_sha:
        print(f"WARNING manifest sha mismatch: recorded={expected_sha} recomputed={recomputed}")
    else:
        print(f"manifest sha OK: {recomputed[:12]}")
    repos = {}
    for spec in args.repo:
        n, p = spec.split("=", 1)
        repos[n] = Path(p).expanduser().resolve()
    key = smoke._api_key()
    model = manifest.get("model_protocol", {}).get("model", "stepfun-ai/step-5-preview")
    out_path = Path(args.out)
    done: dict[tuple, dict] = {}
    if out_path.is_file():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                done[(r["task_id"], r["arm"], r["seed"])] = r
    total_spent = sum(r["total_tokens"] for r in done.values())
    print(f"resuming: {len(done)} records done, tokens so far {total_spent}")

    async def emit(key_, model_, repo, task, session, tools, seed, arm, max_steps, max_tokens, budget):
        nonlocal total_spent
        k = (task["id"], arm, seed)
        if k in done:
            return True
        if budget and total_spent >= budget:
            print(f"BUDGET STOP at {total_spent} tokens")
            return False
        # arm guard: native tasks only with native session handled by caller loop shape
        rec = await answer_task(key_, model_, repo, task, session, tools, seed, max_steps, max_tokens)
        rec["arm"] = arm
        total_spent += rec["total_tokens"]
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        done[k] = rec
        print(f"  {arm} {task['id']} seed={seed} success={rec['success']} "
              f"tok={rec['total_tokens']} turns={rec['steps_turns']} (cum {total_spent})", flush=True)
        return True

    seeds = SEED_VALUES[: args.seeds]
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    stop = False
    for repo_name, repo in repos.items():
        tasks = [t for t in manifest["tasks"] if t["repo"] == repo_name]
        if args.only_category:
            tasks = [t for t in tasks if t["category"] in args.only_category]
        for arm in arms:
            if stop:
                break
            ok = await run_repo_arm(
                key, model, repo, tasks, arm, seeds,
                args.max_steps, args.max_tokens, emit, args.max_total_tokens,
            )
            stop = not ok
    records = list(done.values())
    agg = aggregate(records)
    summary_path = out_path.with_suffix(".summary.json")
    summary_path.write_text(json.dumps({
        "manifest_sha256": recomputed,
        "model": model,
        "total_tokens_spent": sum(r["total_tokens"] for r in records),
        "n_records": len(records),
        **agg,
    }, indent=2), encoding="utf-8")
    print("wrote", summary_path)
    print(json.dumps(agg["gate_G3"], indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--repo", action="append", required=True)
    ap.add_argument("--arms", default="native,colmena,codegraph")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--max-steps", type=int, default=12)
    ap.add_argument("--max-tokens", type=int, default=2000)
    ap.add_argument("--max-total-tokens", type=int, default=0, help="0 = unlimited")
    ap.add_argument("--only-category", action="append", default=[])
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    return asyncio.run(amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
