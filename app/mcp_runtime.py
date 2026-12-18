"""Dependency-light MCP stdio runtime (JSON-RPC 2.0 over newline-delimited stdio).

This implements the subset of the Model Context Protocol used by Colmena:
``initialize``, ``ping``, ``tools/list``, ``tools/call`` plus empty
``resources``/``prompts`` listings. It intentionally avoids the full MCP SDK
HTTP/SSE/OAuth dependency stack; tool schemas and argument validation come from
pydantic, which is already required by the server and verifiable memory store.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, get_type_hints

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

HANDSHAKE_PROTOCOL_VERSIONS = (
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
)
LATEST_HANDSHAKE_VERSION = HANDSHAKE_PROTOCOL_VERSIONS[-1]

# Hard cap on one newline-delimited JSON-RPC frame. The stdio loop used an
# unbounded readline(), so a single giant line (buggy/compromised client,
# forwarded agent payload) was buffered whole in memory before parsing.
# Frames over the cap are drained to end-of-line and answered with a
# parse error; the session stays usable for the next frame.
MAX_FRAME_BYTES = 16 * 1024 * 1024


class _ArgModelBase(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)


def _signature_hints(fn: Callable[..., Any]) -> dict[str, Any]:
    try:
        return get_type_hints(fn, include_extras=True)
    except Exception:
        return {}


def build_input_model(fn: Callable[..., Any]) -> type[BaseModel]:
    """Build the pydantic argument model for a tool function."""
    sig = inspect.signature(fn)
    hints = _signature_hints(fn)
    fields: dict[str, Any] = {}
    for name, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        annotation = hints.get(name, param.annotation)
        if annotation is inspect.Parameter.empty:
            annotation = Any
        if param.default is inspect.Parameter.empty:
            fields[name] = (annotation, ...)
        else:
            fields[name] = (annotation, param.default)
    return create_model(f"{fn.__name__}Arguments", __base__=_ArgModelBase, **fields)


def build_output_model(fn: Callable[..., Any]) -> type[BaseModel]:
    """Build the pydantic result model wrapping a tool's return annotation."""
    sig = inspect.signature(fn)
    annotation = _signature_hints(fn).get("return", sig.return_annotation)
    if annotation is inspect.Parameter.empty:
        annotation = Any
    return create_model(f"{fn.__name__}Output", result=(annotation, ...))


@dataclass(frozen=True)
class _RegisteredTool:
    name: str
    title: str | None
    description: str
    input_model: type[BaseModel]
    input_schema: dict[str, Any]
    output_model: type[BaseModel]
    output_schema: dict[str, Any]
    annotations: dict[str, Any] | None
    fn: Callable[..., Any]


@dataclass(frozen=True)
class _JsonRpcError(Exception):
    code: int
    message: str
    data: Any = None


def _tool_payload(tool: _RegisteredTool) -> dict[str, Any]:
    payload: dict[str, Any] = {"name": tool.name}
    if tool.title is not None:
        payload["title"] = tool.title
    if tool.description:
        payload["description"] = tool.description
    payload["inputSchema"] = tool.input_schema
    payload["outputSchema"] = tool.output_schema
    if tool.annotations is not None:
        payload["annotations"] = tool.annotations
    return payload


