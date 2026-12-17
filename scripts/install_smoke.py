"""Clean-install smoke test for the base package (no optional extras).

Run from *outside* the source checkout after a base install::

    pip install .
    python -m scripts.install_smoke

The script creates a small git-less target repository, exercises the CLI
(``init``, ``index``, ``doctor``, ``mcp install``), verifies mtime-based
staleness, and performs a real MCP stdio handshake for both the curated and
``--full`` profiles. It intentionally uses only base dependencies.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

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
}


def _run_cli(args: list[str], cwd: Path) -> str:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)  # exercise the installed package only
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.colmena_cli", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = proc.stdout + proc.stderr
    if proc.returncode != 0:
        raise SystemExit(f"CLI failed ({args}): rc={proc.returncode}\n{output}")
    return output


async def _mcp_tool_names(target: Path, full: bool = False) -> set[str]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("COLMENA_MCP_FULL", None)
    env["COLMENA_TARGET_REPO"] = str(target)
    if full:
        env["COLMENA_MCP_FULL"] = "1"

    params = StdioServerParameters(
        command=sys.executable,
        args=["-P", "-m", "app.mcp_server_full"],
        cwd=str(target),
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            response = await session.list_tools()
            names = {tool.name for tool in response.tools}
            if not full:
                result = await session.call_tool("search_code", {"query": "issue_invoice"})
                hits = json.loads(result.content[0].text)
                if not any(hit.get("name") == "issue_invoice" for hit in hits):
                    raise SystemExit(f"MCP search_code did not find symbol: {hits}")
            return names


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="colmena_install_smoke_") as tmp:
        root = Path(tmp)
        repo = root / "sample_repo"
        (repo / "billing").mkdir(parents=True)
        (repo / "tests").mkdir()
        (repo / "billing" / "__init__.py").write_text("", encoding="utf-8")
        invoice = repo / "billing" / "invoice.py"
        invoice.write_text(
            "def issue_invoice(amount: float) -> float:\n    return amount * 2\n",
            encoding="utf-8",
        )
        (repo / "tests" / "test_invoice.py").write_text(
            "from billing.invoice import issue_invoice\n\n"
            "def test_invoice():\n    assert issue_invoice(2) == 4\n",
            encoding="utf-8",
        )

        _run_cli(["init", "--path", str(repo)], root)
        _run_cli(["index", "--path", str(repo)], root)
        doctor = _run_cli(["doctor", "--path", str(repo)], root)
        if "Index: FRESH" not in doctor:
            raise SystemExit(f"expected FRESH index after index command:\n{doctor}")

        future = time.time() + 5
        os.utime(invoice, (future, future))
        stale = _run_cli(["doctor", "--path", str(repo)], root)
        if "Index: STALE" not in stale:
            raise SystemExit(f"expected STALE index after source edit:\n{stale}")

        _run_cli(["index", "--path", str(repo)], root)
        fresh = _run_cli(["doctor", "--path", str(repo)], root)
        if "Index: FRESH" not in fresh:
            raise SystemExit(f"expected FRESH index after re-index:\n{fresh}")

        config = json.loads(_run_cli(["mcp", "install", "--path", str(repo)], root))
        if "colmena" not in config.get("mcp", {}).get("servers", {}):
            raise SystemExit(f"unexpected MCP config: {config}")

        curated = asyncio.run(_mcp_tool_names(repo, full=False))
        if curated != EXPECTED_CURATED:
            raise SystemExit(f"unexpected curated toolset: {sorted(curated)}")
        full = asyncio.run(_mcp_tool_names(repo, full=True))
        if not (EXPECTED_CURATED <= full and len(full) == 18):
            raise SystemExit(f"unexpected full toolset: {sorted(full)}")
        if "get_memory_rules" in full:
            raise SystemExit("get_memory_rules must not be exposed")

        print(f"clean-install smoke OK: curated={len(curated)} full={len(full)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
