"""E3 task manifest builder (validation v2): deterministic ground truth.

Builds 60 tasks (48 multi-hop + 12 trivial controls) across click, zod,
gin, rich from (a) SCIP oracle graphs (E1 indexes) for blast-radius and
test-selection ground truth, and (b) real git commits for test-selection
and PR-risk/cochange ground truth. Labelling never calls Colmena impact
or ranking functions. Seeded sampling (Random(20261218)) after burn-in.

Output manifest is frozen (sha256 recorded by the E3 harness) BEFORE any
model call. Reproduce (env with scip_pb2 + colmena):
  python scripts/validation_v2_e3_manifest.py --repo click=/path/click \
    --index click=/path/click/index.scip --scip-pb2-dir ~/scip_pb2 \
    --out docs/validation/v2/e3_task_manifest.json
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

SEED = 20261218
BURN_IN = 20


def _is_test_file(rel: str) -> bool:
    low = rel.lower()
    base = low.rsplit("/", 1)[-1]
    return (
        "/tests/" in low or low.startswith("tests/")
        or base.startswith("test_") or base.endswith("_test.go")
        or ".test." in base or base.endswith(".spec.ts") or base.endswith(".spec.js")
        or "/test/" in low
    )


def _load_import_graph(index_path: Path, pb2_dir: str, defs: dict) -> dict[str, set[str]]:
    sys.path.insert(0, pb2_dir)
    import scip_pb2 as pb

    idx = pb.Index()
    idx.ParseFromString(index_path.read_bytes())
    graph: dict[str, set[str]] = {}
    for doc in idx.documents:
        targets = set()
        for occ in doc.occurrences:
            if occ.symbol_roles & 2 and occ.symbol in defs:  # Import role
                targets.add(defs[occ.symbol]["file"].replace("\\", "/"))
        graph[doc.relative_path.replace("\\", "/")] = targets
    return graph


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60,
    )
    return r.stdout if r.returncode == 0 else ""


def build_repo_tasks(name: str, repo: Path, index_path: Path, pb2_dir: str, rng: random.Random) -> list[dict]:
    defs, oracle_edges, _info = e1.load_scip(index_path, pb2_dir)
    import_graph = _load_import_graph(index_path, pb2_dir, defs)
    rev: dict[str, set[str]] = {}
    for a, b in oracle_edges:
        rev.setdefault(b, set()).add(a)

    def caller_files(sym: str, depth: int) -> set[str]:
        seen = set()
        frontier = {sym}
        for _ in range(depth):
            nxt = set()
            for node in frontier:
                for c in rev.get(node, ()):
                    if c not in seen:
                        seen.add(c)
                        nxt.add(c)
            frontier = nxt
        return {defs[s]["file"].replace("\\", "/") for s in seen}

    # --- Category A candidates: symbols with callers in >=2 files (depth<=2)
    cand_a = []
    for sym, d in defs.items():
        if d.get("kind") not in ("method", "term"):
            continue
        files = caller_files(sym, 2)
        if len(files) >= 2:
            cand_a.append((sym, d, files))
    rng.shuffle(cand_a)

    tasks: list[dict] = []
    used_files: set[str] = set()
    for sym, d, files in cand_a:
        if len(tasks) >= 4:
            break
        leaf = d["names"][-1]
        src_file = d["file"].replace("\\", "/")
        tasks.append({
            "id": f"{name}-blast-{len(tasks)}",
            "category": "blast_radius",
            "repo": name,
            "prompt": (
                f"In this repository, the function `{leaf}` is defined in `{src_file}`. "
                "If its behavior changes, which other files are most likely to be affected "
                "(files containing its direct or transitive callers, up to 2 hops)? "
                'Answer with ONLY a JSON object: {"files": ["path/to/file", ...]}'
            ),
            "ground_truth": {"files": sorted(files)},
            "success_rule": "file-level F1 >= 0.5",
            "gt_source": "SCIP oracle caller graph depth<=2 (E1 index)",
        })
        used_files.add(src_file)

    # --- Commits for B/C (own listing: bench._list_commits caps at 12 files,
    # which empties zod whose commits touch many files; per-category filters
    # below are the operative eligibility rule, seeded-shuffled order).
    out = bench._git(repo, "log", "-n6000", "--name-only", "--pretty=format:COMMIT:%H %P")
    eligible: list[dict] = []
    current: dict | None = None
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("COMMIT:"):
            if current:
                eligible.append(current)
            parts = stripped[7:].split()
            current = {
                "sha": parts[0] if parts else "",
                "parent": parts[1] if len(parts) > 1 else "",
                "files": [],
            }
        elif stripped and current is not None:
            from infra.code_intel.ast_parser import is_source_file as _isf

            if _isf(stripped):
                current["files"].append(stripped.replace("\\", "/"))
    if current:
        eligible.append(current)
    eligible = [
        c for c in eligible
        if c["sha"] and c["parent"] and 2 <= len(set(c["files"])) <= 30
    ][BURN_IN:]
    rng.shuffle(eligible)
    sha = _git(repo, "rev-parse", "HEAD").strip()

    def present_files(parent: str) -> set[str]:
        out = _git(repo, "ls-tree", "-r", "--name-only", parent)
        return set(out.splitlines())

    b_done = c_done = 0
    for commit in eligible:
        if b_done >= 4 and c_done >= 4:
            break
        files = sorted(set(commit["files"]))
        src_files = [f for f in files if not _is_test_file(f)]
        test_files = [f for f in files if _is_test_file(f)]
        present = present_files(commit["parent"])
        if b_done < 4 and src_files and test_files:
            gt_tests = set(test_files)
            for doc_file, imported in import_graph.items():
                if _is_test_file(doc_file) and doc_file in present and (imported & set(src_files)):
                    gt_tests.add(doc_file)
            if gt_tests:
                diff = _git(repo, "show", "--format=", "-U2", commit["sha"])[:8000]
                tasks.append({
                    "id": f"{name}-tests-{b_done}",
                    "category": "test_selection",
                    "repo": name,
                    "commit": commit["sha"],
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
                b_done += 1
        if c_done < 4 and len(files) >= 4:
            shown = sorted(rng.sample(files, 2))
            rest = sorted(set(files) - set(shown))
            tasks.append({
                "id": f"{name}-risk-{c_done}",
                "category": "pr_risk",
                "repo": name,
                "commit": commit["sha"],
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
            c_done += 1

    # --- Trivial controls: where is function X defined?
    cand_ctrl = [d for _s, d in defs.items() if d.get("kind") in ("method", "term")]
    rng.shuffle(cand_ctrl)
    ctrl = 0
    for d in cand_ctrl:
        if ctrl >= 3:
            break
        leaf = d["names"][-1]
        expected = d["file"].replace("\\", "/")
        if expected in used_files and ctrl > 0:
            continue
        tasks.append({
            "id": f"{name}-ctrl-{ctrl}",
            "category": "trivial_lookup",
            "repo": name,
            "prompt": (
                f"In which file is the function `{leaf}` defined in this repository? "
                'Answer with ONLY a JSON object: {"file": "path/to/file"}'
            ),
            "ground_truth": {"file": expected},
            "success_rule": "exact path match",
            "gt_source": "SCIP definition occurrence",
        })
        ctrl += 1
    for t in tasks:
        t["pin_sha"] = sha
    return tasks


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", action="append", required=True)
    ap.add_argument("--index", action="append", required=True)
    ap.add_argument("--scip-pb2-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    rng = random.Random(SEED)
    tasks: list[dict] = []
    for repo_spec, index_spec in zip(args.repo, args.index, strict=True):
        name, path = repo_spec.split("=", 1)
        _n, ipath = index_spec.split("=", 1)
        tasks.extend(build_repo_tasks(name, Path(path), Path(ipath), args.scip_pb2_dir, rng))
    counts: dict[str, int] = {}
    for t in tasks:
        counts[t["category"]] = counts.get(t["category"], 0) + 1
    manifest = {
        "experiment": "E3",
        "seed": SEED,
        "model_protocol": {
            "provider": "NVIDIA (OpenAI-compatible chat completions)",
            "endpoint_env": "NVIDIA_CHAT_URL or https://integrate.api.nvidia.com/v1/chat/completions",
            "model": "stepfun-ai/step-5-preview",
            "temperature": 0,
            "repetitions_per_task_arm": 3,
            "max_turns": 12,
            "max_output_tokens_per_call": 2000,
            "arms": ["native", "native+colmena", "native+code-graph"],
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
