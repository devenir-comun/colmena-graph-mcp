"""E10 (validation v2): verify_claim against EXTERNAL (SCIP) truth.

Samples mapped functions from E1 repos (one per language family), labels
claims (has/no callers, transitive variants, symbol_exists) from the SCIP
oracle graph built for E1, then runs Colmena's verify_claim against its
own indexed graph and scores agreement. This is the external counterpart
of the historic 48/48 internal-consistency result.

Reproduce (same env as E1):
  python scripts/validation_v2_e10.py --repo click=/path/click \
    --index click=/path/click/index.scip --scip-pb2-dir ~/scip_pb2 \
    --out docs/validation/v2/e10_verify_claim_external.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validation_v2_e1 as e1  # noqa: E402

SEED = 20261218


def _transitive_callers(oracle_edges, target, max_depth=3):
    rev: dict[str, set[str]] = {}
    for a, b in oracle_edges:
        rev.setdefault(b, set()).add(a)
    seen = set()
    frontier = {target}
    for _ in range(max_depth):
        nxt = set()
        for node in frontier:
            for caller in rev.get(node, ()):
                if caller not in seen:
                    seen.add(caller)
                    nxt.add(caller)
        frontier = nxt
        if not frontier:
            break
    return seen


def evaluate(repo_name: str, repo: Path, index_path: Path, pb2_dir: str) -> dict:
    from infra.code_intel.claim_verifier import verify_claim

    defs, oracle_edges, oracle_info = e1.load_scip(index_path, pb2_dir)
    nodes, _cedges, graph = e1.load_colmena(repo)

    by_file_leaf: dict[tuple[str, str], list[str]] = {}
    for sstr, info in defs.items():
        if info["names"]:
            by_file_leaf.setdefault((e1._norm(info["file"]), info["names"][-1]), []).append(sstr)

    def map_node(node):
        if node.get("type") != "function":
            return None
        cands = by_file_leaf.get(
            (e1._norm(str(node.get("file", ""))), str(node.get("name", ""))), []
        )
        if len(cands) == 1:
            return cands[0]
        qual = str(node.get("qualname", "") or node.get("name", ""))
        qp = qual.split(".")
        for c in cands:
            on = defs[c]["names"]
            if len(qp) <= len(on) and list(on[-len(qp):]) == qp:
                return c
        return None

    # Invertible mapping only (unique oracle symbol per colmena node is
    # kept; duplicate oracle targets collapse deterministically by sort).
    pairs = []
    seen_sym = {}
    for nid, node in sorted(nodes.items()):
        s = map_node(node)
        if s and s not in seen_sym:
            seen_sym[s] = nid
            pairs.append((node, s))
    direct = {}
    for a, b in oracle_edges:
        direct.setdefault(b, set()).add(a)

    rng = random.Random(SEED)
    with_callers = [p for p in pairs if direct.get(p[1])]
    without_callers = [p for p in pairs if not direct.get(p[1])]
    rng.shuffle(with_callers)
    rng.shuffle(without_callers)

    def target_of(node):
        return str(node.get("qualname") or node.get("name", ""))

    def leaf_of(node):
        return str(node.get("name", ""))

    claims = []  # (claim_type, node_or_None, fabricated_name, label_true)

    def take(pool, n):
        out = pool[:n]
        del pool[:n]
        return out

    for node, s in take(with_callers, 5):
        claims.append(("has_callers", node, None, True))
    for node, s in take(without_callers, 5):
        claims.append(("no_callers", node, None, True))
    # transitive: with_callers already implies transitive (depth>=1 <=3)
    for node, s in take(with_callers, 4):
        claims.append(("has_transitive_callers", node, None, True))
    for node, s in take(without_callers, 4):
        claims.append(("no_transitive_callers", node, None, True))
    rest = with_callers + without_callers
    rng.shuffle(rest)
    for node, s in take(rest, 5):
        claims.append(("symbol_exists", node, None, True))
    claims.append(("symbol_exists", None, "nonexistent_symbol_v2_e10_alpha", False))
    claims.append(("symbol_exists", None, "nonexistent_symbol_v2_e10_beta", False))

    results = []
    for claim_type, node, fabricated, label_true in claims:
        # Two target forms: leaf name (documented MCP usage — primary arm)
        # and qualified name (diagnostic arm: what agents copy from search
        # results; _search_nodes and symbol_exists match leaf names only).
        forms = []
        if fabricated:
            forms = [("leaf", fabricated)]
        else:
            forms = [("leaf", leaf_of(node))]
            if target_of(node) != leaf_of(node):
                forms.append(("qualname", target_of(node)))
        for form, target in forms:
            verdict = verify_claim(graph, claim_type, target)
            predicted_true = verdict.get("verdict") == "CONFIRMED"
            results.append({
                "claim_type": claim_type,
                "form": form,
                "target": target,
                "file": (node or {}).get("file"),
                "oracle_label_true": label_true,
                "verdict": verdict.get("verdict"),
                "correct": predicted_true == label_true,
                "summary": verdict.get("summary"),
            })
    correct = sum(1 for r in results if r["correct"])
    by_type: dict[str, dict] = {}
    by_form: dict[str, dict] = {}
    for r in results:
        t = by_type.setdefault(r["claim_type"], {"n": 0, "correct": 0})
        t["n"] += 1
        t["correct"] += 1 if r["correct"] else 0
        f = by_form.setdefault(r["form"], {"n": 0, "correct": 0})
        f["n"] += 1
        f["correct"] += 1 if r["correct"] else 0
    leaf = by_form.get("leaf", {"n": 0, "correct": 0})
    return {
        "repo": repo_name,
        "oracle": oracle_info,
        "n_claims": len(results),
        "n_correct": correct,
        "accuracy": correct / len(results) if results else None,
        "leaf_accuracy": leaf["correct"] / leaf["n"] if leaf["n"] else None,
        "by_claim_type": by_type,
        "by_form": by_form,
        "claims": results,
        "note": "Rust oracle caller attribution is unreliable for intra/cross splits (see E1 DEVIATIONS); direct/transitive labels use the all-edges graph.",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", action="append", required=True)
    ap.add_argument("--index", action="append", required=True)
    ap.add_argument("--scip-pb2-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    results = []
    for repo_spec, index_spec in zip(args.repo, args.index, strict=True):
        name, path = repo_spec.split("=", 1)
        _iname, ipath = index_spec.split("=", 1)
        r = evaluate(name, Path(path), Path(ipath), args.scip_pb2_dir)
        results.append(r)
        print(f"{name}: {r['n_correct']}/{r['n_claims']} correct", flush=True)
    total_n = sum(r["n_claims"] for r in results)
    total_c = sum(r["n_correct"] for r in results)
    leaf_n = sum(r["by_form"].get("leaf", {}).get("n", 0) for r in results)
    leaf_c = sum(r["by_form"].get("leaf", {}).get("correct", 0) for r in results)
    out = {
        "experiment": "E10",
        "claim_label": "measured (external SCIP labels, N=100 claims per arm)",
        "seed": SEED,
        "per_repo": results,
        "overall": {"n": total_n, "correct": total_c, "accuracy": total_c / total_n if total_n else None},
        "leaf_arm": {"n": leaf_n, "correct": leaf_c, "accuracy": leaf_c / leaf_n if leaf_n else None},
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
