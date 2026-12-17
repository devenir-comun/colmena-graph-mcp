"""Benchmark pytest-testmon against Colmena-style selection on Python repos.

Run with an isolated Python environment that has pytest-testmon plus the target
repository's test dependencies installed (use --python). The script measures,
for recent multi-file commits, testmon's selected test count and changed-test
recall after a baseline `--testmon` run on the parent snapshot. It is an
optional external baseline: no extra dependency is added to the product.

Example:
  python scripts/benchmark_testmon.py \
    --python /path/to/venv/bin/python \
    --repo click=/path/to/click --repo httpx=/path/to/httpx \
    --commits 10 --out benchmark-results/testmon.json
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import benchmark_e2e as bench  # noqa: E402

_PASS_COUNT_RE = re.compile(r"(\d+) passed")
_TEST_LINE_RE = re.compile(
    r"^(tests/[^\s:]+::\S+)\s+(?:PASSED|FAILED|ERROR)", re.MULTILINE
)


def _extract(repo: Path, commit: str, dest: Path) -> bool:
    return bench._extract_snapshot(repo, commit, dest)


def _run_pytest(python: str, snapshot: Path, args: list[str], timeout: float = 600.0) -> tuple[int, str, float]:
    started = time.perf_counter()
    env = os.environ.copy()
    # Import the package under test from the snapshot (src-layout repos like
    # click need snapshot/src; flat-layout repos need the snapshot root), not
    # from any installed copy in the benchmark environment.
    entries = [str(snapshot / "src") if (snapshot / "src").is_dir() else str(snapshot)]
    if env.get("PYTHONPATH"):
        entries.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(entries)
    proc = subprocess.run(
        [python, "-m", "pytest", *args],
        cwd=str(snapshot),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout + proc.stderr, time.perf_counter() - started


def _copy_files(src: Path, dst: Path, files: list[str]) -> None:
    for rel in files:
        source = src / rel
        target = dst / rel
        if source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def _run_repo(
    name: str, repo: Path, python: str, commits_limit: int, scan_commits: int,
) -> dict[str, Any]:
    commits = bench._list_commits(repo, commits_limit, scan=scan_commits)
    records: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix=f"testmon_bench_{name}_") as td:
        root = Path(td)
        for index, commit in enumerate(commits):
            parent = root / f"p{index}"
            child = root / f"c{index}"
            if not (_extract(repo, commit["parent"], parent) and _extract(repo, commit["sha"], child)):
                continue
            # --testmon-forceselect keeps selection active even when the
            # repository's pytest addopts use -m/-k selectors (e.g. click's
            # `-m 'not stress'`), while still honoring those selectors.
            rc, out, baseline_s = _run_pytest(
                python, parent,
                ["-q", "--testmon", "--testmon-forceselect", "--tb=no", "--color=no"],
            )
            match = _PASS_COUNT_RE.search(out)
            total_tests = int(match.group(1)) if match else 0
            if rc != 0 or total_tests == 0:
                records.append({
                    "commit": commit["sha"][:10],
                    "skipped": "baseline pytest failed or no passed count",
                    "returncode": rc,
                })
                continue
            _copy_files(child, parent, commit["files"])
            rc2, out2, selected_s = _run_pytest(
                python, parent,
                [
                    "-v", "--testmon", "--testmon-forceselect", "--tb=no",
                    "--color=no", "-p", "no:cacheprovider",
                ],
            )
            selected = sorted(set(_TEST_LINE_RE.findall(out2)))
            changed_tests = [
                f for f in commit["files"]
                if f.startswith("tests/") and f.endswith(".py")
            ]
            selected_files = {line.split("::", 1)[0] for line in selected}
            recall = (
                sum(1 for f in changed_tests if f in selected_files) / len(changed_tests)
                if changed_tests else None
            )
            records.append({
                "commit": commit["sha"][:10],
                "changed_files": len(commit["files"]),
                "baseline_passed": total_tests,
                "selected_tests": len(selected),
                "reduction_pct": round(100.0 * (1 - len(selected) / total_tests), 1),
                "changed_test_files": changed_tests,
                "changed_test_file_recall": round(recall, 4) if recall is not None else None,
                "baseline_s": round(baseline_s, 2),
                "selected_s": round(selected_s, 2),
                "returncode": rc2,
            })
    valid = [r for r in records if "reduction_pct" in r]
    return {
        "commits_requested": commits_limit,
        "commits_measured": len(valid),
        "mean_reduction_pct": (
            round(statistics.mean(r["reduction_pct"] for r in valid), 2) if valid else None
        ),
        "mean_baseline_s": (
            round(statistics.mean(r["baseline_s"] for r in valid), 2) if valid else None
        ),
        "mean_selected_s": (
            round(statistics.mean(r["selected_s"] for r in valid), 2) if valid else None
        ),
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", required=True, help="Python in venv with pytest-testmon")
    parser.add_argument("--repo", action="append", required=True, help="name=local_path")
    parser.add_argument("--commits", type=int, default=10)
    parser.add_argument("--scan-commits", type=int, default=2000)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    report: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": args.python,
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
        report["repos"][name] = _run_repo(
            name, repo, args.python, args.commits, args.scan_commits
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
