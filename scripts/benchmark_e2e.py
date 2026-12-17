"""Lightweight end-to-end benchmark for Colmena (single script, no framework).

Default repositories: click (Python), zod (TypeScript), gin (Go); axum is
available as an optional Rust target. Provide local paths with:
  python scripts/benchmark_e2e.py --repo click=D:/repos/click --repo zod=... --repo gin=...
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import contextlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import random
import re
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.code_intel import build_ontology  # noqa: E402
from infra.code_intel.ast_parser import find_all_source_files, is_source_file  # noqa: E402
from infra.code_intel.cochange import mine_git_cochanges  # noqa: E402
from infra.code_intel.context_packer import pack_context  # noqa: E402
from infra.code_intel.impact_analyzer import rank_file_impact  # noqa: E402

BUILTIN_REPOS = {
    "click": {"url": "https://github.com/pallets/click.git", "language": "python"},
    "zod": {"url": "https://github.com/colinhacks/zod.git", "language": "typescript"},
    "gin": {"url": "https://github.com/gin-gonic/gin.git", "language": "go"},
    "axum": {"url": "https://github.com/tokio-rs/axum.git", "language": "rust"},
}
DEFAULT_NAMES = ("click", "zod", "gin")


def _git(repo: Path, *args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo), *args],
            text=True, encoding="utf-8", errors="replace",
            stderr=subprocess.DEVNULL, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return ""


def _resolve_repo(name: str, raw_path: str | None, clone: bool) -> Path | None:
    if raw_path:
        path = Path(raw_path).expanduser().resolve()
        return path if path.is_dir() else None
    cache = Path(os.environ.get("COLMENA_BENCH_CACHE", Path.home() / ".cache" / "colmena-bench"))
    target = cache / name
    if target.is_dir():
        return target
    if not clone or name not in BUILTIN_REPOS:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "clone", "--depth", "1", BUILTIN_REPOS[name]["url"], str(target)],
        check=True,
    )
    return target


def _extract_snapshot(repo: Path, revision: str, dest: Path) -> bool:
    try:
        archive = subprocess.check_output(
            ["git", "-C", str(repo), "archive", "--format=tar", revision],
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=BytesIO(archive)) as tar:
        for member in tar.getmembers():
            parts = Path(member.name).parts
            if member.name.startswith("/") or ".." in parts:
                continue
            try:
                tar.extract(member, dest, filter="data")
            except TypeError:
                tar.extract(member, dest)
    return True


def _list_commits(
    repo: Path, limit: int, scan: int = 2000,
) -> list[dict[str, Any]]:
    out = _git(repo, "log", f"-n{scan}", "--name-only", "--pretty=format:COMMIT:%H %P")
    if not out:
        return []
    commits: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("COMMIT:"):
            if current:
                commits.append(current)
            parts = stripped[7:].split()
            sha = parts[0] if parts else ""
            parent = parts[1] if len(parts) > 1 else ""
            current = {"sha": sha, "parent": parent, "files": []}
        elif stripped and current is not None and is_source_file(stripped):
            current["files"].append(stripped.replace("\\", "/"))
    if current:
        commits.append(current)
    selected = [
        commit for commit in commits
        if commit["sha"] and commit["parent"]
        and 2 <= len(set(commit["files"])) <= 12
    ]
    selected.reverse()
    return selected[-limit:]


def _metrics_for_ranking(
    ranks_by_seed: dict[str, list[str]],
    ground_truth: set[str],
    seed: str,
    top_k: int = 8,
) -> dict[str, float]:
    ranked = [f for f in ranks_by_seed.get(seed, []) if f != seed][:top_k]
    gt = {f for f in ground_truth if f != seed}
    if not gt:
        return {
            "mrr": 0.0, "recall_at_k": 0.0, "precision_at_k": 0.0,
            "tp": 0.0, "fp": 0.0, "fn": 0.0,
        }
    mrr = 0.0
    for index, file_name in enumerate(ranked, 1):
        if file_name in gt:
            mrr = 1.0 / index
            break
    hits = [f for f in ranked if f in gt]
    recall = len(hits) / len(gt)
    precision = len(hits) / len(ranked) if ranked else 0.0
    return {
        "mrr": mrr, "recall_at_k": recall, "precision_at_k": precision,
        "tp": float(len(hits)), "fp": float(len(ranked) - len(hits)),
        "fn": float(len(gt) - len(hits)),
    }


def _empty_metrics() -> dict[str, Any]:
    return {
        "seeds": 0, "mrr": [], "recall": [], "precision": [],
        "tp": 0.0, "fp": 0.0, "fn": 0.0,
    }


def _merge_metrics(acc: dict[str, Any], item: dict[str, float]) -> None:
    acc["seeds"] += 1
    acc["mrr"].append(item["mrr"])
    acc["recall"].append(item["recall_at_k"])
    acc["precision"].append(item["precision_at_k"])
    acc["tp"] += item["tp"]
    acc["fp"] += item["fp"]
    acc["fn"] += item["fn"]


def _summarize_metrics(acc: dict[str, Any], top_k: int = 8) -> dict[str, float]:
    tp, fp, fn = acc["tp"], acc["fp"], acc["fn"]
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    micro_f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
    return {
        "seeds": acc["seeds"],
        "mrr": round(statistics.mean(acc["mrr"]), 4) if acc["mrr"] else 0.0,
        f"recall_at_{top_k}": (
            round(statistics.mean(acc["recall"]), 4) if acc["recall"] else 0.0
        ),
        f"precision_at_{top_k}": (
            round(statistics.mean(acc["precision"]), 4) if acc["precision"] else 0.0
        ),
        "micro_f1": round(micro_f1, 4),
    }


def _pagerank_rank(
    graph: Any, seed: str, top_k: int = 5, live_files: set[str] | None = None,
) -> list[str]:
    """Lightweight personalized PageRank over the file import graph (RepoMap-style baseline)."""
    id_to_file = {
        nid: str(node.get("name", ""))
        for nid, node in graph.nodes.items()
        if node.get("type") == "file" and node.get("name")
    }
    file_to_id = {name: nid for nid, name in id_to_file.items()}
    if seed not in file_to_id:
        return []
    adjacency: dict[str, set[str]] = {nid: set() for nid in id_to_file}
    for edge in graph.edges:
        if edge.get("type") not in {"imports_file", "calls"}:
            continue
        src, dst = edge.get("from"), edge.get("to")
        if src in adjacency and dst in adjacency and src != dst:
            adjacency[src].add(dst)
            adjacency[dst].add(src)
    if not adjacency[file_to_id[seed]]:
        return []
    scores = {nid: 0.0 for nid in id_to_file}
    scores[file_to_id[seed]] = 1.0
    damping = 0.85
    for _ in range(20):
        next_scores = {nid: (1.0 - damping) if nid == file_to_id[seed] else 0.0 for nid in id_to_file}
        for nid, value in scores.items():
            if value <= 0.0:
                continue
            neighbors = adjacency[nid]
            if not neighbors:
                next_scores[nid] += damping * value
                continue
            share = damping * value / len(neighbors)
            for neighbor in neighbors:
                next_scores[neighbor] += share
        scores = next_scores
    ranked = sorted(
        (
            (name, scores[nid])
            for nid, name in id_to_file.items()
            if name != seed and (live_files is None or name in live_files)
        ),
        key=lambda item: (-item[1], item[0]),
    )
    return [name for name, score in ranked[:top_k] if score > 0.0]


def _seed_symbols(graph: Any, seed: str) -> list[str]:
    names = {
        str(node.get("name", ""))
        for node in graph.nodes.values()
        if node.get("type") in {"function", "class"}
        and node.get("file") == seed
        and node.get("name")
    }
    return sorted(names)[:10]


def _grep_rank(
    snapshot: Path, graph: Any, seed: str, top_k: int = 5,
    live_files: set[str] | None = None,
) -> list[str]:
    symbols = _seed_symbols(graph, seed)
    search_terms = [term for term in [Path(seed).stem, *symbols] if len(term) >= 3][:10]
    if not search_terms:
        return []
    hits: Counter[str] = Counter()
    rg = shutil.which("rg")
    if rg:
        command = [rg, "--files-with-matches", "--fixed-strings", "--no-messages"]
        for term in search_terms:
            command.extend(["-e", term])
        command.append(str(snapshot))
        try:
            out = subprocess.check_output(
                command, text=True, encoding="utf-8", errors="replace", timeout=30
            )
            for line in out.splitlines():
                try:
                    rel = Path(line).resolve().relative_to(snapshot.resolve()).as_posix()
                except ValueError:
                    continue
                if rel != seed:
                    hits[rel] += 1
        except (OSError, subprocess.SubprocessError):
            hits.clear()
    if not hits:
        for rel in find_all_source_files(str(snapshot)):
            rel_path = Path(rel).resolve().relative_to(snapshot.resolve()).as_posix()
            if rel_path == seed:
                continue
            try:
                text = (snapshot / rel_path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            count = sum(text.count(term) for term in search_terms)
            if count:
                hits[rel_path] = count
    ranked = sorted(
        (
            (name, count) for name, count in hits.items()
            if name != seed and (live_files is None or name in live_files)
        ),
        key=lambda item: (-item[1], item[0]),
    )
    return [name for name, _count in ranked[:top_k]]


def _context_recall(
    graph: Any, snapshot: Path, seed: str, other_files: list[str],
    budgets: list[int], cochange: dict[str, dict[str, dict]],
) -> dict[int, float | None]:
    symbols = {
        str(node.get("name", ""))
        for node in graph.nodes.values()
        if node.get("type") in {"function", "class"}
        and node.get("file") in other_files
        and node.get("name")
    }
    if not symbols:
        return {budget: None for budget in budgets}
    try:
        seed_text = (snapshot / seed).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {budget: None for budget in budgets}
    referenced = {
        name for name in symbols
        if len(name) >= 3 and re.search(r"\b" + re.escape(name) + r"\b", seed_text)
    }
    if not referenced:
        return {budget: None for budget in budgets}
    results: dict[int, float | None] = {}
    for budget in budgets:
        try:
            packed = pack_context(
                graph, seed, root_dir=str(snapshot), cochange_matrix=cochange,
                token_budget=budget, top_k=8,
            )
            markdown = str(packed.get("packed_markdown", ""))
            hits = sum(
                1 for name in referenced
                if re.search(r"\b" + re.escape(name) + r"\b", markdown)
            )
            results[budget] = hits / len(referenced)
        except Exception:
            results[budget] = None
    return results


def _percentile(samples: list[float], percentile: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    index = min(len(ordered) - 1, max(0, int(round((percentile / 100) * (len(ordered) - 1)))))
    return round(ordered[index], 3)


def _measure_index(repo: Path) -> dict[str, Any]:
    from scripts.initialize_and_index import main as initialize_and_index

    peak = 0
    stop = threading.Event()
    psutil_mod = None
    try:
        import psutil as psutil_mod  # type: ignore[no-redef]
    except ImportError:
        psutil_mod = None

    def sample() -> None:
        nonlocal peak
        if psutil_mod is None:
            return
        proc = psutil_mod.Process()
        while not stop.is_set():
            try:
                peak = max(peak, proc.memory_info().rss)
            except Exception:
                pass
            stop.wait(0.02)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    started = time.perf_counter()
    graph = build_ontology(str(repo))
    build_s = time.perf_counter() - started
    with tempfile.TemporaryDirectory(prefix="colmena_bench_idx_") as td:
        db_path = Path(td) / "core.lbug"
        index_started = time.perf_counter()
        with contextlib.redirect_stdout(StringIO()), contextlib.redirect_stderr(StringIO()):
            initialize_and_index(db_path=str(db_path), root_dir=str(repo))
        index_s = time.perf_counter() - index_started
        db_bytes = db_path.stat().st_size if db_path.is_file() else 0
    stop.set()
    sampler.join(timeout=2)
    edge_types = Counter(str(edge.get("type", "")) for edge in graph.edges)
    files_count = sum(1 for n in graph.nodes.values() if n.get("type") == "file")
    return {
        "files": files_count,
        "nodes": graph.node_count,
        "edges": graph.edge_count,
        "nodes_per_file": round(graph.node_count / files_count, 2) if files_count else 0.0,
        "edges_per_file": round(graph.edge_count / files_count, 2) if files_count else 0.0,
        "imports_file_edges": int(edge_types.get("imports_file", 0)),
        "call_edges": int(edge_types.get("calls", 0)),
        "depends_on_edges": int(edge_types.get("depends_on", 0)),
        "build_ontology_s": round(build_s, 3),
        "cold_index_s": round(index_s, 3),
        "db_bytes": db_bytes,
        "peak_rss_mb": round(peak / (1024 * 1024), 1) if peak else None,
    }


def _bootstrap_paired(
    commits: list[dict[str, dict[str, float]]],
    engine_a: str,
    engine_b: str,
    metric: str,
    resamples: int,
) -> dict[str, Any] | None:
    diffs = [
        commit[engine_a][metric] - commit[engine_b][metric]
        for commit in commits
        if engine_a in commit and engine_b in commit
    ]
    if not diffs or resamples <= 0:
        return None
    rng = random.Random(12345)
    n = len(diffs)
    samples: list[float] = []
    for _ in range(resamples):
        total = 0.0
        for _ in range(n):
            total += diffs[rng.randrange(n)]
        samples.append(total / n)
    samples.sort()
    lo = samples[int(0.025 * (resamples - 1))]
    hi = samples[int(0.975 * (resamples - 1))]
    return {
        "commits": n,
        "delta": round(statistics.mean(diffs), 4),
        "ci95": [round(lo, 4), round(hi, 4)],
    }


def _measure_localization(
    repo: Path, commits: list[dict[str, Any]], budgets: list[int],
    bootstrap_resamples: int = 1000, top_k: int = 8,
) -> dict[str, Any]:
    engine_names = ("colmena", "colmena_ast_only", "grep", "pagerank_ast")
    acc = {name: _empty_metrics() for name in engine_names}
    context_recall: dict[int, list[float]] = {budget: [] for budget in budgets}
    commit_metrics: list[dict[str, dict[str, float]]] = []
    evaluated_commits = 0
    with tempfile.TemporaryDirectory(prefix="colmena_bench_walk_") as td:
        for index, commit in enumerate(commits):
            snapshot = Path(td) / f"c{index}"
            if not _extract_snapshot(repo, commit["parent"], snapshot):
                continue
            files_in_snapshot = {
                Path(p).relative_to(snapshot).as_posix()
                for p in find_all_source_files(str(snapshot))
            }
            ground_truth = set(commit["files"]) & files_in_snapshot
            if len(ground_truth) < 2:
                continue
            graph = build_ontology(str(snapshot))
            cochange = mine_git_cochanges(
                max_commits=150, min_count=2, repo_dir=str(repo),
                until_commit=commit["parent"],
            )
            live = set(files_in_snapshot)
            evaluated_commits += 1
            seeds = sorted(ground_truth)[:4]
            per_engine: dict[str, list[dict[str, float]]] = {
                name: [] for name in acc
            }
            for seed in seeds:
                colmena = [
                    item["file"]
                    for item in rank_file_impact(
                        graph, seed, cochange_matrix=cochange, top_k=top_k,
                        live_files=live, semantic_backfill=False,
                    )
                ]
                colmena_ast_only = [
                    item["file"]
                    for item in rank_file_impact(
                        graph, seed, cochange_matrix=None, top_k=top_k,
                        live_files=live, semantic_backfill=False,
                    )
                ]
                grep = _grep_rank(snapshot, graph, seed, top_k=top_k, live_files=live)
                pagerank = _pagerank_rank(graph, seed, top_k=top_k, live_files=live)
                for name, ranked in (
                    ("colmena", colmena),
                    ("colmena_ast_only", colmena_ast_only),
                    ("grep", grep),
                    ("pagerank_ast", pagerank),
                ):
                    item_metrics = _metrics_for_ranking(
                        {seed: ranked}, ground_truth, seed, top_k=top_k
                    )
                    _merge_metrics(acc[name], item_metrics)
                    per_engine[name].append(item_metrics)
                context_scores = _context_recall(
                    graph, snapshot, seed,
                    sorted(ground_truth - {seed}), budgets, cochange,
                )
                for budget, value in context_scores.items():
                    if value is not None:
                        context_recall[budget].append(value)
            if all(per_engine[name] for name in acc):
                commit_metrics.append({
                    name: {
                        "mrr": statistics.mean(x["mrr"] for x in values),
                        "recall": statistics.mean(x["recall_at_k"] for x in values),
                        "precision": statistics.mean(x["precision_at_k"] for x in values),
                    }
                    for name, values in per_engine.items()
                })
    comparisons = [
        ("colmena", "grep"),
        ("colmena", "pagerank_ast"),
        ("colmena_ast_only", "pagerank_ast"),
        ("colmena", "colmena_ast_only"),
        ("pagerank_ast", "grep"),
    ]
    bootstrap: dict[str, dict[str, Any | None]] = {}
    for engine_a, engine_b in comparisons:
        label = f"{engine_a}_vs_{engine_b}"
        bootstrap[label] = {}
        for metric in ("mrr", "recall", "precision"):
            bootstrap[label][metric] = _bootstrap_paired(
                commit_metrics, engine_a, engine_b, metric, bootstrap_resamples
            )
    return {
        "commits_evaluated": evaluated_commits,
        "top_k": top_k,
        "ranking": {
            name: _summarize_metrics(value, top_k) for name, value in acc.items()
        },
        "bootstrap_ci": {
            "resamples": bootstrap_resamples,
            "comparisons": bootstrap,
        },
        "context_symbol_recall": {
            str(budget): (
                round(statistics.mean(values), 4) if values else None
            )
            for budget, values in context_recall.items()
        },
    }


async def _measure_mcp_latency(repo: Path, calls: int) -> dict[str, Any]:
    if calls <= 0:
        return {"skipped": "calls=0"}
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except Exception as exc:
        return {"skipped": f"mcp client unavailable: {exc}"}
    graph = build_ontology(str(repo))
    source_files = sorted(
        str(node.get("name", ""))
        for node in graph.nodes.values()
        if node.get("type") == "file" and node.get("name")
    )
    seed = source_files[0] if source_files else "README.md"
    function_names = sorted(
        str(node.get("name", ""))
        for node in graph.nodes.values()
        if node.get("type") == "function" and node.get("name")
    )
    symbol = function_names[0] if function_names else "main"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    env.pop("COLMENA_AUTO_COVERAGE_REFRESH", None)
    env.pop("COLMENA_TARGET_REPO", None)
    params = StdioServerParameters(
        command=sys.executable, args=["-P", "-m", "app.mcp_server_full"],
        cwd=str(repo), env=env,
    )
    probes = [
        ("impact_analysis", {"symbol": symbol}),
        ("select_tests", {"changed_files": [seed]}),
        ("pack_context", {"seed_file": seed, "token_budget": 500}),
        ("verify_claim", {"claim_type": "symbol_exists", "target": symbol}),
    ]
    samples: dict[str, list[float]] = {name: [] for name, _ in probes}
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            await session.call_tool("get_system_health", {})
            for name, args in probes:
                for _ in range(calls):
                    started = time.perf_counter()
                    await session.call_tool(name, args)
                    samples[name].append((time.perf_counter() - started) * 1000.0)
    return {
        name: {
            "iterations": len(values),
            "p50_ms": _percentile(values, 50),
            "p95_ms": _percentile(values, 95),
        }
        for name, values in samples.items()
    }


def _repo_commit(repo: Path) -> str | None:
    value = _git(repo, "rev-parse", "HEAD").strip()
    return value or None


def run(args: argparse.Namespace) -> dict[str, Any]:
    specs: list[tuple[str, str | None]] = []
    if args.repo:
        for item in args.repo:
            if "=" not in item:
                raise SystemExit(f"--repo expects name=path, got {item!r}")
            name, raw_path = item.split("=", 1)
            specs.append((name, raw_path))
    else:
        specs = [(name, None) for name in DEFAULT_NAMES]
    budgets = [int(value) for value in args.context_budgets.split(",") if value.strip()]
    results: dict[str, Any] = {}
    for name, raw_path in specs:
        repo = _resolve_repo(name, raw_path, clone=args.clone)
        if repo is None:
            results[name] = {"skipped": "repo not found; pass --repo name=path or --clone"}
            continue
        commit = _repo_commit(repo)
        entry: dict[str, Any] = {"repo": str(repo), "commit": commit}
        if args.no_index:
            entry["index"] = {"skipped": True}
        else:
            entry["index"] = _measure_index(repo)
        if args.no_localization:
            entry["localization"] = {"skipped": True}
        else:
            commits = _list_commits(repo, args.commits, scan=args.scan_commits)
            entry["localization"] = _measure_localization(
                repo, commits, budgets,
                bootstrap_resamples=args.bootstrap_resamples,
                top_k=args.top_k,
            )
        if args.no_mcp:
            entry["mcp_latency"] = {"skipped": True}
        else:
            entry["mcp_latency"] = asyncio.run(_measure_mcp_latency(repo, args.mcp_calls))
        results[name] = entry
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "repos": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", action="append", default=None, help="name=local_path")
    parser.add_argument("--clone", action="store_true", help="Clone missing built-in repos")
    parser.add_argument("--commits", type=int, default=8)
    parser.add_argument(
        "--scan-commits", type=int, default=2000,
        help="Maximum recent git commits inspected to find multi-file commits",
    )
    parser.add_argument(
        "--top-k", type=int, default=8,
        help="Ranking cutoff for MRR/Recall@K/Precision@K",
    )
    parser.add_argument("--bootstrap-resamples", type=int, default=1000)
    parser.add_argument("--context-budgets", default="2000,4000")
    parser.add_argument("--mcp-calls", type=int, default=15)
    parser.add_argument("--no-index", action="store_true")
    parser.add_argument("--no-localization", action="store_true")
    parser.add_argument("--no-mcp", action="store_true")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    report = run(args)
    text = json.dumps(report, indent=2, default=str)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
