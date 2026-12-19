"""E4 (validation v2): walk-forward ranking ablation, powered.

Arms: colmena (fused graph+cochange), colmena_ast_only, pagerank,
bm25 (product BM25Index over symbol tokens, seed-token query), degree
(imports_file in+out degree), and a diagnostic RRF hybrid
(colmena+pagerank). Metrics per seed: MRR, Recall@{4,8,16}, nDCG@8.
Paired bootstrap by commit (10,000 resamples, seed 20261218).
Holdout repos for gate G4: fastapi, trpc (preregistration parenthetical).

Commit selection (preregistration section 2): eligible = non-merge
commits touching 2..12 source files; first 20 eligible are burn-in;
if more than N remain, seeded subsample (Random(20261218).sample).
Walk-forward: graph snapshot at parent, cochange mined until parent.

Reproduce:
  python scripts/validation_v2_e4.py --repo click=/path/click ... \
    --commits 100 --out docs/validation/v2/e4_ranking_ablation.json
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import benchmark_e2e as bench  # noqa: E402
from infra.code_intel import build_ontology  # noqa: E402
from infra.code_intel.ast_parser import find_all_source_files  # noqa: E402
from infra.code_intel.bm25 import build_bm25_index  # noqa: E402
from infra.code_intel.cochange import mine_git_cochanges  # noqa: E402
from infra.code_intel.impact_analyzer import rank_file_impact  # noqa: E402

SEED = 20261218
RESAMPLES = 10_000
BURN_IN = 20
HOLDOUT = ("fastapi", "trpc")
ARMS = ("colmena", "colmena_ast_only", "pagerank", "bm25", "degree", "hybrid_rrf",
        "rrf_graph_bm25", "w_fusion_50_50", "w_fusion_70_30")


def _ndcg8(ranked, gt, k=8):
    dcg = 0.0
    for i, f in enumerate(ranked[:k], 1):
        if f in gt:
            dcg += 1.0 / math.log2(i + 1)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(gt), k) + 1))
    return dcg / ideal if ideal else 0.0


def _metrics(ranked, gt):
    ranked = list(ranked)
    out = {"mrr": 0.0, "ndcg8": _ndcg8(ranked, gt)}
    for i, f in enumerate(ranked, 1):
        if f in gt:
            out["mrr"] = 1.0 / i
            break
    for k in (4, 8, 16):
        hits = sum(1 for f in ranked[:k] if f in gt)
        out[f"recall@{k}"] = hits / len(gt) if gt else 0.0
        out[f"precision@{k}"] = hits / k if k else 0.0
    return out


def _rrf(lists: list[list[str]], k=60, limit=16):
    scores: dict[str, float] = {}
    for lst in lists:
        for i, f in enumerate(lst, 1):
            scores[f] = scores.get(f, 0.0) + 1.0 / (k + i)
    return [f for f, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def _weighted_fusion(ranked_lists: list[list[str]], weights: list[float], limit=16):
    """Weighted RRF: score = sum_j w_j / (60 + rank_j). Missing = 0."""
    scores: dict[str, float] = {}
    for lst, w in zip(ranked_lists, weights, strict=True):
        for i, f in enumerate(lst, 1):
            scores[f] = scores.get(f, 0.0) + w / (60 + i)
    return [f for f, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def _degree_rank(graph, live):
    deg: dict[str, int] = {f: 0 for f in live}
    file_names = {
        nid: str(n.get("name", "")).replace("\\", "/")
        for nid, n in graph.nodes.items() if n.get("type") == "file"
    }
    for e in graph.edges:
        if e.get("type") != "imports_file":
            continue
        for end in (e.get("from"), e.get("to")):
            fn = file_names.get(str(end))
            if fn in deg:
                deg[fn] += 1
    return [f for f, _ in sorted(deg.items(), key=lambda kv: (-kv[1], kv[0]))]


def _eligible_after_burnin(repo: Path, want: int, scan: int = 6000) -> list[dict]:
    """First `want` eligible commits after 20 burn-in, chronological.

    Lazy per-commit diff-tree: `git log --name-only` over a 6000-commit
    window fails on blobless partial clones of large histories (trpc
    returned zero eligible commits). Deterministic, outcome-blind.
    """
    from infra.code_intel.ast_parser import is_source_file

    out = bench._git(repo, "log", f"-n{scan}", "--pretty=format:%H %P")
    cand = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            cand.append((parts[0], parts[1]))
    cand.reverse()
    eligible: list[dict] = []
    for sha, parent in cand:
        if len(eligible) >= BURN_IN + want:
            break
        files_out = bench._git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
        files = [
            ln.strip().replace("\\", "/")
            for ln in files_out.splitlines()
            if ln.strip() and is_source_file(ln.strip())
        ]
        if 2 <= len(set(files)) <= 12:
            eligible.append({"sha": sha, "parent": parent, "files": files})
    return eligible[BURN_IN:]


def _select_commits(repo: Path, n: int) -> list[dict]:
    picked = _eligible_after_burnin(repo, n)
    if len(picked) > n:
        picked = random.Random(SEED).sample(picked, n)
        picked.sort(key=lambda c: c["sha"])
    return picked


def _bootstrap_ci(deltas: list[float], rng: random.Random) -> list[float] | None:
    if not deltas:
        return None
    reps = []
    m = len(deltas)
    for _ in range(RESAMPLES):
        reps.append(statistics.mean(deltas[rng.randrange(m)] for _ in range(m)))
    reps.sort()
    return [reps[int(0.025 * len(reps))], reps[int(0.975 * len(reps)) - 1]]


def evaluate(repo_name: str, repo: Path, n_commits: int) -> dict:
    t0 = time.time()
    commits = _select_commits(repo, n_commits)
    per_commit: list[dict[str, dict[str, float]]] = []
    evaluated = 0
    with tempfile.TemporaryDirectory(prefix="colmena_e4_") as td:
        for index, commit in enumerate(commits):
            snapshot = Path(td) / f"c{index}"
            if not bench._extract_snapshot(repo, commit["parent"], snapshot):
                continue
            files_in_snapshot = {
                Path(p).relative_to(snapshot).as_posix()
                for p in find_all_source_files(str(snapshot))
            }
            gt_all = set(commit["files"]) & files_in_snapshot
            if len(gt_all) < 2:
                continue
            graph = build_ontology(str(snapshot))
            cochange = mine_git_cochanges(
                max_commits=150, min_count=2, repo_dir=str(repo),
                until_commit=commit["parent"],
            )
            live = set(files_in_snapshot)
            bm25 = build_bm25_index(graph)
            degree_order = _degree_rank(graph, live)
            seeds = sorted(gt_all)[:4]
            arm_metrics: dict[str, list[dict[str, float]]] = {a: [] for a in ARMS}
            for seed in seeds:
                gt = gt_all - {seed}
                colmena = [i["file"] for i in rank_file_impact(
                    graph, seed, cochange_matrix=cochange, top_k=16,
                    live_files=live, semantic_backfill=False)]
                ast_only = [i["file"] for i in rank_file_impact(
                    graph, seed, cochange_matrix=None, top_k=16,
                    live_files=live, semantic_backfill=False)]
                pagerank = bench._pagerank_rank(graph, seed, top_k=16, live_files=live)
                bm = [f for f, _s in bm25.search(bm25.tokens_for(seed), limit=16, exclude={seed})]
                degree = [f for f in degree_order if f != seed][:16]
                hybrid = _rrf([colmena, pagerank])
                rrf_gb = _rrf([colmena, bm])
                w5050 = _weighted_fusion([colmena, bm], [0.5, 0.5])
                w7030 = _weighted_fusion([colmena, bm], [0.7, 0.3])
                for arm, ranked in (
                    ("colmena", colmena), ("colmena_ast_only", ast_only),
                    ("pagerank", pagerank), ("bm25", bm), ("degree", degree),
                    ("hybrid_rrf", hybrid), ("rrf_graph_bm25", rrf_gb),
                    ("w_fusion_50_50", w5050), ("w_fusion_70_30", w7030),
                ):
                    arm_metrics[arm].append(_metrics([f for f in ranked if f != seed], gt))
            if all(arm_metrics[a] for a in ARMS):
                evaluated += 1
                per_commit.append({
                    arm: {k: statistics.mean(m[k] for m in vals) for k in vals[0]}
                    for arm, vals in arm_metrics.items()
                })
            if (index + 1) % 20 == 0:
                print(f"  {repo_name}: {index + 1}/{len(commits)} evaluated={evaluated}", flush=True)
    rng = random.Random(SEED)
    arms_out = {}
    for arm in ARMS:
        if not per_commit:
            arms_out[arm] = None
            continue
        arms_out[arm] = {
            k: round(statistics.mean(c[arm][k] for c in per_commit), 4)
            for k in per_commit[0][arm]
        }
    comparisons = {}
    for other in ("pagerank", "bm25", "degree", "colmena_ast_only", "hybrid_rrf",
                  "rrf_graph_bm25", "w_fusion_50_50", "w_fusion_70_30"):
        comparisons[f"colmena_minus_{other}"] = {
            metric: _bootstrap_ci(
                [c["colmena"][metric] - c[other][metric] for c in per_commit], rng
            )
            for metric in ("mrr", "recall@8", "recall@16", "ndcg8")
        }
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, timeout=10,
    ).stdout.strip()
    return {
        "repo": repo_name,
        "pin_sha": sha,
        "commits_screened": len(commits),
        "commits_evaluated": evaluated,
        "arms": arms_out,
        "paired_bootstrap_ci95_colmena_minus": comparisons,
        "resamples": RESAMPLES,
        "seed": SEED,
        "seconds": round(time.time() - t0, 1),
        "environment": {"platform": platform.platform(), "python": platform.python_version()},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", action="append", required=True, help="name=/path/to/full/clone")
    ap.add_argument("--commits", type=int, default=100)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    results = []
    for spec in args.repo:
        name, path = spec.split("=", 1)
        print(f"[{name}] starting", flush=True)
        r = evaluate(name, Path(path), args.commits)
        results.append(r)
        print(f"[{name}] evaluated={r['commits_evaluated']} arms={r['arms']}", flush=True)
    # Gate G4 evaluation (diagnostic): hybrid vs colmena on holdout repos.
    g4 = {}
    for r in results:
        if r["repo"] in HOLDOUT and r["arms"] and r["arms"].get("hybrid_rrf") and r["arms"].get("colmena"):
            ci = r["paired_bootstrap_ci95_colmena_minus"].get("colmena_minus_hybrid_rrf", {})
            mrr_ci = ci.get("mrr") if ci else None
            g4[r["repo"]] = {
                "hybrid_mrr_minus_colmena_mrr": round(
                    r["arms"]["hybrid_rrf"]["mrr"] - r["arms"]["colmena"]["mrr"], 4),
                "colmena_minus_hybrid_mrr_ci95": mrr_ci,
                "hybrid_beats_colmena_ci_excludes_0": bool(
                    mrr_ci and mrr_ci[1] < 0),
                "recall8_hybrid_minus_colmena": round(
                    r["arms"]["hybrid_rrf"]["recall@8"] - r["arms"]["colmena"]["recall@8"], 4),
            }
    # Gate G4b diagnostic (consolidation): fusions vs best single baseline.
    g4b = {}
    for r in results:
        if r["repo"] not in HOLDOUT or not r["arms"]:
            continue
        arms = r["arms"]
        best_single = max(
            ("colmena", "bm25", "pagerank"),
            key=lambda a: arms[a]["mrr"] if arms.get(a) else -1,
        )
        entry = {"best_single_baseline": best_single}
        for fusion in ("rrf_graph_bm25", "w_fusion_50_50", "w_fusion_70_30"):
            if not arms.get(fusion):
                continue
            ci_key = f"colmena_minus_{fusion}"
            mrr_ci = r["paired_bootstrap_ci95_colmena_minus"].get(ci_key, {}).get("mrr")
            entry[fusion] = {
                "mrr": arms[fusion]["mrr"],
                "recall8": arms[fusion]["recall@8"],
                "vs_best_single_mrr_delta": round(
                    arms[fusion]["mrr"] - arms[best_single]["mrr"], 4),
                "colmena_minus_fusion_mrr_ci95": mrr_ci,
                "recall8_vs_colmena": round(
                    arms[fusion]["recall@8"] - arms["colmena"]["recall@8"], 4),
            }
        g4b[r["repo"]] = entry
    out = {
        "experiment": "E4b",
        "claim_label": "measured (walk-forward fusion ablation, holdout gate diagnostic)",
        "commits_target_per_repo": args.commits,
        "holdout_repos": list(HOLDOUT),
        "gate_G4_diagnostic": g4,
        "gate_G4b_diagnostic": g4b,
        "per_repo": results,
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
