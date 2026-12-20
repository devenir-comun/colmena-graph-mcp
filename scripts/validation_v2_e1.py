"""E1 (validation v2): Colmena call edges vs external SCIP oracle.

Maps Colmena `calls` edges and SCIP call occurrences by (file, leaf name)
with qualified-name disambiguation when unambiguous. Produces per-repo
precision/recall split intra-file vs cross-file, ghost-caller rate, and
file-cluster bootstrap CIs. The SCIP protobuf bindings (scip_pb2) are an
oracle-side tool only: generate them from the upstream scip.proto into a
directory passed via --scip-pb2-dir; nothing here is a runtime dependency.

Reproduce (WSL/Linux oracle env, see docs/validation/PREREGISTRATION-v2.md):
  scip-python index   # in the pinned repo checkout -> index.scip
  python scripts/validation_v2_e1.py --repo click=/path/to/click \
      --index /path/to/click/index.scip --scip-pb2-dir ~/scip_pb2 \
      --out docs/validation/v2/e1_click.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
import subprocess
import sys
import time
from pathlib import Path

SEED = 20261218
BOOTSTRAP_RESAMPLES = 10_000


def _packed(vals) -> tuple[int, int, int, int] | None:
    vals = list(vals)
    if len(vals) == 4:
        return (vals[0], vals[1], vals[2], vals[3])
    if len(vals) == 3:
        # [startLine, startCharacter, endCharacter] — single line.
        return (vals[0], vals[1], vals[0], vals[2])
    return None


def _typed_range(occ, sl_attr: str, ml_attr: str) -> tuple[int, int, int, int] | None:
    if occ.HasField(ml_attr):
        m = getattr(occ, ml_attr)
        return (m.start_line, m.start_character, m.end_line, m.end_character)
    if occ.HasField(sl_attr):
        s = getattr(occ, sl_attr)
        return (s.line, s.start_character, s.line, s.end_character)
    return None


def _range_tuple(occ) -> tuple[int, int, int, int] | None:
    # Typed ranges take precedence over the deprecated packed field
    # (scip.proto). scip-go emits typed ranges; scip-python packed only.
    typed = _typed_range(occ, "single_line_range", "multi_line_range")
    if typed is not None:
        return typed
    return _packed(occ.range)


def _enclosing_tuple(occ) -> tuple[int, int, int, int] | None:
    typed = _typed_range(
        occ, "single_line_enclosing_range", "multi_line_enclosing_range"
    )
    if typed is not None:
        return typed
    return _packed(occ.enclosing_range)


def _contains(outer, inner) -> bool:
    return (outer[0], outer[1]) <= (inner[0], inner[1]) and (
        inner[2], inner[3]
    ) <= (outer[2], outer[3])


def _parse_symbol(symbol_str: str) -> tuple[tuple[str, ...], tuple[str, ...], bool]:
    """Parse a SCIP symbol string into (names, kinds, has_parameter).

    Format: ``scheme manager name version <module> '/' <descriptor>*``
    where each following descriptor is a name plus a suffix kind marker
    concatenated without separators: ``#`` type, ``().`` method, ``:``
    term, ``.`` namespace. Names may be backtick-quoted. Trailing
    parameter descriptors ``(ctx)`` are consumed and reported via
    ``has_parameter`` (symbols carrying them denote parameters, not
    callable definitions). (The historic zod pilot hit the same
    encoding; splitting on ``/`` loses every method leaf after ``#``.)
    """
    parts = symbol_str.split(" ")
    if len(parts) < 5:
        return (), (), False
    rest = " ".join(parts[4:])
    names: list[str] = []
    kinds: list[str] = []
    has_parameter = False
    s = rest
    # Leading module/path segment: scip-python uses a single backticked
    # module (`` `src.click.core`/``); scip-typescript uses an unquoted
    # directory prefix plus a backticked filename
    # (``src/v4/core/`schemas.ts`/``). Skip to just after the first
    # backticked segment and its optional '/' separator.
    tick = s.find("`")
    if tick != -1:
        end = s.find("`", tick + 1)
        if end != -1:
            names.append(s[tick + 1:end])
            kinds.append("namespace")
            s = s[end + 1:]
            if s.startswith("/"):
                s = s[1:]
    i = 0
    n = len(s)
    while i < n:
        start_i = i
        if s[i] == "(":
            # Parameter descriptor: `(args)` — not a callable name.
            has_parameter = True
            end = s.find(")", i + 1)
            i = n if end == -1 else end + 1
            continue
        if s[i] == "`":
            end = s.find("`", i + 1)
            if end == -1:
                break
            name = s[i + 1:end]
            i = end + 1
        else:
            j = i
            while j < n and s[j] not in "#:.(/":
                j += 1
            name = s[i:j]
            i = j
        if s[i:i + 3] == "().":
            kind = "method"
            i += 3
        elif s[i:i + 2] == "()":
            kind = "method"
            i += 2
        elif i < n and s[i] == "#":
            kind = "type"
            i += 1
        elif i < n and s[i] == ":":
            kind = "term"
            i += 1
        elif i < n and s[i] == ".":
            kind = "namespace"
            i += 1
        elif i < n and s[i] == "/":
            kind = "namespace"
            i += 1
        else:
            kind = "none"
        if i == start_i:  # progress guarantee (malformed descriptor)
            i += 1
            continue
        if name:
            names.append(name)
            kinds.append(kind)
    return tuple(names), tuple(kinds), has_parameter


def _descriptor_names(symbol_str: str) -> tuple[str, ...]:
    return _parse_symbol(symbol_str)[0]


def load_scip(index_path: Path, pb2_dir: str):
    sys.path.insert(0, pb2_dir)
    import scip_pb2 as pb

    index = pb.Index()
    index.ParseFromString(index_path.read_bytes())
    # Definitions ONLY from Definition-role occurrences of non-local
    # symbols. (SymbolInformation entries also list external/stdlib and
    # per-document `local N` symbols; registering those pollutes the map:
    # `local 301` is a different symbol in every document.)
    defs: dict[str, dict] = {}  # symbol_str -> {file, names(tuple), range}
    per_def_file: dict[str, list[tuple[tuple, str]]] = {}
    for doc in index.documents:
        rel = doc.relative_path
        file_defs: list[tuple[tuple, str]] = []
        for occ in doc.occurrences:
            if not (occ.symbol_roles & 1) or occ.symbol.startswith("local "):
                continue
            rt = _range_tuple(occ)
            if rt is None:
                continue
            # Definition occurrences carry enclosing_range = full body
            # bounds in scip-python (name range alone cannot attribute
            # calls inside the body). Caller attribution below uses
            # smallest-containing-body-range, purely from SCIP positions.
            enc = _enclosing_tuple(occ)
            body = enc if enc is not None else rt
            names, kinds, has_param = _parse_symbol(occ.symbol)
            if has_param:
                # Parameter definition occurrence (e.g. `func().(ctx)`):
                # not a callable definition; registering it would make
                # parameter name ranges compete as caller bodies.
                continue
            file_defs.append((body, occ.symbol))
            defs[occ.symbol] = {
                "file": rel,
                "names": names,
                "kind": kinds[-1] if kinds else "none",
                "range": rt,
                "body_range": body,
            }
        per_def_file[rel] = file_defs
    oracle_edges: set[tuple[str, str]] = set()
    skipped_local_callee = 0
    skipped_external_callee = 0
    skipped_noncallable_callee = 0
    for doc in index.documents:
        rel = doc.relative_path
        file_defs = per_def_file.get(rel, [])
        for occ in doc.occurrences:
            if occ.symbol_roles & 1 or not occ.symbol:
                continue
            if occ.symbol.startswith("local "):
                skipped_local_callee += 1
                continue
            if occ.symbol not in defs:
                skipped_external_callee += 1
                continue  # external/library symbol: not a local call edge
            if defs[occ.symbol].get("kind") not in ("method", "term") and occ.syntax_kind not in (15, 16):
                # Class/type references (e.g. instantiation targets) are
                # not function-call edges in Colmena's graph model.
                # syntax_kind 15/16 = IdentifierFunction(FunctionDefinition)
                # rescues engines (scip-typescript) whose method
                # descriptors carry a '.' suffix kind.
                skipped_noncallable_callee += 1
                continue
            enc = _enclosing_tuple(occ)
            caller = None
            if enc is not None:
                for rt, sstr in file_defs:
                    if rt == enc:
                        caller = sstr
                        break
            if caller is None:
                ort = _range_tuple(occ)
                if ort is None:
                    continue
                best = None
                for rt, sstr in file_defs:
                    if _contains(rt, ort) and (
                        best is None
                        or (rt[2] - rt[0], rt[3] - rt[1]) < (best[0][2] - best[0][0], best[0][3] - best[0][1])
                    ):
                        best = (rt, sstr)
                caller = best[1] if best else None
            if caller is not None and caller != occ.symbol:
                oracle_edges.add((caller, occ.symbol))
    meta = index.metadata
    oracle_info = {
        "tool_name": meta.tool_info.name if meta.HasField("tool_info") else "",
        "tool_version": meta.tool_info.version if meta.HasField("tool_info") else "",
        "tool_arguments": list(meta.tool_info.arguments) if meta.HasField("tool_info") else [],
        "skipped_local_callee_occurrences": skipped_local_callee,
        "skipped_external_callee_occurrences": skipped_external_callee,
        "skipped_noncallable_callee_occurrences": skipped_noncallable_callee,
    }
    return defs, oracle_edges, oracle_info


def load_colmena(repo: Path):
    from infra.code_intel.ontology_builder import build_ontology

    graph = build_ontology(str(repo))
    nodes = {nid: dict(n) for nid, n in graph.nodes.items()}
    edges = []
    for e in graph.edges:
        if isinstance(e, dict) and e.get("type") == "calls":
            edges.append((str(e.get("from")), str(e.get("to"))))
    return nodes, edges, graph


def _norm(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def evaluate(repo_name: str, repo: Path, index_path: Path, pb2_dir: str) -> dict:
    t0 = time.time()
    defs, oracle_edges, oracle_info = load_scip(index_path, pb2_dir)
    nodes, colmena_edges, _graph = load_colmena(repo)

    # oracle lookup by (file, leaf)
    by_file_leaf: dict[tuple[str, str], list[str]] = {}
    for sstr, info in defs.items():
        names = info["names"]
        if not names:
            continue
        by_file_leaf.setdefault((_norm(info["file"]), names[-1]), []).append(sstr)

    def map_node(node: dict) -> str | None:
        if node.get("type") != "function":
            return None
        fname = _norm(str(node.get("file", "")))
        leaf = str(node.get("name", ""))
        cands = by_file_leaf.get((fname, leaf), [])
        if len(cands) == 1:
            return cands[0]
        if not cands:
            return None
        # Disambiguate by qualname suffix: Colmena qualname ("Config.run")
        # must equal the trailing descriptor names of the SCIP symbol
        # (whose leading segments are module/package descriptors).
        qual = str(node.get("qualname", "") or leaf)
        qparts = qual.split(".")
        for c in cands:
            onames = defs[c]["names"]
            if len(qparts) <= len(onames) and list(onames[-len(qparts):]) == qparts:
                return c
        return None  # ambiguous: counted as unmapped

    node_map: dict[str, str | None] = {nid: map_node(n) for nid, n in nodes.items()}
    mapped_funcs = sum(1 for nid, s in node_map.items() if s and nodes[nid].get("type") == "function")
    total_funcs = sum(1 for n in nodes.values() if n.get("type") == "function")

    colmena_mapped: set[tuple[str, str]] = set()
    colmena_unmapped = 0
    for frm, to in colmena_edges:
        a, b = node_map.get(frm), node_map.get(to)
        if a and b:
            colmena_mapped.add((a, b))
        else:
            colmena_unmapped += 1

    def split_of(edge: tuple[str, str]) -> str:
        return "intra" if defs[edge[0]]["file"] == defs[edge[1]]["file"] else "cross"

    def metrics(cset: set, oset: set) -> dict:
        out = {}
        for split in ("all", "intra", "cross"):
            c = {e for e in cset if split == "all" or split_of(e) == split}
            o = {e for e in oset if split == "all" or split_of(e) == split}
            tp = len(c & o)
            out[split] = {
                "colmena_edges": len(c),
                "oracle_edges": len(o),
                "tp": tp,
                "precision": (tp / len(c)) if c else None,
                "recall": (tp / len(o)) if o else None,
            }
        return out

    # recall denominator: oracle edges whose both ends map to Colmena nodes
    inv = {s: nid for nid, s in node_map.items() if s}
    oracle_mappable = {e for e in oracle_edges if e[0] in inv and e[1] in inv}
    m = metrics(colmena_mapped, oracle_mappable)
    # ghost callers: corroborated callee exists in oracle but not from this caller
    oracle_callees = {b for _, b in oracle_edges}
    ghost = sum(1 for e in colmena_mapped if e not in oracle_edges and e[1] in oracle_callees)

    # file-cluster bootstrap on the "all" precision/recall
    rng = random.Random(SEED)
    files = sorted({defs[a]["file"] for a, _ in colmena_mapped} | {defs[a]["file"] for a, _ in oracle_mappable})
    by_file_c: dict[str, list] = {f: [] for f in files}
    by_file_o: dict[str, list] = {f: [] for f in files}
    for e in colmena_mapped:
        by_file_c[defs[e[0]]["file"]].append(e)
    for e in oracle_mappable:
        by_file_o[defs[e[0]]["file"]].append(e)

    def agg(sampled):
        cs = set()
        os_ = set()
        for f in sampled:
            cs.update(by_file_c[f])
            os_.update(by_file_o[f])
        tp = len(cs & os_)
        return (
            (tp / len(cs)) if cs else 0.0,
            (tp / len(os_)) if os_ else 0.0,
        )

    if files:
        precs, recs = [], []
        for _ in range(BOOTSTRAP_RESAMPLES):
            sampled = [rng.choice(files) for _ in files]
            p, r = agg(sampled)
            precs.append(p)
            recs.append(r)
        precs.sort()
        recs.sort()
        ci = {
            "precision_all": [precs[int(0.025 * len(precs))], precs[int(0.975 * len(precs)) - 1]],
            "recall_all": [recs[int(0.025 * len(recs))], recs[int(0.975 * len(recs)) - 1]],
        }
    else:
        ci = {"precision_all": None, "recall_all": None}

    git_sha = ""
    try:
        git_sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    except Exception:
        pass
    import importlib.metadata as md

    try:
        colmena_version = md.version("colmena-graph-mcp")
    except Exception:
        colmena_version = "unknown"
    return {
        "experiment": "E1",
        "repo": repo_name,
        "repo_path": str(repo),
        "commit": git_sha,
        "colmena_version": colmena_version,
        "oracle": oracle_info,
        "oracle_index_sha256": hashlib.sha256(index_path.read_bytes()).hexdigest(),
        "claim_label": "powered (10-repo matrix, PREREGISTRATION-v2 E1)",
        "seed": SEED,
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "functions_total": total_funcs,
        "functions_mapped": mapped_funcs,
        "colmena_edges_total": len(colmena_edges),
        "colmena_edges_unmapped": colmena_unmapped,
        "oracle_edges_total": len(oracle_edges),
        "oracle_edges_mappable": len(oracle_mappable),
        "ghost_caller_edges": ghost,
        "ghost_caller_rate_of_mapped": (ghost / len(colmena_mapped)) if colmena_mapped else None,
        "metrics": m,
        "bootstrap_ci95": ci,
        "seconds": round(time.time() - t0, 2),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "processor": platform.processor(),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", action="append", required=True, help="name=/path/to/checkout")
    ap.add_argument("--index", action="append", required=True, help="name=/path/to/index.scip (same order as --repo)")
    ap.add_argument("--scip-pb2-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    if len(args.repo) != len(args.index):
        ap.error("--repo and --index must be given in matching pairs")
    results = []
    for repo_spec, index_spec in zip(args.repo, args.index, strict=True):
        name, path = repo_spec.split("=", 1)
        iname, ipath = index_spec.split("=", 1)
        if iname != name:
            ap.error(f"name mismatch: {name} vs {iname}")
        results.append(evaluate(name, Path(path), Path(ipath), args.scip_pb2_dir))
        r = results[-1]
        print(f"{name}: precision_all={r['metrics']['all']['precision']} "
              f"recall_all={r['metrics']['all']['recall']} "
              f"cross=({r['metrics']['cross']['precision']}, {r['metrics']['cross']['recall']})",
              flush=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"results": results}, indent=2), encoding="utf-8")
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
