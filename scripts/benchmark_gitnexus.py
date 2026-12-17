"""Head-to-head Colmena vs GitNexus benchmark harness (optional external tool).

Requires Node.js/npx and network access on first run to fetch the pinned
GitNexus npm package. GitNexus is executed in isolated temporary snapshots so
the local clones are not modified. Results are evidence-oriented and record
both wins and losses; this script does not alter the ranking formula.

Example:
  python scripts/benchmark_gitnexus.py \
    --repo click=D:/colmena-eval/click --repo zod=D:/colmena-eval/zod \
    --repo gin=D:/colmena-eval/gin --repo fastapi=D:/colmena-eval/fastapi \
    --commits 30 --top-k 8 --out benchmark-results/gitnexus.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.code_intel import build_ontology  # noqa: E402
from infra.code_intel.ast_parser import find_all_source_files  # noqa: E402
from infra.code_intel.cochange import mine_git_cochanges  # noqa: E402
from infra.code_intel.impact_analyzer import rank_file_impact  # noqa: E402
from scripts import benchmark_e2e as bench  # noqa: E402

GITNEXUS_VERSION = "1.6.12"
_GITNEXUS_JS: str | None = None


def _npx() -> str:
    return shutil.which("npx") or "npx.cmd"


def _gitnexus_cmd(*args: str) -> list[str]:
    if _GITNEXUS_JS:
        node = shutil.which("node") or "node"
        return [node, _GITNEXUS_JS, *args]
    return [_npx(), "--yes", f"gitnexus@{GITNEXUS_VERSION}", *args]


def _run_process(
    command: list[str], timeout: float = 300.0,
) -> tuple[str, str, int, float, float | None]:
    started = time.perf_counter()
    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    peak = 0
    stop = threading.Event()
    psutil_mod: Any = None
    try:
        import psutil as psutil_mod  # type: ignore[no-redef]
    except ImportError:
        psutil_mod = None

    def sample() -> None:
        nonlocal peak
        if psutil_mod is None:
            return
        try:
            root = psutil_mod.Process(proc.pid)
        except Exception:
            return
        while not stop.is_set():
            try:
                rss = root.memory_info().rss
                for child in root.children(recursive=True):
                    try:
                        rss += child.memory_info().rss
                    except Exception:
                        pass
                peak = max(peak, rss)
            except Exception:
                pass
            stop.wait(0.05)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        raise
    finally:
        stop.set()
        sampler.join(timeout=2)
    elapsed = time.perf_counter() - started
    peak_mb = round(peak / (1024 * 1024), 1) if peak else None
    return out, err, proc.returncode, round(elapsed, 3), peak_mb


def _parse_json_output(stdout: str) -> Any:
    text = stdout.strip()
    try:
        return json.loads(text)
    except ValueError:
        start = min(
            (idx for idx in (text.find("{"), text.find("[")) if idx >= 0),
            default=-1,
        )
        if start < 0:
            raise
        end = max(text.rfind("}"), text.rfind("]"))
        return json.loads(text[start:end + 1])


def _run_json(command: list[str], timeout: float = 120.0) -> tuple[Any, float]:
    out, err, code, elapsed, _peak = _run_process(command, timeout=timeout)
    if code != 0:
        raise RuntimeError(
            f"command failed ({code}): {' '.join(command[:4])}\n"
            f"{out[-400:]}\n{err[-400:]}"
        )
    return _parse_json_output(out), elapsed


def _markdown_table_rows(markdown: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in markdown.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if not cells or cells[0] in {"---", "property id", "id", "l", "t"}:
            continue
        if all(set(cell) <= {"-", " "} for cell in cells):
            continue
        rows.append(cells)
    return rows


def _remove_alias(alias: str) -> None:
    try:
        _run_process(_gitnexus_cmd("remove", alias), timeout=60.0)
    except Exception:
        pass


def _analyze_snapshot(
    snapshot: Path, alias: str, timeout: float = 300.0, collect_stats: bool = True,
) -> dict[str, Any]:
    out, err, code, elapsed, peak_mb = _run_process(
        _gitnexus_cmd(
            "analyze", "--skip-git", "--skip-agents-md", "--name", alias, str(snapshot)
        ),
        timeout=timeout,
    )
    if code != 0:
        raise RuntimeError(
            f"gitnexus analyze failed ({code}) for {alias}:\n{out[-500:]}\n{err[-500:]}"
        )
    if not collect_stats:
        return {"analyze_s": elapsed}
    meta_path = snapshot / ".gitnexus" / "meta.json"
    meta: dict[str, Any] = {}
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    edge_types: dict[str, int] = {}
    try:
        cypher, _ = _run_json(
            _gitnexus_cmd(
                "cypher",
                "MATCH ()-[r:CodeRelation]->() RETURN r.type AS t, count(*) AS c",
                "--repo", alias,
            ),
            timeout=120.0,
        )
        for row in _markdown_table_rows(str(cypher.get("markdown", ""))):
            if len(row) >= 2:
                try:
                    edge_types[row[0]] = int(row[1])
                except ValueError:
                    continue
    except Exception as exc:
        edge_types = {"error": str(exc)[:120]}  # type: ignore[dict-item]
    disk_bytes = 0
    nexus_dir = snapshot / ".gitnexus"
    if nexus_dir.is_dir():
        disk_bytes = sum(
            path.stat().st_size for path in nexus_dir.rglob("*") if path.is_file()
        )
    return {
        "analyze_s": elapsed,
        "peak_rss_mb": peak_mb,
        "disk_bytes": disk_bytes,
        "stats": meta.get("stats", {}),
        "edge_types": edge_types,
    }


def _gitnexus_impact_ranked(
    alias: str, seed: str, depth: int = 2,
) -> tuple[list[str], int, int]:
    payload, _ = _run_json(
        _gitnexus_cmd(
            "impact", seed, "--repo", alias, "--depth", str(depth), "--include-tests"
        ),
        timeout=120.0,
    )
    by_depth = payload.get("byDepth") if isinstance(payload, dict) else {}
    ranked: list[str] = []
    if isinstance(by_depth, dict):
        keys = sorted(by_depth, key=lambda value: int(value) if str(value).isdigit() else 99)
        for key in keys:
            entries = by_depth[key]
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                file_path = entry.get("filePath")
                if isinstance(file_path, str) and file_path and file_path != seed:
                    if file_path not in ranked:
                        ranked.append(file_path)
    raw_tokens = max(1, len(json.dumps(payload, ensure_ascii=False)) // 4)
    impacted = int(payload.get("impactedCount", len(ranked))) if isinstance(payload, dict) else len(ranked)
    return ranked, raw_tokens, impacted


def _cold_index(repo: Path, name: str, alias_suffix: str) -> dict[str, Any]:
    commit = bench._git(repo, "rev-parse", "HEAD").strip() or "HEAD"
    alias = f"colmena-bench-{name}-{alias_suffix}"
    with tempfile.TemporaryDirectory(prefix=f"gitnexus_cold_{name}_") as td:
        snapshot = Path(td) / "repo"
        if not bench._extract_snapshot(repo, commit, snapshot):
            return {"skipped": "snapshot extraction failed"}
        try:
            metrics = _analyze_snapshot(snapshot, alias)
        finally:
            _remove_alias(alias)
    return {"commit": commit, **metrics}


def _walk_forward(
    repo: Path, name: str, commits_limit: int, scan_commits: int,
    top_k: int, depth: int, bootstrap_resamples: int,
) -> dict[str, Any]:
    commits = bench._list_commits(repo, commits_limit, scan=scan_commits)
    engines = ("colmena", "gitnexus_depth2")
    acc = {engine: bench._empty_metrics() for engine in engines}
    commit_metrics: list[dict[str, dict[str, float]]] = []
    gitnexus_tokens: list[int] = []
    colmena_tokens: list[int] = []
    gitnexus_impacted: list[int] = []
    evaluated = 0
    with tempfile.TemporaryDirectory(prefix=f"gitnexus_walk_{name}_") as td:
        for index, commit in enumerate(commits):
            snapshot = Path(td) / f"c{index}"
            if not bench._extract_snapshot(repo, commit["parent"], snapshot):
                continue
            files_in_snapshot = {
                Path(path).relative_to(snapshot).as_posix()
                for path in find_all_source_files(str(snapshot))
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
            alias = f"colmena-bench-{name}-c{index}"
            try:
                _analyze_snapshot(snapshot, alias, collect_stats=False)
                per_engine: dict[str, list[dict[str, float]]] = {
                    engine: [] for engine in engines
                }
                seeds = sorted(ground_truth)[:4]
                for seed in seeds:
                    colmena_ranked = [
                        item["file"]
                        for item in rank_file_impact(
                            graph, seed, cochange_matrix=cochange, top_k=top_k,
                            live_files=live, semantic_backfill=False,
                        )
                    ]
                    gitnexus_ranked, raw_tokens, impacted = _gitnexus_impact_ranked(
                        alias, seed, depth=depth
                    )
                    gitnexus_ranked = gitnexus_ranked[:top_k]
                    gitnexus_tokens.append(raw_tokens)
                    colmena_tokens.append(
                        max(1, len(json.dumps(colmena_ranked, ensure_ascii=False)) // 4)
                    )
                    gitnexus_impacted.append(impacted)
                    for engine, ranked in (
                        ("colmena", colmena_ranked),
                        ("gitnexus_depth2", gitnexus_ranked),
                    ):
                        item_metrics = bench._metrics_for_ranking(
                            {seed: ranked}, ground_truth, seed, top_k=top_k
                        )
                        bench._merge_metrics(acc[engine], item_metrics)
                        per_engine[engine].append(item_metrics)
                evaluated += 1
                if all(per_engine[engine] for engine in engines):
                    commit_metrics.append({
                        engine: {
                            "mrr": statistics.mean(x["mrr"] for x in values),
                            "recall": statistics.mean(
                                x["recall_at_k"] for x in values
                            ),
                            "precision": statistics.mean(
                                x["precision_at_k"] for x in values
                            ),
                        }
                        for engine, values in per_engine.items()
                    })
            finally:
                _remove_alias(alias)
    comparisons: dict[str, dict[str, Any | None]] = {}
    for metric in ("mrr", "recall", "precision"):
        comparisons[metric] = bench._bootstrap_paired(
            commit_metrics, "colmena", "gitnexus_depth2", metric,
            bootstrap_resamples,
        )
    return {
        "commits_requested": commits_limit,
        "commits_evaluated": evaluated,
        "top_k": top_k,
        "gitnexus_depth": depth,
        "ranking": {
            engine: bench._summarize_metrics(value, top_k)
            for engine, value in acc.items()
        },
        "bootstrap_ci": {
            "resamples": bootstrap_resamples,
            "colmena_vs_gitnexus_depth2": comparisons,
        },
        "output_tokens_proxy": {
            "method": "len(json.dumps(payload)) // 4",
            "colmena_mean": (
                round(statistics.mean(colmena_tokens), 1) if colmena_tokens else None
            ),
            "gitnexus_mean": (
                round(statistics.mean(gitnexus_tokens), 1)
                if gitnexus_tokens else None
            ),
        },
        "gitnexus_mean_impacted": (
            round(statistics.mean(gitnexus_impacted), 1) if gitnexus_impacted else None
        ),
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    global _GITNEXUS_JS
    _GITNEXUS_JS = args.gitnexus_js
    specs: list[tuple[str, str]] = []
    for item in args.repo:
        if "=" not in item:
            raise SystemExit(f"--repo expects name=path, got {item!r}")
        name, raw_path = item.split("=", 1)
        specs.append((name, raw_path))
    results: dict[str, Any] = {}
    for name, raw_path in specs:
        repo = Path(raw_path).expanduser().resolve()
        if not repo.is_dir():
            results[name] = {"skipped": f"repo not found: {repo}"}
            continue
        entry: dict[str, Any] = {"repo": str(repo)}
        if not args.no_cold_index:
            entry["cold_index"] = _cold_index(repo, name, "cold")
        if not args.no_walk_forward:
            entry["walk_forward"] = _walk_forward(
                repo, name, args.commits, args.scan_commits,
                args.top_k, args.depth, args.bootstrap_resamples,
            )
        results[name] = entry
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "gitnexus_version": GITNEXUS_VERSION,
        "node": shutil.which("node"),
        "repos": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", action="append", required=True, help="name=local_path")
    parser.add_argument("--commits", type=int, default=30)
    parser.add_argument("--scan-commits", type=int, default=2000)
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--depth", type=int, default=2)
    parser.add_argument("--bootstrap-resamples", type=int, default=1000)
    parser.add_argument(
        "--gitnexus-js", default=None,
        help="Optional path to gitnexus/dist/cli/index.js for direct node execution",
    )
    parser.add_argument("--no-cold-index", action="store_true")
    parser.add_argument("--no-walk-forward", action="store_true")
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
