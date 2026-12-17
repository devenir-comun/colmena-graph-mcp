"""MCP tool profile tests: curated default toolset vs opt-in --full profile."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_CURATED = {
    "impact_analysis",
    "impact_analysis_batch",
    "pack_context",
    "pr_risk_report",
    "select_tests",
    "explain_symbol",
    "verify_claim",
    "search_code",
    "read_file",
    "get_code_stats",
    "get_system_health",
    "find_coverage_blindspots",
    "find_hidden_coupling",
    "trace_route",
}
EXPECTED_FULL_ONLY = {
    "find_circular_dependencies",
    "query_code_graph",
    "find_hot_functions",
    "find_high_coupling_modules",
    "get_dependency_chain",
}


async def _list_tools(target: Path, full: bool) -> set[str]:
    env = dict(os.environ)
    env.pop("COLMENA_MCP_FULL", None)
    env["COLMENA_TARGET_REPO"] = str(target)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    if full:
        env["COLMENA_MCP_FULL"] = "1"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-P", "-m", "app.mcp_server_full"],
        cwd=str(Path(__file__).resolve().parents[1]),
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            response = await session.list_tools()
            return {tool.name for tool in response.tools}


@pytest.mark.asyncio
async def test_default_profile_exposes_only_curated_tools(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")

    names = await _list_tools(repo, full=False)
    assert names == EXPECTED_CURATED
    assert len(names) == 14
    assert "get_memory_rules" not in names


@pytest.mark.asyncio
async def test_full_profile_exposes_extended_tools_without_memory_rules(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")

    names = await _list_tools(repo, full=True)
    assert names == EXPECTED_CURATED | EXPECTED_FULL_ONLY
    assert len(names) == 19
    assert "get_memory_rules" not in names


@pytest.mark.asyncio
async def test_target_repo_package_names_do_not_shadow_installed_mcp(tmp_path: Path):
    repo = tmp_path / "repo"
    for pkg in ("app", "core", "infra", "scripts"):
        (repo / pkg).mkdir(parents=True)
        (repo / pkg / "__init__.py").write_text(
            f"raise RuntimeError('target repo shadowed {pkg}')\n", encoding="utf-8"
        )
    repo_root = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "PYTHONPATH": str(repo_root),
        "COLMENA_TARGET_REPO": str(repo),
    }
    env.pop("COLMENA_MCP_FULL", None)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-P", "-m", "app.mcp_server_full"],
        cwd=str(repo),
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            response = await session.list_tools()
            assert {tool.name for tool in response.tools} == EXPECTED_CURATED
