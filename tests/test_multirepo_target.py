"""TDD test for multi-repo COLMENA_TARGET_REPO support in ColmenaMCP."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@pytest.mark.asyncio
async def test_mcp_server_respects_colmena_target_repo_env(tmp_path: Path):
    target_repo = tmp_path / "external_project"
    (target_repo / "billing").mkdir(parents=True)
    (target_repo / "tests").mkdir(parents=True)
    (target_repo / "billing" / "invoice.py").write_text("def issue_invoice_unique_xyz():\n    return 100\n")
    (target_repo / "tests" / "test_invoice.py").write_text(
        "from billing.invoice import issue_invoice_unique_xyz\n\ndef test_inv():\n    assert issue_invoice_unique_xyz() == 100\n"
    )

    params = StdioServerParameters(
        command=sys.executable,
        args=["-P", "-m", "app.mcp_server_full"],
        cwd=str(tmp_path),
        env={
            **os.environ,
            "PYTHONPATH": os.path.abspath("."),
            "COLMENA_TARGET_REPO": str(target_repo),
        },
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            hits = json.loads((await session.call_tool("search_code", {"query": "issue_invoice_unique_xyz"})).content[0].text)
            assert any(h.get("name") == "issue_invoice_unique_xyz" for h in hits)

            sel = json.loads((await session.call_tool("select_tests", {"changed_files": ["billing/invoice.py"]})).content[0].text)
            assert sel["selected_count"] == 1
            assert sel["selected_tests"][0]["test_file"] == "tests/test_invoice.py"
