"""E3 (validation v2): agentic multi-hop E2E via OpenCode CLI.

Agent: bundled opencode CLI (`run --format json`) with model
opencode-go/deepseek-v4.1-flash (per campaign decision 2026-12-18;
replaces the NVIDIA Step-5 protocol in the frozen manifest — tasks and
scoring rules unchanged, recorded in DEVIATIONS.md). All arms use the
same CLI build agent and native tools; arms differ ONLY by attached
MCP servers (per-arm OPENCODE_CONFIG_DIR prepared by this harness):
  native     -> no MCP servers
  colmena    -> Colmena curated MCP server
  codegraph  -> @sdsrs/code-graph@0.205.0 MCP server (pre-indexed)

Tokens/turns are summed from CLI step_finish events. 3 repetitions per
task/arm (the CLI exposes no seed; repetitions are recorded as such).
Runs append JSONL and are resumable. Manifest sha256 is verified
before any model call.

Reproduce:
  python scripts/validation_v2_e3.py --manifest docs/validation/v2/e3_task_manifest.json \
    --repo click=/path/click ... --arms native,colmena,codegraph \
    --max-total-tokens 6000000 \
    --out docs/validation/v2/e3_runs.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "opencode-go/deepseek-v4.1-flash"
REPETITIONS = 3


def _validate_codegraph_preindex(repo: Path) -> dict:
    """E3b: the E3 code-graph arm was invalid (preindex silently failed).
    Run the indexer and verify a non-trivial DB exists before any task."""
    info = _preindex_codegraph(repo)
    db = repo / ".code-graph" / "index.db"
    size = db.stat().st_size if db.is_file() else 0
    info["db_path"] = str(db)
    info["db_bytes"] = size
    info["valid"] = bool(size > 100_000 and info.get("returncode") == 0)
    return info


def _cli_bin() -> str:
    env_bin = os.environ.get("OPENCODE_CLI_BIN")
    if env_bin:
        return env_bin
    return str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "@opencode-aidesktop" / "resources" / "opencode-cli.exe")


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
    if cat == "freshness":
        # K2: success = stale flagged in answer OR new-caller file included
        # after the drill edit (harness records which branch fired).
        pred = {_norm(f) for f in answer.get("files", []) if isinstance(f, str)}
        truth = {_norm(f) for f in gt.get("files", [])}
        stale_flag = bool(answer.get("stale") or answer.get("index_stale"))
        new_caller = _norm(gt.get("stale_file", "")) in pred
        base_ok = pred.issubset(truth | {_norm(gt.get("stale_file", ""))})
        return {
            "success": bool(stale_flag or new_caller) and base_ok,
            "stale_flagged": stale_flag,
            "new_caller_included": new_caller,
            "predicted_n": len(pred),
        }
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


def _arm_config_dir(base: Path, repo: Path, arm: str, cli_bin: str) -> Path:
    cfg = base / f"cfg_{repo.name}_{arm}"
    cfg.mkdir(parents=True, exist_ok=True)
    config: dict[str, Any] = {"mcp": {"servers": {}}}
    if arm == "colmena":
        config["mcp"]["servers"]["colmena"] = {
            "type": "local",
            "command": [sys.executable, "-P", "-m", "app.mcp_server_full"],
            "environment": {
                "PYTHONPATH": str(ROOT),
                "COLMENA_TARGET_REPO": str(repo),
            },
        }
    elif arm == "colmena-minimal":
        config["mcp"]["servers"]["colmena"] = {
            "type": "local",
            "command": [sys.executable, "-P", "-m", "app.mcp_server_full"],
            "environment": {
                "PYTHONPATH": str(ROOT),
                "COLMENA_TARGET_REPO": str(repo),
                "COLMENA_MCP_PROFILE": "minimal",
            },
        }
    elif arm == "codegraph":
        config["mcp"]["servers"]["code-graph"] = {
            "type": "local",
            "command": ["npx", "-y", "@sdsrs/code-graph@0.205.0"],
        }
    (cfg / "opencode.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    return cfg


def _preindex_codegraph(repo: Path) -> dict:
    started = time.perf_counter()
    try:
        r = subprocess.run(
            ["npx", "-y", "@sdsrs/code-graph@0.205.0", "incremental-index", "--json"],
            cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=1800,
        )
        return {"returncode": r.returncode, "seconds": round(time.perf_counter() - started, 1),
                "stdout_tail": (r.stdout or "")[-300:], "stderr_tail": (r.stderr or "")[-300:]}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}", "seconds": round(time.perf_counter() - started, 1)}


async def run_task(cli_bin, model, repo: Path, task: dict, cfg_dir: Path, rep: int, timeout_s: int):
    env = dict(os.environ)
    env["OPENCODE_CONFIG_DIR"] = str(cfg_dir)
    prompt = (
        "You are a coding agent in this repository. Use tools when useful. "
        "When done, reply with ONLY the JSON object the question asks for, no prose.\n\n"
        + task["prompt"]
    )
    started = time.perf_counter()
    argv = [cli_bin, "run", "--model", model, "--format", "json", prompt]
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=str(repo), env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        raw, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        out = raw.decode("utf-8", "ignore")
        rc = proc.returncode
    except asyncio.TimeoutError:
        proc.kill()
        out, rc = "", -99
    elapsed = round(time.perf_counter() - started, 2)
    events = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    texts_by_msg: dict[str, list[str]] = {}
    order: list[str] = []
    total_in = total_out = total_reason = 0
    cost = 0.0
    turns = 0
    tool_calls: list[str] = []
    for ev in events:
        part = ev.get("part") or {}
        ptype = part.get("type", "")
        if ev.get("type") == "step_start":
            turns += 1
        elif ptype == "text":
            mid = part.get("messageID", "")
            if mid not in texts_by_msg:
                texts_by_msg[mid] = []
                order.append(mid)
            texts_by_msg[mid].append(part.get("text", ""))
        elif ptype == "step-finish":
            toks = part.get("tokens") or {}
            total_in += int(toks.get("input", 0) or 0)
            total_out += int(toks.get("output", 0) or 0)
            total_reason += int(toks.get("reasoning", 0) or 0)
            cost += float(part.get("cost", 0) or 0)
        elif ptype == "tool":
            tool_calls.append(str(part.get("tool", "?")))
    final = ""
    if order:
        final = "".join(texts_by_msg[order[-1]])
    parsed = _extract_json(final)
    scored = score_task(task, parsed)
    return {
        "task_id": task["id"], "category": task["category"], "repo": task["repo"],
        "arm": None,  # filled by caller
        "rep": rep,
        "success": scored.get("success", False),
        "score": scored,
        "steps_turns": turns,
        "tool_calls": tool_calls,
        "prompt_tokens": total_in,
        "completion_tokens": total_out,
        "reasoning_tokens": total_reason,
        "total_tokens": total_in + total_out + total_reason,
        "cost_usd_reported": cost,
        "elapsed_s": elapsed,
        "cli_returncode": rc,
        "answer_excerpt": final[:400],
        "model": model,
    }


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

    def paired(arm_a, arm_b, key_fn):
        idx_a = {(r["task_id"], r["rep"]): r for r in records if r["arm"] == arm_a and r["category"] != "trivial_lookup"}
        idx_b = {(r["task_id"], r["rep"]): r for r in records if r["arm"] == arm_b and r["category"] != "trivial_lookup"}
        tasks = sorted({t for t, _s in idx_a} & {t for t, _s in idx_b})
        deltas = []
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

    def mean_mh(arm, key):
        rows = [r for r in records if r["arm"] == arm and r["category"] != "trivial_lookup"]
        return statistics.mean(r[key] for r in rows) if rows else 0

    base_tok, col_tok = mean_mh("native", "total_tokens"), mean_mh("colmena", "total_tokens")
    base_turns, col_turns = mean_mh("native", "steps_turns"), mean_mh("colmena", "steps_turns")
    return {
        "by_arm_category": summary,
        "gate_G3": {
            "token_reduction_pct_vs_native": round(100.0 * (base_tok - col_tok) / base_tok, 2) if base_tok else None,
            "turn_reduction_pct_vs_native": round(100.0 * (base_turns - col_turns) / base_turns, 2) if base_turns else None,
            "success_native_multihop": success_rate("native"),
            "success_colmena_multihop": success_rate("colmena"),
            "success_codegraph_multihop": success_rate("codegraph"),
            "paired_token_delta_native_minus_colmena": paired("native", "colmena", lambda r: float(r["total_tokens"])),
            "paired_turn_delta_native_minus_colmena": paired("native", "colmena", lambda r: float(r["steps_turns"])),
            "hypothesis": "tokens -30% and turns -25% with success non-inferior (10pp margin)",
        },
    }


async def amain(args) -> int:
    cli_bin = _cli_bin()
    if not Path(cli_bin).is_file():
        print(f"opencode CLI not found at {cli_bin} (set OPENCODE_CLI_BIN)")
        return 2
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
    out_path = Path(args.out)
    done: dict[tuple, dict] = {}
    if out_path.is_file():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                done[(r["task_id"], r["arm"], r.get("model", args.model), r["rep"])] = r
    total_spent = sum(r["total_tokens"] for r in done.values())
    print(f"resuming: {len(done)} records, tokens so far {total_spent}", flush=True)
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    preindex: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="e3_cfg_") as td:
        base = Path(td)
        stop = False
        models = [m.strip() for m in args.models.split(",") if m.strip()] or [args.model]
        for repo_name, repo in repos.items():
            if stop:
                break
            tasks = [t for t in manifest["tasks"] if t["repo"] == repo_name]
            if args.only_category:
                tasks = [t for t in tasks if t["category"] in args.only_category]
            for arm in arms:
                if stop:
                    break
                if arm == "codegraph" and repo_name not in preindex:
                    preindex[repo_name] = await asyncio.to_thread(_validate_codegraph_preindex, repo)
                    print(f"  codegraph preindex {repo_name}: valid={preindex[repo_name].get('valid')} "
                          f"db_bytes={preindex[repo_name].get('db_bytes')}", flush=True)
                    if not preindex[repo_name].get("valid"):
                        print(f"  codegraph arm SKIPPED for {repo_name} (preindex invalid)", flush=True)
                        continue
                cfg_dir = _arm_config_dir(base, repo, arm, cli_bin)
                for run_model in models:
                    if stop:
                        break
                    for task in tasks:
                        if stop:
                            break
                        for rep in range(args.reps):
                            key = (task["id"], arm, run_model, rep)
                            if key in done:
                                continue
                            if args.max_total_tokens and total_spent >= args.max_total_tokens:
                                print(f"BUDGET STOP at {total_spent} tokens", flush=True)
                                stop = True
                                break
                            rec = await run_task(
                                cli_bin, run_model, repo, task, cfg_dir, rep, args.timeout_s
                            )
                            rec["arm"] = arm
                            total_spent += rec["total_tokens"]
                            with out_path.open("a", encoding="utf-8") as fh:
                                fh.write(json.dumps(rec) + "\n")
                            done[key] = rec
                            print(f"  {arm} {task['id']} model={run_model} rep={rep} success={rec['success']} "
                                  f"tok={rec['total_tokens']} turns={rec['steps_turns']} "
                                  f"(cum {total_spent})", flush=True)
    records = list(done.values())
    agg = aggregate(records)
    summary_path = out_path.with_suffix(".summary.json")
    summary_path.write_text(json.dumps({
        "manifest_sha256": recomputed,
        "model": args.model,
        "cli_bin": cli_bin,
        "codegraph_preindex": preindex,
        "total_tokens_spent": sum(r["total_tokens"] for r in records),
        "total_reported_cost_usd": sum(r.get("cost_usd_reported", 0) for r in records),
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
    ap.add_argument("--reps", type=int, default=REPETITIONS)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--models", default="",
                    help="comma list overriding --model for multi-model runs")
    ap.add_argument("--timeout-s", type=int, default=600)
    ap.add_argument("--max-total-tokens", type=int, default=0)
    ap.add_argument("--only-category", action="append", default=[])
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    return asyncio.run(amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
