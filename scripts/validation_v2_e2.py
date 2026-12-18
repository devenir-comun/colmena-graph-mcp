"""E2 (validation v2): regression-test selection, revert-the-fix protocol.

Screening (deterministic, outcome-blind): chronological commits whose
subject matches a fix pattern and whose diff touches >=1 source and
>=1 test file (20 eligible burn-in skipped). Confirmation: the fix
commit's changed test files, checked out onto the parent, must fail on
the parent and pass at the fix commit. Scoring builds the graph on the
parent+tests tree and runs select_tests_for_changes at depths 1..5.

Repo test commands: click/rich=pytest, gin=go test, zod=vitest,
axum=cargo test. The coverage-context arm and pytest-testmon replica
are recorded NOT_RUN unless enabled (see --with-coverage).

Reproduce (pilot scale):
  python scripts/validation_v2_e2.py --repo click=/path/click \
    --confirmed-target 15 --attempts-cap 120 \
    --out docs/validation/v2/e2_rts_pilot.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infra.code_intel.ast_parser import is_source_file  # noqa: E402
from infra.code_intel.ontology_builder import build_ontology  # noqa: E402
from infra.code_intel.test_selector import select_tests_for_changes  # noqa: E402

SEED = 20261218
BURN_IN = 20
FIX_RE = re.compile(r"\bfix\b", re.IGNORECASE)


def _is_test_file(rel: str) -> bool:
    low = rel.lower()
    base = low.rsplit("/", 1)[-1]
    return (
        "/tests/" in low or low.startswith("tests/") or "/test/" in low
        or base.startswith("test_") or base.endswith("_test.go")
        or "_test.go" in base or ".test." in base or ".spec." in base
        or base.endswith("_test.rs") or "/tests/" in low
    )


def _git(repo: Path, *args: str, timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def _candidates(repo: Path, scan: int = 8000, any_subject: bool = False):
    out = _git(repo, "log", f"-n{scan}", "--pretty=format:%H %P%x09%s").stdout
    cand = []
    for line in out.splitlines():
        parts = line.split("\t", 1)
        if len(parts) < 2:
            continue
        head, subject = parts[0].split(), parts[1]
        if len(head) >= 2 and (any_subject or FIX_RE.search(subject)):
            cand.append((head[0], head[1]))
    cand.reverse()
    return cand


def _changed_files(repo: Path, sha: str) -> list[str]:
    out = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha).stdout
    return [ln.strip().replace("\\", "/") for ln in out.splitlines() if ln.strip()]


class Runner:
    def __init__(self, kind: str, worktree: Path):
        self.kind = kind
        self.wt = worktree

    def run_file(self, rel: str) -> tuple[bool, str]:
        if self.kind == "pytest":
            env = dict(os.environ)
            env["PYTHONPATH"] = str(self.wt / "src") + os.pathsep + env.get("PYTHONPATH", "")
            r = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider", rel],
                cwd=self.wt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, env=env,
            )
            return r.returncode == 0, (r.stdout + r.stderr)[-2000:]
        if self.kind == "go":
            pkg_dir = str(Path(rel).parent)
            r = subprocess.run(
                ["go", "test", f"./{pkg_dir}/..."],
                cwd=self.wt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            return r.returncode == 0, (r.stdout + r.stderr)[-2000:]
        if self.kind == "vitest":
            r = subprocess.run(
                ["npx", "vitest", "run", rel],
                cwd=self.wt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            return r.returncode == 0, (r.stdout + r.stderr)[-2000:]
        if self.kind == "cargo":
            r = subprocess.run(
                ["cargo", "test", "--quiet"],
                cwd=self.wt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
            )
            return r.returncode == 0, (r.stdout + r.stderr)[-2000:]
        raise ValueError(self.kind)


def evaluate_repo(name: str, repo: Path, kind: str, target: int, attempts_cap: int, any_subject: bool = False) -> dict:
    t0 = time.time()
    funnel = {"candidates_fix_subject": 0, "eligible_src_test": 0, "attempted": 0, "confirmed": 0}
    confirmed: list[dict] = []
    cand = _candidates(repo, any_subject=any_subject)
    funnel["candidates_fix_subject"] = len(cand)
    eligible_seen = 0
    with tempfile.TemporaryDirectory(prefix=f"e2_{name}_") as td:
        tmp = Path(td)
        for sha, parent in cand:
            if funnel["attempted"] >= attempts_cap or len(confirmed) >= target:
                break
            files = _changed_files(repo, sha)
            src_files = [f for f in files if is_source_file(f) and not _is_test_file(f)]
            test_files = [f for f in files if _is_test_file(f)][:6]
            if not src_files or not test_files:
                continue
            eligible_seen += 1
            if eligible_seen <= BURN_IN:
                continue
            funnel["eligible_src_test"] += 1
            funnel["attempted"] += 1
            wt_parent = tmp / f"p_{sha[:10]}"
            wt_fix = tmp / f"f_{sha[:10]}"
            try:
                if _git(repo, "worktree", "add", "--detach", str(wt_parent), parent).returncode != 0:
                    continue
                if _git(repo, "worktree", "add", "--detach", str(wt_fix), sha).returncode != 0:
                    continue
                _git(wt_parent, "checkout", sha, "--", *test_files)
                runner_p = Runner(kind, wt_parent)
                failing = []
                for tf in test_files:
                    ok, _out = runner_p.run_file(tf)
                    if not ok:
                        failing.append(tf)
                if not failing:
                    continue
                runner_f = Runner(kind, wt_fix)
                all_pass = all(runner_f.run_file(tf)[0] for tf in test_files)
                if not all_pass:
                    continue
                # confirmed bug: score depths on parent+tests tree
                graph = build_ontology(str(wt_parent))
                all_tests = sorted(
                    str(n.get("name", "")).replace("\\", "/")
                    for n in graph.nodes.values()
                    if n.get("type") == "file" and _is_test_file(str(n.get("name", "")).replace("\\", "/"))
                )
                per_depth = {}
                for depth in (1, 2, 3, 4, 5):
                    sel = select_tests_for_changes(graph, src_files, max_depth=depth)
                    chosen = [
                        str(t.get("test_file", "")).replace("\\", "/")
                        for t in sel.get("selected_tests", [])
                    ]
                    hit = any(f in chosen for f in failing)
                    per_depth[str(depth)] = {
                        "caught": hit,
                        "recall_failing_files": (
                            sum(1 for f in failing if f in chosen) / len(failing)),
                        "selected_n": len(chosen),
                        "reduction_pct": (
                            round(100.0 * (1 - len(chosen) / len(all_tests)), 2)
                            if all_tests else None),
                        "fallback_full": bool(sel.get("fallback_full_suite")),
                    }
                confirmed.append({
                    "sha": sha, "parent": parent,
                    "src_files": src_files, "failing_test_files": failing,
                    "depths": per_depth,
                })
                funnel["confirmed"] += 1
                print(f"  [{name}] confirmed {len(confirmed)}/{target} at {sha[:10]} "
                      f"d2catch={per_depth['2']['caught']}", flush=True)
            finally:
                for wt in (wt_parent, wt_fix):
                    if wt.exists():
                        _git(repo, "worktree", "remove", "--force", str(wt), timeout=120)
    # aggregate depth curve
    curve = {}
    for depth in ("1", "2", "3", "4", "5"):
        rows = [c["depths"][depth] for c in confirmed]
        curve[depth] = {
            "caught_rate": round(statistics.mean(1.0 if r["caught"] else 0.0 for r in rows), 4) if rows else None,
            "mean_recall_failing_files": round(statistics.mean(r["recall_failing_files"] for r in rows), 4) if rows else None,
            "mean_reduction_pct": round(statistics.mean(r["reduction_pct"] for r in rows if r["reduction_pct"] is not None), 2) if rows else None,
            "n": len(rows),
        }
    return {
        "repo": name, "kind": kind,
        "funnel": funnel,
        "confirmed": confirmed,
        "depth_curve": curve,
        "coverage_arm": "NOT_RUN",
        "testmon_replica": "NOT_RUN",
        "seconds": round(time.time() - t0, 1),
        "environment": {"platform": platform.platform(), "python": platform.python_version()},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", action="append", required=True, help="name=/path (kind inferred)")
    ap.add_argument("--confirmed-target", type=int, default=15)
    ap.add_argument("--attempts-cap", type=int, default=120)
    ap.add_argument("--any-subject", action="store_true",
                    help="drop fix-subject filter (confirmation rule unchanged)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    kind_by_name = {"click": "pytest", "rich": "pytest", "gin": "go", "zod": "vitest", "axum": "cargo"}
    results = []
    for spec in args.repo:
        name, path = spec.split("=", 1)
        kind = kind_by_name.get(name, "pytest")
        print(f"[{name}] kind={kind} screening...", flush=True)
        results.append(evaluate_repo(name, Path(path), kind, args.confirmed_target, args.attempts_cap, any_subject=args.any_subject))
    out = {
        "experiment": "E2",
        "claim_label": "pilot (target below powered N=50/repo unless confirmed counters reach it)",
        "depths": [1, 2, 3, 4, 5],
        "per_repo": results,
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
