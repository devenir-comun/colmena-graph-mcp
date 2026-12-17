"""Measure Serena (LSP MCP) startup, project indexing, RSS and tools/list cost.

Requires an isolated environment with `serena-agent` installed (and whatever
language servers it needs); pass its executable path with `--serena`. The
repository is copied to a temporary directory so the source clone is untouched.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any


def _run_monitored(command: list[str], cwd: Path | None = None, timeout: float = 300.0) -> dict[str, Any]:
    started = time.perf_counter()
    proc = subprocess.Popen(
        command, cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
    )
    peak = 0
    stop = threading.Event()
    try:
        import psutil
    except ImportError:
        psutil = None  # type: ignore[assignment]

    def sample() -> None:
        nonlocal peak
        if psutil is None:
            return
        try:
            root = psutil.Process(proc.pid)
        except Exception:
            return
        while not stop.is_set():
            try:
                rss = root.memory_info().rss
                for child in root.children(recursive=True):
                    try:
                        rss += child.memory_info().rss
                    except Exception:
                        pass
                peak = max(peak, rss)
            except Exception:
                pass
            stop.wait(0.05)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        raise
    finally:
        stop.set()
        sampler.join(timeout=2)
    return {
        "returncode": proc.returncode,
        "elapsed_s": round(time.perf_counter() - started, 3),
        "peak_rss_mb": round(peak / (1024 * 1024), 1) if peak else None,
        "stdout_tail": out[-400:],
        "stderr_tail": err[-400:],
    }


async def _mcp_startup_and_tools(serena: str, project: Path) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=serena,
        args=[
            "start-mcp-server", "--project", str(project),
            "--enable-web-dashboard", "false", "--open-web-dashboard", "false",
            "--log-level", "ERROR",
        ],
    )
    started = time.perf_counter()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            elapsed = round(time.perf_counter() - started, 3)
            text = json.dumps(
                [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools],
                ensure_ascii=False, separators=(",", ":"),
            )
            tokens: dict[str, int] = {}
            try:
                import tiktoken
                for name in ("cl100k_base", "o200k_base"):
                    tokens[name] = len(tiktoken.get_encoding(name).encode(text))
            except Exception:
                pass
            return {
                "startup_s": elapsed,
                "tool_count": len(tools),
                "tools": [t.name for t in tools],
                "json_bytes": len(text.encode("utf-8")),
                "tokens": tokens,
            }


def evaluate(serena: str, name: str, repo: Path, language: str = "python") -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix=f"serena_bench_{name}_") as td:
        target = Path(td) / name
        shutil.copytree(
            repo, target,
            ignore=shutil.ignore_patterns(
                ".git", ".colmena", ".gitnexus", ".serena", ".pytest_cache",
                "__pycache__", ".venv", "node_modules",
            ),
        )
        create = _run_monitored(
            [serena, "project", "create", str(target), "--name", f"serena-{name}",
             "--ls", language, "--index"]
        )
        serena_dir = target / ".serena"
        cache_bytes = sum(
            p.stat().st_size for p in serena_dir.rglob("*") if p.is_file()
        ) if serena_dir.is_dir() else 0
        mcp = asyncio.run(_mcp_startup_and_tools(serena, target))
    return {
        "repo": name,
        "language": language,
        "project_index": create,
        "serena_cache_bytes": cache_bytes,
        "mcp": mcp,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serena", required=True, help="path to serena executable")
    parser.add_argument("--repo", action="append", required=True, help="name=path")
    parser.add_argument("--language", default="python")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    report: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "serena": args.serena,
        "repos": {},
    }
    for item in args.repo:
        if "=" not in item:
            raise SystemExit(f"--repo expects name=path, got {item!r}")
        name, raw_path = item.split("=", 1)
        repo = Path(raw_path).expanduser().resolve()
        if not repo.is_dir():
            report["repos"][name] = {"skipped": f"repo not found: {repo}"}
            continue
        report["repos"][name] = evaluate(args.serena, name, repo, args.language)
    text = json.dumps(report, indent=2, default=str)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