class MCPServer:
    """Minimal async MCP server exposing registered tools over stdio."""

    def __init__(self, name: str, version: str) -> None:
        self.name = name
        self.version = version
        self._tools: dict[str, _RegisteredTool] = {}

    def tool(
        self,
        *,
        title: str | None = None,
        description: str | None = None,
        annotations: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.add_tool(fn, title=title, description=description, annotations=annotations)
            return fn

        return decorator

    def add_tool(
        self,
        fn: Callable[..., Any],
        *,
        title: str | None = None,
        description: str | None = None,
        annotations: dict[str, Any] | None = None,
    ) -> None:
        input_model = build_input_model(fn)
        output_model = build_output_model(fn)
        self._tools[fn.__name__] = _RegisteredTool(
            name=fn.__name__,
            title=title,
            description=description if description is not None else (fn.__doc__ or ""),
            input_model=input_model,
            input_schema=input_model.model_json_schema(by_alias=True),
            output_model=output_model,
            output_schema=output_model.model_json_schema(),
            annotations=annotations,
            fn=fn,
        )

    def list_tools(self) -> list[dict[str, Any]]:
        return [_tool_payload(tool) for tool in self._tools.values()]

    async def call_tool(self, name: str, arguments: Any) -> dict[str, Any]:
        tool = self._tools.get(name)
        if tool is None:
            return _error_result(f"Unknown tool: {name}")
        if not isinstance(arguments, dict):
            return _error_result(f"Error executing tool {name}: arguments must be an object")
        try:
            validated = tool.input_model.model_validate(arguments)
        except ValidationError as exc:
            return _error_result(f"Error executing tool {name}: {exc}")
        kwargs = {field: getattr(validated, field) for field in tool.input_model.model_fields}
        try:
            result = tool.fn(**kwargs)
            if inspect.isawaitable(result):
                result = await result
        except Exception:
            return _error_result(f"Error executing tool {name}")
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        try:
            structured = tool.output_model.model_validate({"result": result}).model_dump(mode="json")
        except Exception:
            return _error_result(f"Error executing tool {name}")
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": structured,
            "isError": False,
            "resultType": "complete",
        }

    async def _dispatch(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return _error_response(None, -32600, "Invalid Request")
        has_id = "id" in message
        msg_id = message.get("id")
        method = message.get("method")
        if not isinstance(method, str):
            if not has_id:
                return None
            return _error_response(msg_id, -32600, "Invalid Request")
        if method.startswith("notifications/"):
            return None
        params = message.get("params")
        if not isinstance(params, dict):
            params = {}
        try:
            if method == "initialize":
                requested = params.get("protocolVersion")
                protocol = (
                    requested
                    if isinstance(requested, str) and requested in HANDSHAKE_PROTOCOL_VERSIONS
                    else LATEST_HANDSHAKE_VERSION
                )
                result: dict[str, Any] = {
                    "protocolVersion": protocol,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": self.name, "version": self.version},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                name = params.get("name")
                if not isinstance(name, str):
                    return _error_response(msg_id, -32602, "Invalid params: tool name required")
                arguments = params.get("arguments")
                if arguments is None:
                    arguments = {}
                result = await self.call_tool(name, arguments)
            elif method in ("resources/list", "resources/templates/list", "prompts/list"):
                key = {
                    "resources/list": "resources",
                    "resources/templates/list": "resourceTemplates",
                    "prompts/list": "prompts",
                }[method]
                result = {key: []}
            elif method == "logging/setLevel":
                result = {}
            else:
                if not has_id:
                    return None
                return _error_response(msg_id, -32601, f"Method not found: {method}")
        except Exception as exc:  # pragma: no cover - defensive protocol boundary
            if not has_id:
                return None
            return _error_response(msg_id, -32603, f"Internal error: {exc}")
        if not has_id:
            return None
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def run(self) -> None:
        """Serve MCP JSON-RPC messages over stdin/stdout until EOF."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        stdin = sys.stdin.buffer
        stdout = sys.stdout.buffer
        try:
            while True:
                raw = stdin.readline(MAX_FRAME_BYTES + 1)
                if not raw:
                    break
                if len(raw) == MAX_FRAME_BYTES + 1 and not raw.endswith(b"\n"):
                    # Oversized frame: drain the rest of the line without
                    # buffering it, then report a parse error for it.
                    while True:
                        more = stdin.readline(MAX_FRAME_BYTES + 1)
                        if not more or more.endswith(b"\n"):
                            break
                    _write_message(stdout, _error_response(None, -32700, "Parse error"))
                    continue
                line = raw.decode("utf-8-sig", errors="replace").strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except Exception:
                    _write_message(stdout, _error_response(None, -32700, "Parse error"))
                    continue
                if isinstance(payload, list):
                    responses: list[dict[str, Any]] = []
                    for item in payload:
                        response = loop.run_until_complete(self._dispatch(item))
                        if response is not None:
                            responses.append(response)
                    if responses:
                        _write_message(stdout, responses)
                else:
                    response = loop.run_until_complete(self._dispatch(payload))
                    if response is not None:
                        _write_message(stdout, response)
        except (KeyboardInterrupt, BrokenPipeError):
            pass
        finally:
            loop.close()


def _error_result(message: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
        "resultType": "complete",
    }


def _error_response(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": code, "message": message},
    }


def _write_message(stdout: Any, payload: Any) -> None:
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    stdout.write(line.encode("utf-8"))
    stdout.flush()
