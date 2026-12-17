"""Small NVIDIA/OpenAI-compatible LLM smoke benchmark with and without Colmena MCP.

This is an end-to-end plumbing/economics smoke test, not a full SWE-bench run:
the same model gets native file tools in both arms; the MCP arm additionally
gets the installed Colmena curated MCP tools (13 tools). API keys are read from
environment variables and never written to the report.

Environment: NVIDIA_API_KEY_2 / NVIDIA_API_KEY_3 / NVIDIA_API_KEY (first usable).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "build", "dist"}


def _api_key() -> str:
    for name in ("NVIDIA_API_KEY_2", "NVIDIA_API_KEY_3", "NVIDIA_API_KEY"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    raise SystemExit("No NVIDIA_API_KEY* environment variable is set")


def _chat(
    key: str, model: str, messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None, max_tokens: int = 1200,
) -> dict[str, Any]:
    url = os.environ.get(
        "NVIDIA_CHAT_URL", "https://integrate.api.nvidia.com/v1/chat/completions"
    )
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:300]
        raise RuntimeError(f"chat HTTP {exc.code}: {detail}") from exc


def _native_tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "list_files",
                "description": "List repository files matching a glob pattern.",
                "parameters": {
                    "type": "object",
                    "properties": {"pattern": {"type": "string", "default": "**/*.py"}},
                    "required": ["pattern"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "grep_files",
                "description": "Regex search across repository files.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string"},
                        "include": {"type": "string", "default": "*.py"},
                    },
                    "required": ["pattern"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a repository file with line numbers.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "max_lines": {"type": "integer", "default": 80},
                    },
                    "required": ["path"],
                },
            },
        },
    ]


def _run_native(repo: Path, name: str, args: dict[str, Any]) -> str:
    root = repo.resolve()

    def safe(path: str) -> Path | None:
        candidate = (root / path).resolve()
        try:
            candidate.relative_to(root)
            return candidate
        except ValueError:
            return None

    if name == "list_files":
        pattern = str(args.get("pattern", "**/*.py"))
        if os.path.isabs(pattern) or ".." in Path(pattern).parts:
            return "error: pattern outside repo"
        files = []
        for p in sorted(root.glob(pattern)):
            if not p.is_file():
                continue
            if any(part in _SKIP_DIRS for part in p.relative_to(root).parts):
                continue
            files.append(p.relative_to(root).as_posix())
            if len(files) >= 200:
                break
        return "\n".join(files)
    if name == "grep_files":
        try:
            regex = re.compile(str(args.get("pattern", "")))
        except re.error as exc:
            return f"error: {exc}"
        include = str(args.get("include", "*.py"))
        hits: list[str] = []
        for p in sorted(root.rglob(include)):
            if not p.is_file() or any(part in _SKIP_DIRS for part in p.parts):
                continue
            try:
                for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if regex.search(line):
                        hits.append(f"{p.relative_to(root).as_posix()}:{i}: {line[:160]}")
                        if len(hits) >= 60:
                            return "\n".join(hits)
            except OSError:
                continue
        return "\n".join(hits)
    if name == "read_file":
        path = safe(str(args.get("path", "")))
        if not path or not path.is_file():
            return "error: file not found or outside repo"
        limit = max(1, min(int(args.get("max_lines", 80)), 200))
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[:limit]
        return "\n".join(f"{i}: {line}" for i, line in enumerate(lines, 1))
    return f"error: unknown tool {name}"


def _mcp_tool_to_openai(tool: Any) -> dict[str, Any]:
    schema = getattr(tool, "input_schema", None) or {"type": "object", "properties": {}}
    if not isinstance(schema, dict) or schema.get("type") != "object":
        schema = {"type": "object", "properties": {}}
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": getattr(tool, "description", "") or "",
            "parameters": schema,
        },
    }


async def _run_arm(
    key: str, model: str, repo: Path, tasks: list[dict[str, Any]],
    use_mcp: bool, max_steps: int = 4, max_tokens: int = 1200,
) -> dict[str, Any]:
    native_names = {"list_files", "grep_files", "read_file"}
    results: list[dict[str, Any]] = []

    async def answer_task(task: dict[str, Any], session: Any, tool_defs: list[dict[str, Any]]) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "You are a coding agent answering questions about the target repository. "
                    "Use tools when useful; finish with a concise final answer."
                ),
            },
            {"role": "user", "content": task["question"]},
        ]
        total_prompt = total_completion = total_tokens = 0
        tool_calls_log: list[str] = []
        started = time.perf_counter()
        final = ""
        steps = 0
        for step in range(1, max_steps + 1):
            steps = step
            response = await asyncio.to_thread(
                _chat, key, model, messages, tool_defs, max_tokens
            )
            usage = response.get("usage") or {}
            total_prompt += int(usage.get("prompt_tokens", 0) or 0)
            total_completion += int(usage.get("completion_tokens", 0) or 0)
            total_tokens += int(usage.get("total_tokens", 0) or 0)
            message = response["choices"][0]["message"]
            calls = message.get("tool_calls") or []
            if not calls:
                final = str(message.get("content") or "")
                break
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": message.get("content"),
                "tool_calls": calls,
            }
            if message.get("reasoning_content"):
                assistant_msg["reasoning_content"] = message["reasoning_content"]
            messages.append(assistant_msg)
            for call in calls:
                fn = call.get("function") or {}
                name = fn.get("name", "")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                tool_calls_log.append(name)
                if name in native_names:
                    output = _run_native(repo, name, args)
                elif session is not None:
                    try:
                        result = await session.call_tool(name, args)
                        output = "\n".join(
                            item.text for item in result.content if hasattr(item, "text")
                        )
                    except Exception as exc:
                        output = f"error: {type(exc).__name__}: {exc}"
                else:
                    output = "error: tool unavailable"
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": output[:12000],
                })
        answer_low = final.lower()
        passed = all(str(expected).lower() in answer_low for expected in task["expected"])
        return {
            "id": task["id"],
            "passed": passed,
            "answer": final[:300],
            "steps": steps,
            "tool_calls": tool_calls_log,
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "total_tokens": total_tokens,
            "elapsed_s": round(time.perf_counter() - started, 2),
        }

    if not use_mcp:
        tools = _native_tool_schemas()
        for task in tasks:
            results.append(await answer_task(task, None, tools))
    else:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        env = dict(os.environ)
        env.pop("COLMENA_MCP_FULL", None)
        env["PYTHONPATH"] = str(ROOT)
        env["COLMENA_TARGET_REPO"] = str(repo)
        params = StdioServerParameters(
            command=sys.executable,
            args=["-P", "-m", "app.mcp_server_full"],
            cwd=str(repo), env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                mcp_tools = (await session.list_tools()).tools
                tools = _native_tool_schemas() + [_mcp_tool_to_openai(t) for t in mcp_tools]
                for task in tasks:
                    results.append(await answer_task(task, session, tools))
    passed = sum(1 for r in results if r["passed"])
    return {
        "arm": "mcp" if use_mcp else "baseline",
        "tool_count": len(tools),
        "tasks": results,
        "summary": {
            "passed": passed,
            "total": len(results),
            "pass_rate": round(passed / len(results), 4) if results else 0.0,
            "mean_total_tokens": round(
                sum(r["total_tokens"] for r in results) / len(results), 1
            ) if results else 0,
            "mean_tool_calls": round(
                sum(len(r["tool_calls"]) for r in results) / len(results), 2
            ) if results else 0,
            "mean_steps": round(
                sum(r["steps"] for r in results) / len(results), 2
            ) if results else 0,
            "mean_elapsed_s": round(
                sum(r["elapsed_s"] for r in results) / len(results), 2
            ) if results else 0,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="name=path")
    parser.add_argument("--tasks", required=True, help="JSON file with task definitions")
    parser.add_argument("--model", default="stepfun-ai/step-5-preview")
    parser.add_argument("--max-steps", type=int, default=4)
    parser.add_argument("--max-tokens", type=int, default=1200)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    if "=" not in args.repo:
        raise SystemExit("--repo expects name=path")
    repo_name, raw_repo = args.repo.split("=", 1)
    repo = Path(raw_repo).expanduser().resolve()
    tasks = json.loads(Path(args.tasks).read_text(encoding="utf-8"))
    tasks = [t for t in tasks if t.get("repo", repo_name) == repo_name]
    key = _api_key()
    report: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "model": args.model,
        "repo": repo_name,
        "task_count": len(tasks),
        "note": "Small smoke benchmark; not a statistically powered SWE-bench run.",
        "arms": {},
    }
    report["arms"]["baseline"] = asyncio.run(
        _run_arm(key, args.model, repo, tasks, use_mcp=False,
                 max_steps=args.max_steps, max_tokens=args.max_tokens)
    )
    report["arms"]["mcp"] = asyncio.run(
        _run_arm(key, args.model, repo, tasks, use_mcp=True,
                 max_steps=args.max_steps, max_tokens=args.max_tokens)
    )
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
