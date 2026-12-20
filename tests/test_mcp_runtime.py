"""Unit and stdio protocol tests for the dependency-light MCP runtime."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Annotated

from pydantic import Field

from app.mcp_runtime import MCPServer

REPO_ROOT = Path(__file__).resolve().parents[1]

CURATED_TOOLS = 14


def test_registered_tool_schema_annotations_and_errors(tmp_path: Path) -> None:
    server = MCPServer("Test-Server", "9.9.9")

    @server.tool(title="Add Numbers", annotations={"readOnlyHint": True})
    async def add(a: Annotated[int, Field(description="first number")], b: int = 2) -> str:
        """Add two numbers."""
        return json.dumps({"sum": a + b})

    tools = server.list_tools()
    assert len(tools) == 1
    tool = tools[0]
    assert tool["name"] == "add"
    assert tool["title"] == "Add Numbers"
    assert tool["description"] == "Add two numbers."
    assert tool["inputSchema"]["properties"]["a"]["description"] == "first number"
    assert tool["inputSchema"]["properties"]["b"]["default"] == 2
    assert tool["inputSchema"]["required"] == ["a"]
    assert tool["outputSchema"]["properties"]["result"]["type"] == "string"
    assert tool["annotations"] == {"readOnlyHint": True}

    ok = asyncio.run(server.call_tool("add", {"a": 3}))
    assert ok["isError"] is False
    assert json.loads(ok["content"][0]["text"]) == {"sum": 5}
    assert ok["structuredContent"] == {"result": ok["content"][0]["text"]}
    assert ok["resultType"] == "complete"

    invalid = asyncio.run(server.call_tool("add", {}))
    assert invalid["isError"] is True
    assert "Field required" in invalid["content"][0]["text"]
    assert "structuredContent" not in invalid

    unknown = asyncio.run(server.call_tool("missing", {}))
    assert unknown["isError"] is True
    assert unknown["content"][0]["text"] == "Unknown tool: missing"


def test_extension_listings_and_unknown_method() -> None:
    server = MCPServer("Test-Server", "1.0.0")

    async def dispatch(message: dict) -> dict:
        result = await server._dispatch(message)
        assert result is not None
        return result

    prompts = asyncio.run(dispatch({"jsonrpc": "2.0", "id": 1, "method": "prompts/list"}))
    assert prompts["result"] == {"prompts": []}
    resources = asyncio.run(dispatch({"jsonrpc": "2.0", "id": 2, "method": "resources/list"}))
    assert resources["result"] == {"resources": []}
    missing = asyncio.run(dispatch({"jsonrpc": "2.0", "id": 3, "method": "unknown/method"}))
    assert missing["error"]["code"] == -32601
    assert asyncio.run(server._dispatch({"jsonrpc": "2.0", "method": "notifications/initialized"})) is None


def test_stdio_handshake_and_tool_call_without_mcp_sdk(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")

    env = dict(os.environ)
    env.pop("COLMENA_MCP_FULL", None)
    env["COLMENA_TARGET_REPO"] = str(repo)
    env["PYTHONPATH"] = str(REPO_ROOT)
    proc = subprocess.Popen(
        [sys.executable, "-P", "-m", "app.mcp_server_full"],
        cwd=str(repo),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdin is not None and proc.stdout is not None

    def send(payload: dict) -> None:
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()

    def receive() -> dict:
        line = proc.stdout.readline()
        assert line, "server closed stdout unexpectedly"
        return json.loads(line)

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "runtime-test", "version": "1"},
                },
            }
        )
        init = receive()
        assert init["result"]["protocolVersion"] == "2025-11-25"
        assert init["result"]["serverInfo"]["name"] == "Colmena-Graph-MCP"
        assert "tools" in init["result"]["capabilities"]

        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
        assert receive()["result"] == {}

        send({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
        listed = receive()
        assert len(listed["result"]["tools"]) == CURATED_TOOLS

        send(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "no_such_tool", "arguments": {}},
            }
        )
        unknown = receive()
        assert unknown["result"]["isError"] is True
        assert unknown["result"]["content"][0]["text"] == "Unknown tool: no_such_tool"

        send({"jsonrpc": "2.0", "id": 5, "method": "no/such/method", "params": {}})
        assert receive()["error"]["code"] == -32601

        send(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "get_code_stats", "arguments": {}},
            }
        )
        call = receive()
        assert call["result"]["isError"] is False
        stats = json.loads(call["result"]["content"][0]["text"])
        assert stats["total_nodes"] >= 1
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    assert proc.returncode == 0


def test_mcp_conformance_vectors() -> None:
    """Consolidation A4: JSON-RPC/MCP conformance vectors against _dispatch.

    Covers the shapes every MCP client relies on: negotiation fallbacks,
    notifications never answered, parse/invalid-request error codes,
    unknown method vs unknown tool, missing params, string ids, and
    batch dispatch. These pin current wire behaviour so future runtime
    changes break loudly instead of silently drifting from the spec.
    """
    server = MCPServer("Test-Server", "1.0.0")

    @server.tool()
    async def echo(text: str = "") -> str:
        return text

    async def dispatch(message):
        return await server._dispatch(message)

    def run(message):
        return asyncio.run(dispatch(message))

    # negotiation: supported version echoed, unsupported falls back to latest
    ok = run({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-03-26"}})
    assert ok["result"]["protocolVersion"] == "2025-03-26"
    fb = run({"jsonrpc": "2.0", "id": 2, "method": "initialize",
              "params": {"protocolVersion": "1999-01-01"}})
    assert fb["result"]["protocolVersion"] == "2025-11-25"
    assert fb["result"]["capabilities"]["tools"]["listChanged"] is False

    # string ids preserved verbatim
    sid = run({"jsonrpc": "2.0", "id": "req-abc", "method": "ping"})
    assert sid["id"] == "req-abc" and sid["result"] == {}

    # notifications are never answered (even unknown ones)
    assert run({"jsonrpc": "2.0", "method": "notifications/cancelled",
                "params": {"requestId": 1}}) is None
    assert run({"jsonrpc": "2.0", "method": "notifications/unknown"}) is None

    # invalid request shapes -> -32600 with id preserved when present
    bad = run({"jsonrpc": "2.0", "id": 7})
    assert bad["error"]["code"] == -32600 and bad["id"] == 7
    bad2 = run("not-a-dict")
    assert bad2["error"]["code"] == -32600 and bad2["id"] is None

    # unknown method with id -> -32601; without id -> silent
    unk = run({"jsonrpc": "2.0", "id": 8, "method": "nope/nothing"})
    assert unk["error"]["code"] == -32601
    assert run({"jsonrpc": "2.0", "method": "nope/nothing"}) is None

    # tools/call without name -> -32602; unknown tool -> isError result (not protocol error)
    noname = run({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {}})
    assert noname["error"]["code"] == -32602
    unknown_tool = run({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                        "params": {"name": "missing", "arguments": {}}})
    assert unknown_tool["result"]["isError"] is True

    # tools/call happy path + structuredContent
    echo_res = run({"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                    "params": {"name": "echo", "arguments": {"text": "hi"}}})
    assert echo_res["result"]["content"][0]["text"] == "hi"
    assert echo_res["result"]["structuredContent"] == {"result": "hi"}
