"""Graph-backed architectural & coverage diagnostics (blindspots, dead code, hidden coupling)."""
from __future__ import annotations

from collections import Counter

from infra.code_intel.ontology_builder import OntologyGraph
from infra.code_intel.test_selector import _is_test_file


_NON_PRODUCTION_SEGMENTS = frozenset({
    "docs", "docs_src", "examples", "example", "bench", "benchmarks", "testdata",
    "scripts", "archive",
})


def _is_non_production_path(path: str) -> bool:
    """Exclude documentation, examples and benchmark trees from production audits."""
    parts = path.replace("\\", "/").lower().split("/")
    return any(part in _NON_PRODUCTION_SEGMENTS for part in parts[:-1])


def _file_importer_counts(graph: OntologyGraph) -> tuple[list[str], Counter[str], set[tuple[str, str]]]:
    """Return (non_test_files, importer_counts, undirected_ast_file_pairs)."""
    id_to_file: dict[str, str] = {}
    non_test_files: list[str] = []
    for nid, node in graph.nodes.items():
        if node.get("type") == "file":
            fname = str(node.get("name", "")).replace("\\", "/")
            if fname:
                id_to_file[nid] = fname
                if not _is_test_file(fname) and not _is_non_production_path(fname):
                    non_test_files.append(fname)
        else:
            f = str(node.get("file", "")).replace("\\", "/")
            if f:
                id_to_file[nid] = f

    importers: Counter[str] = Counter()
    ast_pairs: set[tuple[str, str]] = set()
    for edge in graph.edges:
        if edge.get("type") in ("imports_file", "calls"):
            src = id_to_file.get(edge.get("from", ""))
            dst = id_to_file.get(edge.get("to", ""))
            if src and dst and src != dst:
                if edge.get("type") == "imports_file" and not _is_test_file(src):
                    importers[dst] += 1
                a, b = (src, dst) if src < dst else (dst, src)
                ast_pairs.add((a, b))

    return sorted(set(non_test_files)), importers, ast_pairs


def find_coverage_blindspots(
    graph: OntologyGraph,
    observed_coverage: dict[str, list[str]] | None = None,
    file_churn: dict[str, int] | None = None,
    min_importers: int = 2,
    min_churn: int = 2,
) -> dict:
    """Cross AST fan-in + git churn + observed test coverage to find blindspots and dead-code candidates."""
    non_test_files, importers, _ = _file_importer_counts(graph)
    obs = {k.replace("\\", "/"): v for k, v in (observed_coverage or {}).items()}
    churn = {k.replace("\\", "/"): v for k, v in (file_churn or {}).items()}

    blindspots: list[dict] = []
    dead_candidates: list[dict] = []

    for f in non_test_files:
        imp_cnt = importers.get(f, 0)
        ch_cnt = churn.get(f, 0)
        tests = obs.get(f, [])
        if not tests and (imp_cnt >= min_importers or ch_cnt >= min_churn):
            blindspots.append(
                {
                    "file": f,
                    "importers": imp_cnt,
                    "churn": ch_cnt,
                    "risk_score": imp_cnt * 2 + ch_cnt,
                }
            )
        elif not tests and imp_cnt == 0 and ch_cnt == 0 and not f.endswith("__init__.py"):
            dead_candidates.append({"file": f, "importers": 0, "churn": 0})

    blindspots.sort(key=lambda x: (-x["risk_score"], x["file"]))
    dead_candidates.sort(key=lambda x: x["file"])
    return {
        "total_source_files": len(non_test_files),
        "blindspot_count": len(blindspots),
        "blindspots": blindspots,
        "dead_code_count": len(dead_candidates),
        "dead_code_candidates": dead_candidates,
    }


def find_hidden_coupling(
    graph: OntologyGraph,
    cochange_matrix: dict[str, dict[str, dict]],
    min_count: int = 2,
    min_weight: float = 0.25,
) -> dict:
    """Detect file pairs with strong git co-change but zero AST edges (implicit coupling)."""
    _, _, ast_pairs = _file_importer_counts(graph)
    seen: set[tuple[str, str]] = set()
    hidden: list[dict] = []

    for fa, nbrs in cochange_matrix.items():
        na = fa.replace("\\", "/")
        if _is_test_file(na) or _is_non_production_path(na):
            continue
        for fb, meta in nbrs.items():
            nb = fb.replace("\\", "/")
            if _is_test_file(nb) or _is_non_production_path(nb) or na == nb:
                continue
            pair = (na, nb) if na < nb else (nb, na)
            if pair in seen or pair in ast_pairs:
                continue
            cnt = int(meta.get("count", 0))
            weight = float(meta.get("weight", 0.0))
            if cnt >= min_count and weight >= min_weight:
                seen.add(pair)
                hidden.append(
                    {
                        "file_a": pair[0],
                        "file_b": pair[1],
                        "cochange_count": cnt,
                        "max_weight": round(weight, 4),
                    }
                )

    hidden.sort(key=lambda x: (-x["max_weight"], -x["cochange_count"], x["file_a"], x["file_b"]))
    return {"hidden_coupling_count": len(hidden), "hidden_couplings": hidden}


_ENTRY_DECORATOR_TOKENS = (
    "route", "get", "post", "put", "patch", "delete", "task", "fixture", "command",
    "listener", "handler", "endpoint", "on_event", "app.", "click", "celery",
    "group", "middleware", "websocket", "validator", "property",
)


