"""Measure the MCP tool-definition token overhead of each server profile.

Connects to the real stdio MCP server, calls `tools/list`, and reports the
serialized schema size and token counts for the curated (14-tool) and full
(19-tool) profiles. Uses tiktoken when available (`cl100k_base` / `o200k_base`)
and always reports a portable `chars // 4` proxy plus raw UTF-8 bytes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _tokenizers() -> dict[str, Any]:
    try:
        import tiktoken
    except ImportError:
        return {}
    out: dict[str, Any] = {}
    for name in ("cl100k_base", "o200k_base"):
        try:
            out[name] = tiktoken.get_encoding(name)
        except Exception:
            pass
    return out


def _serialized_tools(tools: list[Any]) -> str:
    payload = []
    for tool in tools:
        if hasattr(tool, "model_dump"):
            payload.append(tool.model_dump(mode="json", by_alias=True, exclude_none=True))
        elif isinstance(tool, dict):
            payload.append(tool)
        else:
            payload.append(
                {
                    "name": getattr(tool, "name", ""),
                    "description": getattr(tool, "description", ""),
                    "inputSchema": getattr(tool, "input_schema", {}),
                }
            )
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


async def _measure_profile(full: bool) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    with tempfile.TemporaryDirectory(prefix="colmena_tools_tokens_") as td:
        repo = Path(td)
        env = dict(os.environ)
        env.pop("COLMENA_MCP_FULL", None)
        env["PYTHONPATH"] = str(ROOT)
        env["COLMENA_TARGET_REPO"] = str(repo)
        if full:
            env["COLMENA_MCP_FULL"] = "1"
        params = StdioServerParameters(
            command=sys.executable,
            args=["-P", "-m", "app.mcp_server_full"],
            cwd=str(repo),
            env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.list_tools()
                tools = list(result.tools)
                serialized = _serialized_tools(tools)
                per_tool = []
                for tool in tools:
                    one = _serialized_tools([tool])
                    per_tool.append(
                        {
                            "name": tool.name,
                            "bytes": len(one.encode("utf-8")),
                            "tokens_cl100k": None,
                        }
                    )
                tokenizers = _tokenizers()
                if tokenizers:
                    for encoding_name, encoding in tokenizers.items():
                        if encoding_name == "cl100k_base":
                            for entry, tool in zip(per_tool, tools):
                                entry["tokens_cl100k"] = len(
                                    encoding.encode(_serialized_tools([tool]))
                                )
                result_payload: dict[str, Any] = {
                    "profile": "full" if full else "curated",
                    "tool_count": len(tools),
                    "json_bytes": len(serialized.encode("utf-8")),
                    "json_chars": len(serialized),
                    "proxy_chars_div4": len(serialized) // 4,
                    "tokens": {
                        name: len(enc.encode(serialized)) for name, enc in tokenizers.items()
                    },
                    "tools": per_tool,
                }
    return result_payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    report = {
        "curated": asyncio.run(_measure_profile(False)),
        "full": asyncio.run(_measure_profile(True)),
    }
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
