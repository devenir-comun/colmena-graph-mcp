"""CI import smoke check — every MVP module must import cleanly.

Run locally exactly like CI does:  python scripts/ci_import_check.py
"""

from __future__ import annotations

import sys

sys.path.insert(0, ".")

MODULES = [
    "core.graph_invariants",
    "core.structural_invariants",
    "core.cypher_guard",
    "app.mcp_runtime",
    "app.mcp_server",
    "app.mcp_server_full",
    "infra.code_intel",
    "infra.code_intel.ast_parser",
    "infra.code_intel.claim_verifier",
    "infra.code_intel.cochange",
    "infra.code_intel.context_packer",
    "infra.code_intel.response_budget",
    "infra.code_intel.route_tracer",
    "infra.code_intel.semantic_search",
    "infra.code_intel.snapshot",
    "infra.code_intel.graph_diagnostics",
    "infra.code_intel.impact_analyzer",
    "infra.code_intel.incremental_indexer",
    "infra.code_intel.ontology_builder",
    "infra.code_intel.pr_risk",
    "infra.code_intel.test_selector",
    "infra.engineering.test_runner",
    "infra.engineering.coverage_analyzer",
    "infra.ladybug",
    "infra.ladybug.blue_green",
    "infra.ladybug.schema_ddl",
    "scripts.colmena_cli",
    "scripts.initialize_and_index",
    "scripts.refresh_code_graph",
    "scripts.generate_coverage_contexts",
    "scripts.check_circular",
    "scripts.post_commit_reindex",
    "scripts.benchmark_support",
    "scripts.benchmark_e2e",
    "scripts.benchmark_gitnexus",
    "scripts.benchmark_repomap",
    "scripts.benchmark_testmon",
    "scripts.benchmark_mcp_tools_tokens",
    "scripts.benchmark_code_graph_mcp",
    "scripts.benchmark_serena",
    "scripts.benchmark_llm_e2e",
    "scripts.install_smoke",
]


def main() -> int:
    errors: list[str] = []
    for m in MODULES:
        try:
            __import__(m)
            print(f"  OK: {m}")
        except Exception as e:  # noqa: BLE001
            print(f"  FAIL: {m} -> {str(e)[:100]}")
            errors.append(m)
    if errors:
        print(f"{len(errors)} imports failed")
        return 1
    print("All imports OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
