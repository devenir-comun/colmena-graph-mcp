"""Benchmark Colmena pack_context against Aider's real RepoMap class.

Run with a Python environment that has both this package and `aider-chat`
installed (for example an isolated lab venv). Aider is optional: the script
reports a clear error instead of breaking the base install if it is missing.

Metrics follow the context-precision protocol used for Colmena: walk-forward
snapshots, reference symbols from touched files mentioned in the seed file,
symbol recall, and touched-token precision at the requested budgets.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import contextlib
import io as stdio
import json
from pathlib import Path
import re
import statistics
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.code_intel import build_ontology  # noqa: E402
from infra.code_intel.ast_parser import find_all_source_files  # noqa: E402
from infra.code_intel.cochange import mine_git_cochanges  # noqa: E402
from infra.code_intel.context_packer import pack_context  # noqa: E402
from scripts import benchmark_e2e as bench  # noqa: E402

_FILE_HEADING_RE = re.compile(r"^(\S.*?\.[A-Za-z0-9_]+):\s*$")


def _rough_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _repomap_file_blocks(text: str) -> dict[str, str]:
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        match = _FILE_HEADING_RE.match(line)
        if match:
            current = match.group(1).replace("\\", "/")
            blocks.setdefault(current, [])
            continue
        if current is not None:
            blocks[current].append(line)
    return {path: "\n".join(lines) for path, lines in blocks.items()}


def _referenced_symbols(
    snapshot: Path, seed: str, other_files: list[str], symbols_by_file: dict[str, set[str]],
) -> set[str]:
    try:
        seed_text = (snapshot / seed).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    referenced: set[str] = set()
    for file_name in other_files:
        for symbol in symbols_by_file.get(file_name, set()):
            if len(symbol) >= 3 and re.search(r"\b" + re.escape(symbol) + r"\b", seed_text):
                referenced.add(symbol)
    return referenced


def _symbol_hits(text: str, referenced: set[str]) -> int:
    return sum(
        1 for symbol in referenced
        if re.search(r"\b" + re.escape(symbol) + r"\b", text)
    )


def _colmena_metrics(
    graph: Any, snapshot: Path, seed: str, touched: set[str],
    referenced: set[str], budgets: list[int], cochange: dict[str, Any], top_k: int,
) -> dict[int, dict[str, float]]:
    out: dict[int, dict[str, float]] = {}
    for budget in budgets:
        packed = pack_context(
            graph, seed, root_dir=str(snapshot), cochange_matrix=cochange,
            token_budget=budget, top_k=top_k,
        )
        markdown = str(packed.get("packed_markdown", ""))
        neighbors = packed.get("neighbors_included", [])
        total = int(packed.get("tokens_used", 0) or 0)
        neighbor_tokens = sum(int(n.get("tokens", 0) or 0) for n in neighbors)
        seed_tokens = max(0, total - neighbor_tokens)
        touched_tokens = sum(
            int(n.get("tokens", 0) or 0) for n in neighbors
            if str(n.get("file", "")) in touched
        )
        out[budget] = {
            "symbol_recall": (
                _symbol_hits(markdown, referenced) / len(referenced)
                if referenced else 0.0
            ),
            "touched_token_precision": (
                (seed_tokens + touched_tokens) / total if total > 0 else 0.0
            ),
            "neighbor_token_share": neighbor_tokens / total if total > 0 else 0.0,
        }
    return out


def _repomap_metrics(
    repo_map_cls: Any, model: Any, io_obj: Any, snapshot: Path,
    seed: str, all_files: list[str], touched: set[str], referenced: set[str],
    budgets: list[int],
) -> dict[int, dict[str, float]]:
    out: dict[int, dict[str, float]] = {}
    for budget in budgets:
        with contextlib.redirect_stdout(stdio.StringIO()), contextlib.redirect_stderr(stdio.StringIO()):
            repo_map = repo_map_cls(
                map_tokens=budget, root=str(snapshot), main_model=model,
                io=io_obj, max_context_window=None,
            )
            try:
                text = repo_map.get_repo_map(
                    chat_files=[str(snapshot / seed)],
                    other_files=all_files,
                ) or ""
            finally:
                cache = getattr(repo_map, "TAGS_CACHE", None)
                if cache is not None and hasattr(cache, "close"):
                    try:
                        cache.close()
                    except Exception:
                        pass
        blocks = _repomap_file_blocks(text)
        total = _rough_tokens(text)
        seed_tokens = sum(
            _rough_tokens(block) for path, block in blocks.items() if path == seed
        )
        touched_tokens = sum(
            _rough_tokens(block) for path, block in blocks.items() if path in touched
        )
        out[budget] = {
            "symbol_recall": (
                _symbol_hits(text, referenced) / len(referenced) if referenced else 0.0
            ),
            "touched_token_precision": (
                (seed_tokens + touched_tokens) / total if total > 0 else 0.0
            ),
            "neighbor_token_share": (
                max(0, total - seed_tokens) / total if total > 0 else 0.0
            ),
        }
    return out


def _evaluate_repo(
    name: str, repo: Path, commits_limit: int, scan_commits: int,
    budgets: list[int], top_k: int, seed_limit: int,
    repo_map_cls: Any, model: Any, io_obj: Any,
) -> dict[str, Any]:
    commits = bench._list_commits(repo, commits_limit, scan=scan_commits)
    values: dict[str, dict[str, dict[int, list[float]]]] = {
        engine: {metric: {budget: [] for budget in budgets}
                 for metric in ("symbol_recall", "touched_token_precision", "neighbor_token_share")}
        for engine in ("colmena", "repomap")
    }
    evaluated = 0
    with tempfile.TemporaryDirectory(prefix=f"repomap_bench_{name}_") as td:
        root = Path(td)
        for index, commit in enumerate(commits):
            snapshot = root / f"c{index}"
            if not bench._extract_snapshot(repo, commit["parent"], snapshot):
                continue
            present = {
                Path(path).relative_to(snapshot).as_posix()
                for path in find_all_source_files(str(snapshot))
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
                    file_name = str(node["file"]).replace("\\", "/")
                    if node.get("name"):
                        symbols_by_file[file_name].add(str(node["name"]))
            all_files = [str(snapshot / rel) for rel in sorted(present)]
            for seed in gt[:seed_limit]:
                other = [file_name for file_name in gt if file_name != seed]
                referenced = _referenced_symbols(snapshot, seed, other, symbols_by_file)
                if not referenced:
                    continue
                touched = set(other)
                colmena = _colmena_metrics(
                    graph, snapshot, seed, touched, referenced, budgets, cochange, top_k
                )
                repomap = _repomap_metrics(
                    repo_map_cls, model, io_obj, snapshot, seed, all_files,
                    touched, referenced, budgets,
                )
                for engine, engine_values in (("colmena", colmena), ("repomap", repomap)):
                    for budget, metrics in engine_values.items():
                        for metric, value in metrics.items():
                            values[engine][metric][budget].append(value)
            evaluated += 1
    summary = {
        engine: {
            metric: {
                str(budget): (
                    round(statistics.mean(samples), 4) if samples else None
                )
                for budget, samples in per_budget.items()
            }
            for metric, per_budget in metrics.items()
        }
        for engine, metrics in values.items()
    }
    return {
        "commits_evaluated": evaluated,
        "seed_limit": seed_limit,
        "summary": summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", action="append", required=True, help="name=local_path")
    parser.add_argument("--commits", type=int, default=10)
    parser.add_argument("--scan-commits", type=int, default=250)
    parser.add_argument("--budgets", default="2000,4000")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--seed-limit", type=int, default=3)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    try:
        from aider.io import InputOutput
        from aider.models import Model
        from aider.repomap import RepoMap
    except ImportError as exc:
        raise SystemExit(
            "aider-chat is required for this baseline; run with an isolated lab "
            f"environment that has aider-chat installed ({exc})"
        ) from exc
    model = Model("gpt-4o-mini")
    io_obj = InputOutput(yes=True)
    budgets = [int(item) for item in args.budgets.split(",") if item.strip()]
    report: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "batch": {"commits": args.commits, "budgets": budgets, "top_k": args.top_k},
        "repos": {},
    }
    for item in args.repo:
        if "=" not in item:
            raise SystemExit(f"--repo expects name=path, got {item!r}")
        name, raw_path = item.split("=", 1)
        repo = Path(raw_path).expanduser().resolve()
        if not repo.is_dir():
            report["repos"][name] = {"skipped": f"repo not found: {repo}"}
            continue
        report["repos"][name] = _evaluate_repo(
            name, repo, args.commits, args.scan_commits, budgets,
            args.top_k, args.seed_limit, RepoMap, model, io_obj,
        )
    text = json.dumps(report, indent=2, default=str)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
