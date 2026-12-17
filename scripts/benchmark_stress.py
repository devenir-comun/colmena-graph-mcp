"""Small Windows/concurrency stress benchmark: MCP readers + Blue-Green swaps + hostile files."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

READER_CODE = r'''
import asyncio, json, os, pathlib, sys, time
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

repo, stop_path, ready_path, seed, symbol, py_path = sys.argv[1:7]
env = {**os.environ, "PYTHONPATH": py_path}
env.pop("COLMENA_TARGET_REPO", None)
env.pop("COLMENA_AUTO_COVERAGE_REFRESH", None)
params = StdioServerParameters(
    command=sys.executable,
    args=["-P", "-m", "app.mcp_server_full"],
    cwd=repo,
    env=env,
)
probes = [
    ("get_system_health", {}),
    ("impact_analysis", {"symbol": symbol}),
    ("pack_context", {"seed_file": seed, "token_budget": 500}),
    ("select_tests", {"changed_files": [seed]}),
]

async def main():
    samples = {name: [] for name, _ in probes}
    errors = []
    deadline = time.time() + 60
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            await session.call_tool("get_system_health", {})
            pathlib.Path(ready_path).write_text("ready", encoding="utf-8")
            index = 0
            while not pathlib.Path(stop_path).exists() and time.time() < deadline:
                name, args = probes[index % len(probes)]
                index += 1
                started = time.perf_counter()
                try:
                    result = await session.call_tool(name, args)
                    if getattr(result, "isError", False):
                        errors.append(f"{name}: tool error")
                    else:
                        samples[name].append((time.perf_counter() - started) * 1000.0)
                except Exception as exc:
                    errors.append(f"{name}: {type(exc).__name__}: {str(exc)[:120]}")
                await asyncio.sleep(0.001)
    print("STRESS_JSON " + json.dumps({"samples": samples, "errors": errors}), flush=True)

asyncio.run(main())
'''


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def _handle_count(pid: int) -> int | None:
    try:
        import psutil
        proc = psutil.Process(pid)
        count = int(proc.num_handles()) if hasattr(proc, "num_handles") else 0
        for child in proc.children(recursive=True):
            try:
                if hasattr(child, "num_handles"):
                    count += int(child.num_handles())
            except Exception:
                pass
        return count
    except Exception:
        return None


def _copy_repo(repo: Path, dest: Path) -> None:
    def ignore(_dir: str, names: list[str]) -> set[str]:
        return {
            name for name in names
            if name in {".git", ".colmena", "node_modules", ".venv", "target", "__pycache__"}
        }
    shutil.copytree(repo, dest, ignore=ignore, symlinks=False)


def _run_stress(repo: Path, readers: int, swaps: int) -> dict[str, Any]:
    from infra.code_intel import build_ontology
    from infra.ladybug.blue_green import publish_blue_green
    from scripts.initialize_and_index import main as initialize_and_index

    with tempfile.TemporaryDirectory(prefix="colmena_stress_") as td:
        root = Path(td)
        work = root / "repo"
        _copy_repo(repo, work)
        probe_file = work / "stress_probe.ts"
        probe_file.write_text(
            "export function stressProbe(): number { return 0; }\n", encoding="utf-8"
        )
        data_dir = work / ".colmena"
        data_dir.mkdir(exist_ok=True)
        db_path = data_dir / "core.lbug"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            initialize_and_index(db_path=str(db_path), root_dir=str(work))
        graph = build_ontology(str(work))
        seed = "stress_probe.ts"
        symbol = "stressProbe"
        if not any(n.get("type") == "file" and n.get("name") == seed for n in graph.nodes.values()):
            raise RuntimeError("stress probe file was not indexed")

        stop = root / "stop.flag"
        ready = [root / f"ready_{i}.flag" for i in range(readers)]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", READER_CODE, str(work), str(stop), str(ready[i]),
                 seed, symbol, str(ROOT)],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", env=env,
            )
            for i in range(readers)
        ]
        try:
            deadline = time.time() + 90
            while time.time() < deadline:
                if all(path.exists() for path in ready):
                    break
                if any(proc.poll() is not None for proc in procs):
                    break
                time.sleep(0.2)
            ready_count = sum(1 for path in ready if path.exists())
            handles_before = {str(proc.pid): _handle_count(proc.pid) for proc in procs}
            swap_samples: list[float] = []
            swap_errors: list[str] = []
            for i in range(1, swaps + 1):
                probe_file.write_text(
                    f"export function stressProbe(): number {{ return {i}; }}\n",
                    encoding="utf-8",
                )
                started = time.perf_counter()
                try:
                    result = publish_blue_green(
                        changed_files=[str(probe_file)],
                        root_dir=str(work),
                        data_dir=str(data_dir),
                    )
                    if not result.get("published"):
                        swap_errors.append(str(result.get("errors") or result)[:160])
                    else:
                        swap_samples.append((time.perf_counter() - started) * 1000.0)
                except Exception as exc:
                    swap_errors.append(f"{type(exc).__name__}: {str(exc)[:160]}")
            handles_after = {str(proc.pid): _handle_count(proc.pid) for proc in procs}
        finally:
            stop.write_text("stop", encoding="utf-8")

        reader_outputs: list[dict[str, Any]] = []
        reader_errors: list[str] = []
        for proc in procs:
            try:
                out, _err = proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, _err = proc.communicate(timeout=5)
                reader_errors.append("reader timeout")
            parsed = None
            for line in out.splitlines():
                if line.startswith("STRESS_JSON "):
                    try:
                        parsed = json.loads(line[len("STRESS_JSON "):])
                    except ValueError:
                        pass
            if parsed is None:
                reader_errors.append(f"reader pid {proc.pid} rc={proc.returncode} no JSON")
            else:
                reader_outputs.append(parsed)

        aggregate: dict[str, list[float]] = {}
        for output in reader_outputs:
            for tool, values in output.get("samples", {}).items():
                aggregate.setdefault(tool, []).extend(float(v) for v in values)
            reader_errors.extend(output.get("errors", []))
        all_latencies = [value for values in aggregate.values() for value in values]
        handle_deltas = []
        for pid, before in handles_before.items():
            after = handles_after.get(pid)
            if before is not None and after is not None:
                handle_deltas.append(after - before)
        tool_stats = {
            tool: {
                "count": len(values),
                "p50_ms": _percentile(values, 50),
                "p95_ms": _percentile(values, 95),
                "p99_ms": _percentile(values, 99),
            }
            for tool, values in sorted(aggregate.items())
        }
        report = {
            "readers_requested": readers,
            "readers_ready": ready_count,
            "swaps_requested": swaps,
            "swapped": len(swap_samples),
            "swap_latency_ms": {
                "p50": _percentile(swap_samples, 50),
                "p95": _percentile(swap_samples, 95),
                "p99": _percentile(swap_samples, 99),
            },
            "swap_errors": swap_errors[:20],
            "reader_errors": reader_errors[:30],
            "reader_tool_latency_ms": tool_stats,
            "reader_all_latency_ms": {
                "count": len(all_latencies),
                "p50": _percentile(all_latencies, 50),
                "p95": _percentile(all_latencies, 95),
                "p99": _percentile(all_latencies, 99),
            },
            "handle_counts": {
                "before": handles_before,
                "after": handles_after,
                "deltas": handle_deltas,
            },
        }
    return report


def _run_hostile() -> dict[str, Any]:
    from infra.code_intel import build_ontology
    from infra.code_intel.context_packer import pack_context
    from infra.code_intel.impact_analyzer import analyze_impact
    from scripts.initialize_and_index import main as initialize_and_index

    result: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="colmena_hostile_") as td:
        root = Path(td)
        (root / "src").mkdir()
        (root / "src" / "broken.py").write_text(
            "class Broken:\n    def oops(:\n        return (\n", encoding="utf-8"
        )
        generated = root / "src" / "generated.ts"
        lines = [f"export const gen_{i}: number = {i};" for i in range(10000)]
        generated.write_text("\n".join(lines) + "\n", encoding="utf-8")
        (root / "src" / "circular_a.ts").write_text(
            "import { cycleB } from './circular_b';\n"
            "export function cycleA(): number { return cycleB(); }\n",
            encoding="utf-8",
        )
        (root / "src" / "circular_b.ts").write_text(
            "import { cycleA } from './circular_a';\n"
            "export function cycleB(): number { return cycleA(); }\n",
            encoding="utf-8",
        )
        started = time.perf_counter()
        index_error = None
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                initialize_and_index(
                    db_path=str(root / "data" / "core.lbug"), root_dir=str(root)
                )
        except Exception as exc:
            index_error = f"{type(exc).__name__}: {exc}"
        result["index_s"] = round(time.perf_counter() - started, 3)
        result["index_error"] = index_error
        started = time.perf_counter()
        graph = build_ontology(str(root))
        result["graph_build_s"] = round(time.perf_counter() - started, 3)
        result["files"] = sum(1 for n in graph.nodes.values() if n.get("type") == "file")
        result["nodes"] = graph.node_count
        started = time.perf_counter()
        pack_error = None
        packed_info: dict[str, Any] = {}
        try:
            packed = pack_context(
                graph, "src/circular_a.ts", root_dir=str(root),
                token_budget=500, top_k=8,
            )
            packed_info = {
                "tokens_used": packed.get("tokens_used"),
                "neighbors_included": len(packed.get("neighbors_included", [])),
                "markdown_chars": len(packed.get("packed_markdown", "")),
                "generated_included": "generated.ts" in str(packed.get("neighbors_included", [])),
            }
        except Exception as exc:
            pack_error = f"{type(exc).__name__}: {exc}"
        result["pack_context_s"] = round(time.perf_counter() - started, 3)
        result["pack_context_error"] = pack_error
        result["pack_context"] = packed_info
        started = time.perf_counter()
        impact_error = None
        impact_info: dict[str, Any] = {}
        try:
            impact = analyze_impact(graph, "cycleA", max_depth=2)
            impact_info = {
                "direct_callers": len(impact.direct_callers),
                "total_impact_count": impact.total_impact_count,
            }
        except Exception as exc:
            impact_error = f"{type(exc).__name__}: {exc}"
        result["impact_analysis_s"] = round(time.perf_counter() - started, 3)
        result["impact_analysis_error"] = impact_error
        result["impact_analysis"] = impact_info
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--readers", type=int, default=8)
    parser.add_argument("--swaps", type=int, default=20)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    repo = Path(args.repo).resolve()
    report = {
        "repo": str(repo),
        "stress": _run_stress(repo, args.readers, args.swaps),
        "hostile": _run_hostile(),
    }
    text = json.dumps(report, indent=2, default=str)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
