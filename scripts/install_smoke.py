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
    "trace_route",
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


def _read_rpc(proc: subprocess.Popen[str], expected_id: int | None) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        line = proc.stdout.readline() if proc.stdout is not None else ""
        if not line:
            stderr = proc.stderr.read() if proc.stderr is not None else ""
            raise SystemExit(f"MCP server exited before response {expected_id}: {stderr[-1000:]}")
        if not line.strip():
            continue
        message = json.loads(line)
        if expected_id is None or message.get("id") == expected_id:
            return message
    raise SystemExit(f"timed out waiting for MCP response {expected_id}")


def _send_rpc(proc: subprocess.Popen[str], payload: dict) -> None:
    if proc.stdin is None:
        raise SystemExit("MCP server stdin unavailable")
    proc.stdin.write(json.dumps(payload) + "\n")
    proc.stdin.flush()


def _mcp_tool_names(target: Path, full: bool = False) -> set[str]:
    """Raw JSON-RPC stdio handshake using only the standard library."""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("COLMENA_MCP_FULL", None)
    env["COLMENA_TARGET_REPO"] = str(target)
    if full:
        env["COLMENA_MCP_FULL"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-P", "-m", "app.mcp_server_full"],
        cwd=str(target),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        _send_rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "colmena-install-smoke", "version": "1"},
                },
            },
        )
        init = _read_rpc(proc, 1)
        if "result" not in init or init["result"].get("serverInfo", {}).get("name") != "Colmena-Graph-MCP":
            raise SystemExit(f"unexpected MCP initialize response: {init}")
        _send_rpc(proc, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        _send_rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listed = _read_rpc(proc, 2)
        tools = listed.get("result", {}).get("tools", [])
        names = {tool.get("name") for tool in tools}
        if not full:
            _send_rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "search_code", "arguments": {"query": "issue_invoice"}},
                },
            )
            called = _read_rpc(proc, 3)
            content = called.get("result", {}).get("content", [])
            text = content[0].get("text", "[]") if content else "[]"
            hits = json.loads(text)
            if not any(hit.get("name") == "issue_invoice" for hit in hits):
                raise SystemExit(f"MCP search_code did not find symbol: {hits}")
        return names
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            raise SystemExit("MCP server did not exit after stdin close")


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

        curated = _mcp_tool_names(repo, full=False)
        if curated != EXPECTED_CURATED:
            raise SystemExit(f"unexpected curated toolset: {sorted(curated)}")
        full = _mcp_tool_names(repo, full=True)
        if not (EXPECTED_CURATED <= full and len(full) == 19):
            raise SystemExit(f"unexpected full toolset: {sorted(full)}")
        if "get_memory_rules" in full:
            raise SystemExit("get_memory_rules must not be exposed")

        print(f"clean-install smoke OK: curated={len(curated)} full={len(full)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
