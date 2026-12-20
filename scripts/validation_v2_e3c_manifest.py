"""E3c manifest builder (consolidation Phase D'): epistemic instrument.

Tasks (ground truth deterministic, no Colmena labelling functions):
- K1 joint (graph x history): test-selection and PR-risk tasks from
  real commits (same construction rules as the frozen E3 manifest).
- K2 freshness drills: index at T0, mutate the tree, query at T1.
  Deterministic edits; scoring checks stale detection in tool output.
- K3 dynamics: K1-style questions asked at commit T and T+delta with
  ground truth recomputed per snapshot (SCIP edges at T vs at T+delta
  approximated by commit file sets for co-change questions).

Reproduce:
  python scripts/validation_v2_e3c_manifest.py \
    --repo click=/path/click --index click=/path/click/index.scip ... \
    --scip-pb2-dir ~/scip_pb2 \
    --out docs/validation/v2/e3c_task_manifest.json
The manifest freezes the reduced protocol: 1 model (deepseek flash),
arms native/colmena-minimal/colmena, 2 reps for K1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import benchmark_e2e as bench  # noqa: E402
import validation_v2_e1 as e1  # noqa: E402
import validation_v2_e3_manifest as e3m  # noqa: E402

SEED = 20261219
BURN_IN = 20


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    )
    return r.stdout if r.returncode == 0 else ""


def _commits(repo: Path) -> list[dict]:
    out = bench._git(repo, "log", "-n6000", "--pretty=format:%H %P")
    cand = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            cand.append((parts[0], parts[1]))
    cand.reverse()
    res = []
    for sha, parent in cand:
        files_out = bench._git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
        files = [
            ln.strip().replace("\\", "/")
            for ln in files_out.splitlines() if ln.strip()
        ]
        if 2 <= len(set(files)) <= 30:
            res.append({"sha": sha, "parent": parent, "files": files})
            if len(res) >= 300:
                break
    return res[BURN_IN:]


def build(repo_name: str, repo: Path, index_path: Path, pb2_dir: str) -> list[dict]:
    rng = random.Random(SEED)
    defs, oracle_edges, _info = e1.load_scip(index_path, pb2_dir)
    import_graph = e3m._load_import_graph(index_path, pb2_dir, defs)
    rev: dict[str, set[str]] = {}
    for a, b in oracle_edges:
        rev.setdefault(b, set()).add(a)
    sha_head = _git(repo, "rev-parse", "HEAD").strip()
    commits = _commits(repo)
    rng.shuffle(commits)

    tasks: list[dict] = []

    # K1: joint test-selection (commit tests + SCIP importers of changed src)
    n = 0
    for c in commits:
        if n >= 4:
            break
        files = sorted(set(c["files"]))
        src_files = [f for f in files if not e3m._is_test_file(f)]
        test_files = [f for f in files if e3m._is_test_file(f)]
        if not src_files or not test_files:
            continue
        gt_tests = set(test_files)
        for doc_file, imported in import_graph.items():
            if e3m._is_test_file(doc_file) and (imported & set(src_files)):
                gt_tests.add(doc_file)
        if not gt_tests:
            continue
        diff = _git(repo, "show", "--format=", "-U2", c["sha"])[:6000]
        tasks.append({
            "id": f"{repo_name}-k1-tests-{n}", "axis": "K1_joint", "category": "test_selection",
            "repo": repo_name, "commit": c["sha"], "pin_sha": sha_head,
            "prompt": (
                "A change was made to this repository:\n"
                f"Changed source files: {json.dumps(src_files)}\n"
                f"Diff (truncated):\n{diff}\n"
                "Which existing test files should be run to regression-test this change? "
                'Answer with ONLY a JSON object: {"test_files": ["path/to/test_file", ...]}'
            ),
            "ground_truth": {"test_files": sorted(gt_tests)},
            "success_rule": "recall >= 0.8 against ground-truth test set",
            "gt_source": "commit test files + SCIP importers of changed sources",
        })
        n += 1

    # K1: joint co-change (PR risk from real commits)
    n = 0
    for c in commits:
        if n >= 4:
            break
        files = sorted(set(c["files"]))
        if len(files) < 4:
            continue
        shown = sorted(rng.sample(files, 2))
        rest = sorted(set(files) - set(shown))
        tasks.append({
            "id": f"{repo_name}-k1-risk-{n}", "axis": "K1_joint", "category": "pr_risk",
            "repo": repo_name, "commit": c["sha"], "pin_sha": sha_head,
            "prompt": (
                "A pull request changes these files so far:\n"
                f"{json.dumps(shown)}\n"
                "Which other files are most likely to also change in this PR "
                "(co-change / coupled files)? "
                'Answer with ONLY a JSON object: {"files": ["path/to/file", ...]}'
            ),
            "ground_truth": {"files": rest, "shown": shown},
            "success_rule": "file-level F1 >= 0.5 on remaining files",
            "gt_source": "actual commit file set",
        })
        n += 1

    # K2: freshness drills (deterministic edits applied by the harness)
    funcs = [d for _s, d in defs.items() if d.get("kind") in ("method", "term") and d["names"]]
    rng.shuffle(funcs)
    for i, d in enumerate(funcs[:3]):
        leaf = d["names"][-1]
        src_file = d["file"].replace("\\", "/")
        files2 = {defs[s]["file"].replace("\\", "/") for s in rev.get(_sym_for(defs, d), ())}
        tasks.append({
            "id": f"{repo_name}-k2-fresh-{i}", "axis": "K2_freshness", "category": "freshness",
            "repo": repo_name, "pin_sha": sha_head,
            "prompt": (
                f"The function `{leaf}` lives in `{src_file}`. A new file was just added "
                "that calls it. Which files call it now? "
                'Answer with ONLY a JSON object: {"files": ["path/to/file", ...]}'
            ),
            "ground_truth": {"files": sorted(files2), "stale_file": "freshness_probe_new.py"},
            "success_rule": "must flag stale index or include the new caller after reindex cue",
            "gt_source": "harness-applied edit + SCIP callers at T0",
            "drill": {"edit": "add_caller", "symbol": leaf, "source_file": src_file},
        })

    # K3: dynamics pairs (same joint question, two snapshots via commits)
    base = [c for c in commits if len(set(c["files"])) >= 4][:2]
    for i, c in enumerate(base):
        files = sorted(set(c["files"]))
        shown = sorted(rng.sample(files, 2))
        rest = sorted(set(files) - set(shown))
        tasks.append({
            "id": f"{repo_name}-k3-dyn-{i}", "axis": "K3_dynamics", "category": "pr_risk",
            "repo": repo_name, "commit": c["sha"], "pin_sha": sha_head,
            "prompt": (
                "At the current commit, a pull request changes these files so far:\n"
                f"{json.dumps(shown)}\n"
                "Which other files are most likely to also change in this PR "
                "(co-change / coupled files)? "
                'Answer with ONLY a JSON object: {"files": ["path/to/file", ...]}'
            ),
            "ground_truth": {"files": rest, "shown": shown},
            "success_rule": "file-level F1 >= 0.5 on remaining files",
            "gt_source": "actual commit file set at pinned commit",
            "drill": {"kind": "dynamics_pair", "delta_commits": 50},
        })
    return tasks


def _sym_for(defs: dict, d: dict) -> str:
    for s, info in defs.items():
        if info is d:
            return s
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", action="append", required=True)
    ap.add_argument("--index", action="append", required=True)
    ap.add_argument("--scip-pb2-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    tasks: list[dict] = []
    for repo_spec, index_spec in zip(args.repo, args.index, strict=True):
        name, path = repo_spec.split("=", 1)
        _n, ipath = index_spec.split("=", 1)
        tasks.extend(build(name, Path(path), Path(ipath), args.scip_pb2_dir))
    counts: dict[str, int] = {}
    for t in tasks:
        counts[t["axis"]] = counts.get(t["axis"], 0) + 1
    manifest = {
        "experiment": "E3c",
        "seed": SEED,
        "model_protocol": {
            "provider": "OpenCode Go via bundled opencode CLI (run --format json)",
            "model": "opencode-go/deepseek-v4.1-flash",
            "repetitions_K1": 2,
            "repetitions_K2_K3": 1,
            "arms": ["native", "colmena-minimal", "colmena"],
            "primary_metrics": ["K1 joint success", "K2 stale detection / safe degradation", "K3 tracking accuracy"],
            "secondary_descriptors": ["tokens", "turns", "wall-time"],
            "probe_note": "DeepSeek verified live 2026-12-19: trivial 2.3s, tool task 7.4s, cost reported 0.",
        },
        "counts": counts,
        "tasks": tasks,
    }
    text = json.dumps(manifest, indent=2, sort_keys=True)
    manifest["manifest_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    print("counts:", counts, "total:", len(tasks))
    print("manifest_sha256:", manifest["manifest_sha256"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
