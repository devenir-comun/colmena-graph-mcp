"""E5 (validation v2): pack_context budgets, guard sweep, baselines.

Arms per (commit, seed): colmena pack_context (guard 0.12), colmena
guard sweep {0.05,0.10,0.15,0.20,0.25} at 2k/4k, seed+direct-imports
baseline, Aider RepoMap (pinned aider-chat from the environment).
Budgets {1000,2000,4000,8000}. Metrics: symbol recall, touched-token
precision, file precision, neighbor token share, token-estimate error.
Paired bootstrap (by commit-seed record) for guard-vs-default deltas.

Reproduce (env with aider-chat + colmena, e.g. isolated py3.12 venv):
  python scripts/validation_v2_e5.py --repo click=/path/click ... \
    --commits 25 --out docs/validation/v2/e5_pack_context.json
The downstream E3-context sub-arm is recorded NOT_RUN (separately
budgeted under E3; see PREREGISTRATION-v2.md E5).
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import benchmark_e2e as bench  # noqa: E402
import benchmark_repomap as brepo  # noqa: E402
from infra.code_intel import build_ontology  # noqa: E402
from infra.code_intel.ast_parser import find_all_source_files  # noqa: E402
from infra.code_intel.context_packer import _estimate_tokens, _extract_skeleton, pack_context  # noqa: E402
from infra.code_intel.cochange import mine_git_cochanges  # noqa: E402

SEED = 20261218
BURN_IN = 20
BUDGETS = [1000, 2000, 4000, 8000]
GUARDS = [0.05, 0.10, 0.15, 0.20, 0.25]


def _rough_tokens(text: str) -> int:
    return (len(text) + 3) // 4


def _colmena_arm(graph, snapshot, seed, touched, referenced, budgets, cochange, guard=0.12):
    out = {}
    for budget in budgets:
        packed = pack_context(
            graph, seed, root_dir=str(snapshot), cochange_matrix=cochange,
            token_budget=budget, top_k=8, min_neighbor_relative_score=guard,
        )
        markdown = str(packed.get("packed_markdown", ""))
        neighbors = packed.get("neighbors_included", [])
        total = int(packed.get("tokens_used", 0) or 0)
        n_tokens = sum(int(n.get("tokens", 0) or 0) for n in neighbors)
        seed_tokens = max(0, total - n_tokens)
        touched_tokens = sum(
            int(n.get("tokens", 0) or 0) for n in neighbors
            if str(n.get("file", "")) in touched
        )
        rough = _rough_tokens(markdown)
        out[budget] = {
            "symbol_recall": brepo._symbol_hits(markdown, referenced) / len(referenced) if referenced else 0.0,
            "touched_token_precision": (seed_tokens + touched_tokens) / total if total else 0.0,
            "neighbor_token_share": n_tokens / total if total else 0.0,
            "file_precision": (
                sum(1 for n in neighbors if str(n.get("file", "")) in touched) / len(neighbors)
                if neighbors else 0.0
            ),
            "token_estimate_error": abs(total - rough) / rough if rough else 0.0,
        }
    return out


def _seed_imports_arm(graph, snapshot, seed, touched, referenced, budgets):
    file_id_by_name = {
        str(n.get("name", "")).replace("\\", "/"): nid
        for nid, n in graph.nodes.items() if n.get("type") == "file"
    }
    seed_id = file_id_by_name.get(seed)
    name_by_id = {v: k for k, v in file_id_by_name.items()}
    imports = sorted(
        name_by_id[str(e.get("to"))]
        for e in graph.edges
        if e.get("type") == "imports_file" and str(e.get("from")) == seed_id
        and str(e.get("to")) in name_by_id
    )
    seed_path = snapshot / seed
    seed_text = seed_path.read_text(encoding="utf-8", errors="replace") if seed_path.is_file() else ""
    out = {}
    for budget in budgets:
        max_chars = max(80, (budget // 2) * 4)
        body = seed_text[:max_chars]
        parts = [f"### SEED: {seed}\n```\n{body}\n```"]
        used = _estimate_tokens(parts[0])
        included: list[tuple[str, int]] = []
        for rel in imports:
            p = snapshot / rel
            if not p.is_file():
                continue
            skeleton = _extract_skeleton(p.read_text(encoding="utf-8", errors="replace"), str(p))
            if not skeleton:
                skeleton = p.read_text(encoding="utf-8", errors="replace")[:2000]
            block = f"\n### {rel}\n```\n{skeleton}\n```"
            t = _estimate_tokens(block)
            if used + t > budget:
                continue
            parts.append(block)
            included.append((rel, t))
            used += t
        text = "".join(parts)
        total = _rough_tokens(text)
        touched_tokens = sum(t for rel, t in included if rel in touched)
        seed_tokens = _rough_tokens(parts[0])
        out[budget] = {
            "symbol_recall": brepo._symbol_hits(text, referenced) / len(referenced) if referenced else 0.0,
            "touched_token_precision": (seed_tokens + touched_tokens) / total if total else 0.0,
            "neighbor_token_share": max(0, total - seed_tokens) / total if total else 0.0,
            "file_precision": (
                sum(1 for rel, _t in included if rel in touched) / len(included) if included else 0.0
            ),
            "token_estimate_error": 0.0,
        }
    return out


def _allocator_arm(graph, snapshot, seed, touched, referenced, budgets, cochange):
    """E5b allocator: seed skeleton + direct imports first (seed+imports
    skeleton), then Colmena neighbours ranked by marginal referenced-
    symbol hits per token until budget. Deterministic greedy."""
    from infra.code_intel.impact_analyzer import rank_file_impact

    seed_path = snapshot / seed
    seed_text = seed_path.read_text(encoding="utf-8", errors="replace") if seed_path.is_file() else ""
    file_id_by_name = {
        str(n.get("name", "")).replace("\\", "/"): nid
        for nid, n in graph.nodes.items() if n.get("type") == "file"
    }
    seed_id = file_id_by_name.get(seed)
    name_by_id = {v: k for k, v in file_id_by_name.items()}
    live = set(file_id_by_name)
    direct_imports = sorted(
        name_by_id[str(e.get("to"))]
        for e in graph.edges
        if e.get("type") == "imports_file" and str(e.get("from")) == seed_id
        and str(e.get("to")) in name_by_id
    )
    ranked = [
        str(i.get("file", "")).replace("\\", "/")
        for i in rank_file_impact(
            graph, seed, cochange_matrix=cochange, top_k=32,
            live_files=live, semantic_backfill=False,
        )
    ]
    candidate_order: list[str] = []
    for rel in direct_imports + ranked:
        if rel != seed and rel not in candidate_order:
            candidate_order.append(rel)

    def skeleton_of(rel: str) -> str:
        p = snapshot / rel
        if not p.is_file():
            return ""
        text = _extract_skeleton(p.read_text(encoding="utf-8", errors="replace"), str(p))
        return text or p.read_text(encoding="utf-8", errors="replace")[:2000]

    out = {}
    for budget in budgets:
        max_chars = max(80, (budget // 2) * 4)
        seed_block = f"### SEED: {seed}\n```\n{seed_text[:max_chars]}\n```"
        used = _estimate_tokens(seed_block)
        parts = [seed_block]
        included: list[tuple[str, int]] = []
        remaining = list(candidate_order)
        while True:
            best_rel, best_block, best_gain, best_tokens = None, "", 0.0, 0
            for rel in remaining:
                skel = skeleton_of(rel)
                if not skel:
                    continue
                block = f"\n### {rel}\n```\n{skel}\n```"
                t = _estimate_tokens(block)
                if used + t > budget:
                    continue
                hits = brepo._symbol_hits(block, referenced) if referenced else 0
                gain = hits / max(1, t)
                if gain > best_gain:
                    best_rel, best_block, best_gain, best_tokens = rel, block, gain, t
            if best_rel is None:
                break
            parts.append(best_block)
            included.append((best_rel, best_tokens))
            used += best_tokens
            remaining.remove(best_rel)
        text = "".join(parts)
        total = _rough_tokens(text)
        touched_tokens = sum(t for rel, t in included if rel in touched)
        seed_tokens = _rough_tokens(seed_block)
        out[budget] = {
            "symbol_recall": brepo._symbol_hits(text, referenced) / len(referenced) if referenced else 0.0,
            "touched_token_precision": (seed_tokens + touched_tokens) / total if total else 0.0,
            "neighbor_token_share": max(0, total - seed_tokens) / total if total else 0.0,
            "file_precision": (
                sum(1 for rel, _t in included if rel in touched) / len(included) if included else 0.0
            ),
            "token_estimate_error": 0.0,
        }
    return out


def _select(repo: Path, n: int) -> list[dict]:
    """First n eligible commits after burn-in via lazy diff-tree (see E4)."""
    from infra.code_intel.ast_parser import is_source_file

    out = bench._git(repo, "log", "-n6000", "--pretty=format:%H %P")
    cand = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            cand.append((parts[0], parts[1]))
    cand.reverse()
    eligible: list[dict] = []
    for sha, parent in cand:
        if len(eligible) >= BURN_IN + n:
            break
        files_out = bench._git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
        files = [
            ln.strip().replace("\\", "/")
            for ln in files_out.splitlines()
            if ln.strip() and is_source_file(ln.strip())
        ]
        if 2 <= len(set(files)) <= 12:
            eligible.append({"sha": sha, "parent": parent, "files": files})
    picked = eligible[BURN_IN:]
    if len(picked) > n:
        picked = random.Random(SEED).sample(picked, n)
        picked.sort(key=lambda c: c["sha"])
    return picked


def evaluate(repo_name: str, repo: Path, n_commits: int, use_repomap: bool) -> dict:
    t0 = time.time()
    commits = _select(repo, n_commits)
    # records[(arm, budget, metric)] -> list[float]; guard records keyed separately
    records: dict[tuple, list[float]] = defaultdict(list)
    guard_records: dict[tuple, list[float]] = defaultdict(list)
    evaluated = 0
    repo_map_cls = model = io_obj = None
    if use_repomap:
        from aider.io import InputOutput
        from aider.models import Model
        from aider.repomap import RepoMap
        repo_map_cls, model = RepoMap, Model("gpt-4o-mini")
        io_obj = InputOutput(yes=True)
    with tempfile.TemporaryDirectory(prefix="colmena_e5_") as td:
        root = Path(td)
        for index, commit in enumerate(commits):
            snapshot = root / f"c{index}"
            if not bench._extract_snapshot(repo, commit["parent"], snapshot):
                continue
            present = {
                Path(p).relative_to(snapshot).as_posix()
                for p in find_all_source_files(str(snapshot))
            }
            gt = sorted(set(commit["files"]) & present)
            if len(gt) < 2:
                continue
            graph = build_ontology(str(snapshot))
            cochange = mine_git_cochanges(
                max_commits=150, min_count=2, repo_dir=str(repo),
                until_commit=commit["parent"],
            )
            symbols_by_file: dict[str, set[str]] = defaultdict(set)
            for node in graph.nodes.values():
                if node.get("type") in {"function", "class"} and node.get("file"):
                    fn = str(node["file"]).replace("\\", "/")
                    if node.get("name"):
                        symbols_by_file[fn].add(str(node["name"]))
            all_files = [str(snapshot / rel) for rel in sorted(present)]
            for seed in gt[:3]:
                other = [f for f in gt if f != seed]
                referenced = brepo._referenced_symbols(snapshot, seed, other, symbols_by_file)
                if not referenced:
                    continue
                touched = set(other)
                arms = {
                    "colmena": _colmena_arm(graph, snapshot, seed, touched, referenced, BUDGETS, cochange),
                    "seed_imports": _seed_imports_arm(graph, snapshot, seed, touched, referenced, BUDGETS),
                    "allocator": _allocator_arm(graph, snapshot, seed, touched, referenced, BUDGETS, cochange),
                }
                if use_repomap:
                    arms["repomap"] = brepo._repomap_metrics(
                        repo_map_cls, model, io_obj, snapshot, seed, all_files,
                        touched, referenced, BUDGETS,
                    )
                for arm, per_budget in arms.items():
                    for budget, metrics in per_budget.items():
                        for metric, value in metrics.items():
                            records[(arm, budget, metric)].append(value)
                for guard in GUARDS:
                    swept = _colmena_arm(
                        graph, snapshot, seed, touched, referenced, [2000, 4000], cochange, guard=guard
                    )
                    for budget, metrics in swept.items():
                        for metric in ("symbol_recall", "touched_token_precision"):
                            guard_records[(guard, budget, metric)].append(metrics[metric])
            evaluated += 1
            if (index + 1) % 10 == 0:
                print(f"  {repo_name}: {index + 1}/{len(commits)} evaluated={evaluated}", flush=True)
    summary = {}
    for (arm, budget, metric), values in sorted(records.items()):
        summary.setdefault(arm, {}).setdefault(str(budget), {})[metric] = (
            round(statistics.mean(values), 4) if values else None
        )
    # paired guard-vs-default (records appended in identical seed order)
    rng = random.Random(SEED)
    guard_summary = {}
    for guard in GUARDS:
        guard_summary[str(guard)] = {}
        for budget in (2000, 4000):
            base_rec = records.get(("colmena", budget, "symbol_recall"), [])
            base_tok = records.get(("colmena", budget, "touched_token_precision"), [])
            for metric, base in (("symbol_recall", base_rec), ("touched_token_precision", base_tok)):
                swept = guard_records.get((guard, budget, metric), [])
                deltas = [s - b for s, b in zip(swept, base, strict=False)]
                if deltas:
                    reps = sorted(
                        statistics.mean(deltas[rng.randrange(len(deltas))] for _ in range(len(deltas)))
                        for _ in range(2000)
                    )
                    guard_summary[str(guard)][f"{budget}:{metric}"] = {
                        "mean_delta_vs_0.12": round(statistics.mean(deltas), 4),
                        "ci95": [reps[int(0.025 * len(reps))], reps[int(0.975 * len(reps)) - 1]],
                        "n": len(deltas),
                    }
    return {
        "repo": repo_name,
        "commits_evaluated": evaluated,
        "seconds": round(time.time() - t0, 1),
        "summary_means": summary,
        "guard_sweep_vs_default": guard_summary,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", action="append", required=True)
    ap.add_argument("--commits", type=int, default=25)
    ap.add_argument("--no-repomap", action="store_true")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    import importlib.metadata as md

    def ver(pkg):
        try:
            return md.version(pkg)
        except Exception:
            return "unavailable"

    results = []
    for spec in args.repo:
        name, path = spec.split("=", 1)
        print(f"[{name}] starting (repomap={not args.no_repomap})", flush=True)
        results.append(evaluate(name, Path(path), args.commits, use_repomap=not args.no_repomap))
    out = {
        "experiment": "E5",
        "claim_label": "measured (budgets x commits; downstream sub-arm NOT_RUN)",
        "claim_label_detail": "pack_context budgets/guard sweep local $0; E3 downstream NOT_RUN (separately budgeted)",
        "aider_version": ver("aider-chat"),
        "budgets": BUDGETS,
        "guards_swept": GUARDS,
        "commits_target_per_repo": args.commits,
        "downstream_e3_subarm": "NOT_RUN",
        "per_repo": results,
        "environment": {"platform": platform.platform(), "python": platform.python_version()},
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