def _symbol_has_coverage(
    file_name: str,
    line_start: int,
    line_end: int,
    observed_coverage: dict[str, list[str]] | None,
    line_coverage: dict[str, dict[int, list[str]]] | None,
) -> bool:
    if line_coverage and file_name in line_coverage:
        lines = line_coverage[file_name]
        if line_start > 0 and line_end >= line_start:
            return any(line_start <= int(line) <= line_end for line in lines)
    if observed_coverage is not None:
        return bool(observed_coverage.get(file_name))
    return False


def find_dead_symbols(
    graph: OntologyGraph,
    observed_coverage: dict[str, list[str]] | None = None,
    line_coverage: dict[str, dict[int, list[str]]] | None = None,
    file_churn: dict[str, int] | None = None,
    max_symbols: int = 100,
) -> dict:
    """Find likely dead functions: zero callers, no coverage, and no recent file churn."""
    observed = (
        {k.replace("\\", "/"): v for k, v in observed_coverage.items()}
        if observed_coverage is not None
        else None
    )
    line_cov = (
        {k.replace("\\", "/"): v for k, v in line_coverage.items()}
        if line_coverage is not None
        else None
    )
    churn = (
        {k.replace("\\", "/"): v for k, v in file_churn.items()}
        if file_churn is not None
        else None
    )
    coverage_known = observed is not None or line_cov is not None
    churn_known = churn is not None
    called_ids = {
        edge.get("to") for edge in graph.edges
        if edge.get("type") == "calls" and edge.get("to")
    }
    for node in graph.nodes.values():
        if node.get("type") == "file":
            called_ids.update(str(tid) for tid in node.get("referenced_ids", []))
    called_names = {
        str(graph.nodes.get(target_id, {}).get("name", ""))
        for target_id in called_ids
    }

    candidates: list[dict] = []
    for nid, node in graph.nodes.items():
        if node.get("type") != "function":
            continue
        file_name = str(node.get("file", "")).replace("\\", "/")
        name = str(node.get("name", ""))
        if (
            not file_name
            or _is_test_file(file_name)
            or _is_non_production_path(file_name)
            or not name
        ):
            continue
        if name in {"main", "init"} or (name.startswith("__") and name.endswith("__")):
            continue
        if node.get("exported"):
            continue
        qualname = str(node.get("qualname") or name)
        decorators = node.get("decorators") or []
        if any(
            any(token in str(decorator).lower() for token in _ENTRY_DECORATOR_TOKENS)
            for decorator in decorators
        ):
            continue
        if nid in called_ids:
            continue
        # Overrides/interface dispatch can resolve a same-named call to another
        # method; avoid reporting methods as dead when the name is called safely.
        if "." in qualname and name in called_names:
            continue
        line_start = int(node.get("line_start", 0) or 0)
        line_end = int(node.get("line_end", line_start) or line_start)
        if _symbol_has_coverage(file_name, line_start, line_end, observed, line_cov):
            continue
        if churn is not None and churn.get(file_name, 0) > 0:
            continue
        if coverage_known and churn_known:
            confidence = "medium" if "." in qualname else "high"
        else:
            confidence = "low"
        candidates.append({
            "symbol": name,
            "qualname": qualname,
            "file": file_name,
            "line": line_start,
            "module": str(node.get("module", "")),
            "callers": 0,
            "covered": False,
            "coverage_known": coverage_known,
            "recent_churn": churn.get(file_name, 0) if churn is not None else None,
            "confidence": confidence,
        })

    rank = {"high": 0, "medium": 1, "low": 2}
    candidates.sort(
        key=lambda item: (
            rank.get(item["confidence"], 9),
            item["file"],
            item["line"],
            item["qualname"],
        )
    )
    return {
        "dead_symbol_count": len(candidates),
        "dead_code_symbols": candidates[: max(0, max_symbols)],
        "dead_symbols_truncated": len(candidates) > max_symbols,
        "coverage_known": coverage_known,
        "churn_known": churn_known,
    }


def run_architecture_audit(
    graph: OntologyGraph,
    cochange_matrix: dict[str, dict[str, dict]] | None = None,
    observed_coverage: dict[str, list[str]] | None = None,
    line_coverage: dict[str, dict[int, list[str]]] | None = None,
    file_churn: dict[str, int] | None = None,
    min_importers: int = 2,
    min_churn: int = 2,
    min_cochange_count: int = 2,
    min_cochange_weight: float = 0.25,
    max_symbols: int = 100,
) -> dict:
    """Run the three architecture-audit diagnostics in one deterministic report."""
    blindspots = find_coverage_blindspots(
        graph,
        observed_coverage=observed_coverage,
        file_churn=file_churn,
        min_importers=min_importers,
        min_churn=min_churn,
    )
    hidden = find_hidden_coupling(
        graph,
        cochange_matrix or {},
        min_count=min_cochange_count,
        min_weight=min_cochange_weight,
    )
    dead = find_dead_symbols(
        graph,
        observed_coverage=observed_coverage,
        line_coverage=line_coverage,
        file_churn=file_churn,
        max_symbols=max_symbols,
    )
    return {
        "summary": {
            "total_source_files": blindspots["total_source_files"],
            "blindspot_count": blindspots["blindspot_count"],
            "hidden_coupling_count": hidden["hidden_coupling_count"],
            "dead_file_count": blindspots["dead_code_count"],
            "dead_symbol_count": dead["dead_symbol_count"],
            "coverage_known": dead["coverage_known"],
            "churn_known": dead["churn_known"],
        },
        "blindspots": blindspots["blindspots"],
        "hidden_couplings": hidden["hidden_couplings"],
        "dead_code_files": blindspots["dead_code_candidates"],
        "dead_code_symbols": dead["dead_code_symbols"],
        "dead_symbols_truncated": dead["dead_symbols_truncated"],
    }
