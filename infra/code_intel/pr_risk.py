"""PR Risk Report: consolidates hub fan-in, blast radius, required tests, and co-changes."""
from __future__ import annotations

from infra.code_intel.impact_analyzer import analyze_file_impact, rank_file_impact
from infra.code_intel.ontology_builder import OntologyGraph
from infra.code_intel.test_selector import select_tests_for_changes


def _cochange_confidence(weight: float, count: int) -> str:
    if weight >= 0.6 and count >= 2:
        return "high"
    if weight >= 0.35:
        return "medium"
    return "low"


def _risk_level_from_score(score: float) -> str:
    if score >= 0.65:
        return "HIGH"
    if score >= 0.30:
        return "MEDIUM"
    return "LOW"


def build_pr_risk_report(
    graph: OntologyGraph,
    changed_files: list[str],
    cochange_matrix: dict[str, dict[str, dict]] | None = None,
    observed_coverage: dict[str, list[str]] | None = None,
    changed_lines: dict[str, set[int]] | None = None,
    line_coverage: dict[str, dict[int, list[str]]] | None = None,
    top_k: int = 8,
    granularity: str = "hunk",
    observed_coverage_is_fresh: bool = True,
    min_cochange_weight: float = 0.25,
    min_cochange_count: int = 2,
    min_probable_cochange_weight: float = 0.6,
) -> dict:
    """Build an actionable PR risk gate summary for `changed_files`.

    All co-change candidates above the base threshold are exposed as
    `suggested_cochanges`; only strong candidates (`weight >= 0.6`) are promoted
    to `probable_cochanges`. Risk scoring combines static fan-in, diff breadth and
    strong co-change evidence instead of relying on fan-in alone.
    """
    norm_files = [f.replace("\\", "/") for f in changed_files]
    if not norm_files:
        return {
            "changed_files": [],
            "risk_level": "UNKNOWN",
            "risk_score": 0.0,
            "risk_factors": ["no_changed_files"],
            "max_direct_importers": 0,
            "impacted_files": [],
            "probable_cochanges": [],
            "suggested_cochanges": [],
            "required_tests": [],
            "test_reduction_pct": 0.0,
            "pytest_command": "pytest tests/",
        }
    max_direct = 0
    impacted_scores: dict[str, dict] = {}
    cochange_candidates: dict[str, dict] = {}

    for nf in norm_files:
        f_imp = analyze_file_impact(graph, nf, max_depth=1)
        direct_cnt = len(f_imp.get("l1_direct_files", []))
        if direct_cnt > max_direct:
            max_direct = direct_cnt

        for item in rank_file_impact(graph, nf, cochange_matrix=cochange_matrix, top_k=top_k):
            target = item["file"]
            if target in norm_files:
                continue
            prev = impacted_scores.get(target)
            if not prev or item["score"] > prev["score"]:
                impacted_scores[target] = item

        if cochange_matrix and nf in cochange_matrix:
            for nbr, meta in cochange_matrix[nf].items():
                if nbr in norm_files:
                    continue
                w = float(meta.get("weight", 0.0))
                cnt = int(meta.get("count", 0))
                if w < min_cochange_weight or cnt < min_cochange_count:
                    continue
                prev_c = cochange_candidates.get(nbr)
                if not prev_c or w > prev_c["weight"] or (
                    w == prev_c["weight"] and cnt > prev_c["count"]
                ):
                    cochange_candidates[nbr] = {
                        "file": nbr,
                        "count": cnt,
                        "weight": round(w, 4),
                        "confidence": _cochange_confidence(w, cnt),
                    }

    risk_factors = [
        f"direct_importers={max_direct}",
        f"changed_files={len(norm_files)}",
    ]
    test_sel = select_tests_for_changes(
        graph,
        norm_files,
        max_depth=2,
        observed_coverage=observed_coverage,
        changed_lines=changed_lines,
        line_coverage=line_coverage,
        granularity=granularity,
        observed_coverage_is_fresh=observed_coverage_is_fresh,
    )

    impacted_list = sorted(impacted_scores.values(), key=lambda x: (-x["score"], x["file"]))[:top_k]
    suggested_list = sorted(
        cochange_candidates.values(), key=lambda x: (-x["weight"], x["file"])
    )[:top_k]
    probable_list = [
        item for item in suggested_list
        if item["weight"] >= min_probable_cochange_weight and item["count"] >= 2
    ]
    if len(norm_files) > 1:
        risk_factors.append("multifile_diff")
    else:
        risk_factors.append("single_file_diff")
    if suggested_list and not probable_list:
        risk_factors.append("cochange_suggestions_only")
    elif len(norm_files) == 1 and probable_list:
        risk_factors.append("single_file_strong_cochange")
    max_cochange_weight = max((item["weight"] for item in probable_list), default=0.0)
    if max_cochange_weight:
        risk_factors.append(f"max_cochange_weight={max_cochange_weight:.2f}")
    if max_direct >= 5:
        risk_factors.append("hub_fan_in_high")
    if max_cochange_weight >= 0.6:
        risk_factors.append("cochange_strong")

    hub_score = min(1.0, max_direct / 5.0)
    breadth_score = min(1.0, max(0, len(norm_files) - 1) / 3.0)
    risk_score = round(0.5 * hub_score + 0.25 * breadth_score + 0.25 * max_cochange_weight, 4)
    risk_level = _risk_level_from_score(risk_score)

    return {
        "changed_files": norm_files,
        "risk_level": risk_level,
        "risk_score": risk_score,
        "risk_factors": risk_factors,
        "max_direct_importers": max_direct,
        "impacted_files": impacted_list,
        "probable_cochanges": probable_list,
        "suggested_cochanges": suggested_list,
        "required_tests": test_sel["selected_tests"],
        "test_reduction_pct": test_sel["reduction_pct"],
        "pytest_command": test_sel["pytest_command"],
    }
