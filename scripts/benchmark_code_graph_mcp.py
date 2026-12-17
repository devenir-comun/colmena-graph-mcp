"""Honest head-to-head benchmark: Colmena Graph MCP vs @sdsrs/code-graph (v0.205.0).

Measures on clean repository snapshots (never mutates source clones):
- cold graph index time (Colmena in-process build + CLI snapshot; competitor CLI)
- persisted artifact size (Colmena gzip snapshot vs competitor SQLite index)
- MCP tools/list schema bytes and cl100k/o200k tokens for both
- MCP call-graph query latency, output tokens and direct-caller overlap on
  deterministic top symbols
- graph-based test selection on real commits (Colmena select_tests vs
  competitor `affected`), with recall of changed test files

Usage:
    python scripts/benchmark_code_graph_mcp.py \
        --repo click=/path/to/click --repo zod=/path/to/zod \
        --repo gin=/path/to/gin --repo axum=/path/to/axum \
        --code-graph-bin /path/to/code-graph-mcp \
        --test-commits 3 --out docs/validation/code_graph_mcp_head_to_head.json

`--code-graph-bin` should point at the native @sdsrs/code-graph binary
(`npm install -g @sdsrs/code-graph@0.205.0` or an npx cache path). Without it the
script falls back to `npx -y @sdsrs/code-graph@0.205.0`.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.code_intel.ast_parser import find_all_source_files, is_source_file  # noqa: E402
from infra.code_intel.ontology_builder import build_ontology  # noqa: E402
from infra.code_intel.snapshot import export_snapshot, write_snapshot  # noqa: E402
from infra.code_intel.test_selector import _is_test_file, select_tests_for_changes  # noqa: E402
from scripts.benchmark_support import copy_code_tree, count_graph  # noqa: E402

COMPETITOR_VERSION = "0.205.0"


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    if extra:
        env.update(extra)
    return env


def _run(
    cmd: list[str], cwd: Path, timeout: float = 300.0, env: dict[str, str] | None = None,
) -> tuple[int, str, str, float]:
    started = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env or _env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr, (time.perf_counter() - started) * 1000.0


def _git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr[:300]}")
    return proc.stdout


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


def _serialized_tools(tools: list[dict[str, Any]]) -> str:
    return json.dumps(tools, ensure_ascii=False, separators=(",", ":"))


def _schema_metrics(tools: list[dict[str, Any]], encoders: dict[str, Any]) -> dict[str, Any]:
    serialized = _serialized_tools(tools)
    tokens = {name: len(enc.encode(serialized)) for name, enc in encoders.items()}
    return {
        "tool_count": len(tools),
        "json_bytes": len(serialized.encode("utf-8")),
        "tokens": tokens or {"chars_div4_proxy": len(serialized) // 4},
        "tools": [
            {
                "name": tool.get("name"),
                "bytes": len(_serialized_tools([tool]).encode("utf-8")),
                "tokens_cl100k": (
                    len(encoders["cl100k_base"].encode(_serialized_tools([tool])))
                    if "cl100k_base" in encoders
                    else None
                ),
            }
            for tool in tools
        ],
    }


class StdioMCP:
    """Minimal raw MCP stdio client (no mcp package dependency)."""

    def __init__(self, cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env or _env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self._messages: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._next_id = 0

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                self._messages.put(json.loads(line))
            except ValueError:
                continue
        self._messages.put(None)

    def _send(self, message: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def request(
        self, method: str, params: dict[str, Any] | None = None, timeout: float = 120.0,
    ) -> dict[str, Any]:
        self._next_id += 1
        msg_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            item = self._messages.get(timeout=max(0.1, deadline - time.monotonic()))
            if item is None:
                raise RuntimeError("MCP server closed stdout")
            if item.get("id") == msg_id:
                if "error" in item:
                    raise RuntimeError(f"MCP error: {item['error']}")
                return item.get("result", {})
        raise TimeoutError(f"MCP request timed out: {method}")

    def initialize(self, name: str) -> dict[str, Any]:
        result = self.request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": name, "version": "1"},
            },
        )
        self.notify("notifications/initialized", {})
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        return list(self.request("tools/list", {}).get("tools", []))

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float = 120.0) -> tuple[str, float]:
        started = time.perf_counter()
        result = self.request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        content = result.get("content", [])
        text = "".join(
            str(item.get("text", "")) for item in content if isinstance(item, dict)
        )
        if result.get("isError"):
            raise RuntimeError(f"tool error: {text[:300]}")
        return text, elapsed_ms

    def close(self) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)


def _colmena_server_cmd(full: bool = False) -> list[str]:
    cmd = [sys.executable, "-P", "-m", "app.mcp_server_full"]
    if full:
        return cmd + ["--full"]
    return cmd


def _competitor_cmd(binary: str | None) -> list[str]:
    if binary:
        return [binary]
    found = shutil.which("code-graph-mcp")
    if found:
        return [found]
    return ["npx", "-y", f"@sdsrs/code-graph@{COMPETITOR_VERSION}"]


def _competitor_version(cmd: list[str], cwd: Path) -> str:
    rc, out, _err, _ = _run(cmd + ["--version"], cwd, timeout=60)
    return out.strip().splitlines()[-1].strip() if rc == 0 and out.strip() else "unknown"


def _index_competitor(
    cmd: list[str], snapshot: Path, repeats: int = 3,
) -> tuple[dict[str, Any], float]:
    runs: list[float] = []
    payload: dict[str, Any] = {}
    for _ in range(repeats):
        cg_dir = snapshot / ".code-graph"
        if cg_dir.exists():
            shutil.rmtree(cg_dir, ignore_errors=True)
        rc, out, err, wall_ms = _run(cmd + ["incremental-index", "--json"], snapshot, timeout=300)
        if rc != 0:
            raise RuntimeError(f"competitor index failed rc={rc}: {err[:300]}")
        lines = [line for line in out.splitlines() if line.strip().startswith("{")]
        if not lines:
            raise RuntimeError(f"competitor index returned no JSON: {out[:300]}")
        payload = json.loads(lines[-1])
        runs.append(wall_ms)
    db_path = snapshot / ".code-graph" / "index.db"
    db_size = db_path.stat().st_size if db_path.is_file() else 0
    return {
        "wall_ms_runs": [round(v, 2) for v in runs],
        "wall_ms_median": round(statistics.median(runs), 2),
        "reported_elapsed_ms": payload.get("elapsed_ms"),
        "files_indexed": payload.get("files_indexed"),
        "nodes_created": payload.get("nodes_created"),
        "edges_created": payload.get("edges_created"),
        "parse_errors": payload.get("files_with_parse_errors"),
        "db_bytes": db_size,
        "db_mb": round(db_size / (1024 * 1024), 3),
    }, statistics.median(runs)


def _index_colmena(
    snapshot: Path, work_dir: Path, repeats: int = 2,
) -> tuple[dict[str, Any], Any]:
    build_runs: list[float] = []
    graph: Any = None
    for _ in range(repeats):
        started = time.perf_counter()
        graph = build_ontology(str(snapshot))
        build_runs.append((time.perf_counter() - started) * 1000.0)
    assert graph is not None
    snapshot_file = work_dir / "colmena.graph.snapshot.json.gz"
    snapshot_payload = export_snapshot(graph, repo_dir=snapshot)
    write_snapshot(snapshot_payload, snapshot_file)

    cli_runs: list[float] = []
    cli_payload: dict[str, Any] = {}
    for _ in range(repeats):
        rc, out, err, wall_ms = _run(
            [
                sys.executable, "-P", "-m", "scripts.colmena_cli",
                "snapshot", "create", "--path", str(snapshot),
                "--out", str(snapshot_file), "--json",
            ],
            ROOT,
            timeout=300,
        )
        if rc != 0:
            raise RuntimeError(f"colmena snapshot create failed rc={rc}: {err[:300]}")
        cli_payload = json.loads(out)
        cli_runs.append(wall_ms)
    stats = count_graph(graph)
    return {
        "source_files": len(find_all_source_files(str(snapshot))),
        "graph_stats": stats,
        "inprocess_build_ms_runs": [round(v, 2) for v in build_runs],
        "inprocess_build_ms_median": round(statistics.median(build_runs), 2),
        "cli_snapshot_ms_runs": [round(v, 2) for v in cli_runs],
        "cli_snapshot_ms_median": round(statistics.median(cli_runs), 2),
        "snapshot_bytes": snapshot_file.stat().st_size,
        "snapshot_kb": round(snapshot_file.stat().st_size / 1024, 1),
        "snapshot_stats": cli_payload.get("stats"),
    }, graph


def _pick_symbols(graph: Any, limit: int = 3) -> list[dict[str, Any]]:
    name_nodes: dict[str, list[str]] = {}
    for nid, node in graph.nodes.items():
        if node.get("type") != "function":
            continue
        name = str(node.get("name", ""))
        name_nodes.setdefault(name, []).append(str(nid))
    incoming: Counter[str] = Counter()
    for edge in graph.edges:
        if edge.get("type") == "calls":
            incoming[str(edge.get("to", ""))] += 1
    candidates: list[tuple[int, str, str]] = []
    for name, nids in name_nodes.items():
        if len(nids) != 1 or len(name) < 6 or name.startswith("_"):
            continue
        node = graph.nodes.get(nids[0], {})
        file_name = str(node.get("file", "")).replace("\\", "/")
        lower_file = file_name.lower()
        if not file_name or _is_test_file(file_name):
            continue
        if any(token in lower_file for token in ("test", "example", "bench", "docs/")):
            continue
        count = incoming.get(nids[0], 0)
        if count >= 1:
            candidates.append((count, name, file_name))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    return [
        {"symbol": name, "file": file_name, "colmena_incoming_edges": count}
        for count, name, file_name in candidates[:limit]
    ]


def _measure_schemas(
    snapshot: Path, competitor_cmd: list[str], encoders: dict[str, Any],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for profile, full in (("curated", False), ("full", True)):
        env = _env({
            "COLMENA_TARGET_REPO": str(snapshot),
            "COLMENA_MCP_FULL": "1" if full else "",
        })
        if not full:
            env.pop("COLMENA_MCP_FULL", None)
        client = StdioMCP(_colmena_server_cmd(full), snapshot, env=env)
        try:
            client.initialize("colmena-bench")
            out[f"colmena_{profile}"] = _schema_metrics(client.list_tools(), encoders)
        finally:
            client.close()
    client = StdioMCP(competitor_cmd + ["serve"], snapshot)
    try:
        client.initialize("competitor-bench")
        out["code_graph_mcp"] = _schema_metrics(client.list_tools(), encoders)
    finally:
        client.close()
    return out


def _normalize_caller_set(items: list[dict[str, Any]], file_key: str) -> set[tuple[str, str]]:
    callers: set[tuple[str, str]] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", ""))
        file_name = str(item.get(file_key, "")).replace("\\", "/")
        if not name:
            continue
        if file_name and _is_test_file(file_name):
            continue
        callers.add((name, file_name))
    return callers


def _competitor_caller_sets(data: dict[str, Any]) -> tuple[set[tuple[str, str]], bool, bool]:
    """Parse competitor get_call_graph callers (list or rollup object).

    Returns (direct_callers, used_rollup, sample_truncated). Rollup names are
    sampled per file by the competitor; truncated rollups make overlap a lower
    bound and are excluded from aggregate Jaccard.
    """
    raw = data.get("callers")
    entries: list[dict[str, Any]] = []
    used_rollup = False
    truncated = False
    if isinstance(raw, list):
        entries = [item for item in raw if isinstance(item, dict)]
    elif isinstance(raw, dict):
        used_rollup = True
        for rollup in raw.get("rollups", []):
            if not isinstance(rollup, dict):
                continue
            if int(rollup.get("min_depth", 1) or 1) > 1:
                continue
            file_name = str(rollup.get("file", ""))
            for name in rollup.get("names", []) or []:
                entries.append({"name": name, "file_path": file_name, "depth": 1})
            if rollup.get("sample_truncated"):
                truncated = True
        for name in raw.get("names", []) or [] if isinstance(raw.get("names"), list) else []:
            entries.append({"name": name, "file_path": str(raw.get("file", "")), "depth": 1})
    direct = [
        item for item in entries
        if int(item.get("depth", 1) or 1) == 1
    ]
    return _normalize_caller_set(direct, "file_path"), used_rollup, truncated


def _measure_impact_queries(
    snapshot: Path,
    graph: Any,
    competitor_cmd: list[str],
    encoders: dict[str, Any],
    repeats: int = 5,
    symbols_limit: int = 3,
) -> dict[str, Any]:
    symbols = _pick_symbols(graph, limit=symbols_limit)
    if not symbols:
        return {"symbols": [], "note": "no non-test unique symbols with callers found"}
    enc = encoders.get("cl100k_base")
    results: list[dict[str, Any]] = []

    colmena_env = _env({"COLMENA_TARGET_REPO": str(snapshot)})
    colmena_env.pop("COLMENA_MCP_FULL", None)
    colmena = StdioMCP(_colmena_server_cmd(False), snapshot, env=colmena_env)
    competitor = StdioMCP(competitor_cmd + ["serve"], snapshot)
    try:
        colmena.initialize("colmena-bench")
        competitor.initialize("competitor-bench")
        colmena.call_tool("get_code_stats", {}, timeout=300)  # warm ontology
        competitor.call_tool("project_map", {}, timeout=120)  # warm server
        for symbol_info in symbols:
            symbol = symbol_info["symbol"]
            try:
                colmena_texts: list[str] = []
                colmena_latencies: list[float] = []
                for _ in range(repeats):
                    text, ms = colmena.call_tool(
                        "impact_analysis", {"symbol": symbol, "max_depth": 2}
                    )
                    colmena_texts.append(text)
                    colmena_latencies.append(ms)
                colmena_data = json.loads(colmena_texts[-1])
                colmena_direct = colmena_data.get("l1_direct", {}).get("callers", [])
                colmena_set = _normalize_caller_set(colmena_direct, "file")
                colmena_count = int(colmena_data.get("l1_direct", {}).get("callers_count", 0))
            except Exception as exc:
                results.append({"symbol": symbol, "error_colmena": str(exc)[:200]})
                continue
            try:
                competitor_texts: list[str] = []
                competitor_latencies: list[float] = []
                for _ in range(repeats):
                    text, ms = competitor.call_tool(
                        "get_call_graph",
                        {
                            "symbol_name": symbol,
                            "direction": "callers",
                            "depth": 2,
                            "include_tests": False,
                        },
                    )
                    competitor_texts.append(text)
                    competitor_latencies.append(ms)
                competitor_data = json.loads(competitor_texts[-1])
                if isinstance(competitor_data, dict) and competitor_data.get("error"):
                    raise RuntimeError(str(competitor_data["error"])[:200])
                competitor_set, used_rollup, sample_truncated = _competitor_caller_sets(
                    competitor_data
                )
                competitor_count = len(competitor_set)
            except Exception as exc:
                results.append({"symbol": symbol, "error_competitor": str(exc)[:200]})
                continue
            union = colmena_set | competitor_set
            intersection = colmena_set & competitor_set
            jaccard = round(len(intersection) / len(union), 4) if union else None
            comparable = not sample_truncated
            colmena_text = colmena_texts[-1]
            competitor_text = competitor_texts[-1]
            results.append(
                {
                    **symbol_info,
                    "colmena_median_ms": round(statistics.median(colmena_latencies), 2),
                    "competitor_median_ms": round(statistics.median(competitor_latencies), 2),
                    "colmena_output_bytes": len(colmena_text.encode("utf-8")),
                    "competitor_output_bytes": len(competitor_text.encode("utf-8")),
                    "colmena_output_tokens": len(enc.encode(colmena_text)) if enc else None,
                    "competitor_output_tokens": len(enc.encode(competitor_text)) if enc else None,
                    "colmena_direct_callers_reported": colmena_count,
                    "competitor_direct_callers_reported": competitor_count,
                    "colmena_direct_returned": len(colmena_set),
                    "competitor_direct_returned": len(competitor_set),
                    "competitor_callers_rollup": used_rollup,
                    "competitor_rollup_sample_truncated": sample_truncated,
                    "direct_caller_overlap_count": len(intersection),
                    "direct_caller_jaccard_sampled": jaccard,
                    "overlap_comparable": comparable,
                }
            )
    finally:
        colmena.close()
        competitor.close()
    valid = [
        item for item in results
        if item.get("overlap_comparable") and item.get("direct_caller_jaccard_sampled") is not None
    ]
    overlap_values = [float(item["direct_caller_jaccard_sampled"]) for item in valid]
    return {
        "repeats": repeats,
        "symbols": results,
        "aggregate": {
            "evaluated_pairs": len(results),
            "comparable_overlap_pairs": len(valid),
            "comparable_mean_jaccard": round(sum(overlap_values) / len(overlap_values), 4) if overlap_values else None,
            "mean_colmena_ms": (
                round(statistics.mean([float(i["colmena_median_ms"]) for i in results if "colmena_median_ms" in i]), 2)
                if any("colmena_median_ms" in i for i in results) else None
            ),
            "mean_competitor_ms": (
                round(statistics.mean([float(i["competitor_median_ms"]) for i in results if "competitor_median_ms" in i]), 2)
                if any("competitor_median_ms" in i for i in results) else None
            ),
        },
        "note": "Direct-caller sets filtered to non-test files; competitor rollups sample names per file and truncated rollups are excluded from comparable overlap. Sample is top unique functions by Colmena incoming edges, not ground truth.",
    }


def _list_source_commits(repo: Path, max_commits: int, scan: int = 500) -> list[dict[str, Any]]:
    out = _git(
        repo,
        "log", f"-n{scan}", "--name-only", "--pretty=format:__COMMIT__%H %P",
    )
    commits: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("__COMMIT__"):
            if current is not None:
                commits.append(current)
            parts = stripped[10:].split()
            sha = parts[0] if parts else ""
            parent = parts[1] if len(parts) > 1 else ""
            current = {"sha": sha, "parent": parent, "files": []}
        elif stripped and current is not None and is_source_file(os.path.basename(stripped)):
            current["files"].append(stripped.replace("\\", "/"))
    if current is not None:
        commits.append(current)
    selected: list[dict[str, Any]] = []
    for commit in commits:
        if not commit["sha"] or not commit["parent"]:
            continue
        files = sorted(set(commit["files"]))
        changed_source = [f for f in files if not _is_test_file(f)]
        changed_tests = [f for f in files if _is_test_file(f)]
        if not changed_source or not changed_tests or len(changed_source) > 10 or len(files) > 20:
            continue
        selected.append(
            {
                "sha": commit["sha"],
                "parent": commit["parent"],
                "changed_source": changed_source,
                "changed_tests": changed_tests,
            }
        )
        if len(selected) >= max_commits:
            break
    return selected


def _extract_snapshot(repo: Path, revision: str, dest: Path) -> bool:
    try:
        archive = subprocess.check_output(
            ["git", "-C", str(repo), "archive", "--format=tar", revision],
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=BytesIO(archive)) as tar:
        for member in tar.getmembers():
            parts = Path(member.name).parts
            if member.name.startswith("/") or ".." in parts:
                continue
            try:
                tar.extract(member, dest, filter="data")
            except TypeError:
                tar.extract(member, dest)
    return True


def _measure_test_selection(
    repo: Path,
    name: str,
    competitor_cmd: list[str],
    max_commits: int,
    temp_root: Path,
) -> dict[str, Any]:
    commits = _list_source_commits(repo, max_commits)
    records: list[dict[str, Any]] = []
    for index, commit in enumerate(commits):
        snapshot = temp_root / f"commit_{name}_{index}"
        if snapshot.exists():
            shutil.rmtree(snapshot, ignore_errors=True)
        if not _extract_snapshot(repo, commit["parent"], snapshot):
            records.append({"sha": commit["sha"][:12], "skipped": "snapshot_extract_failed"})
            continue
        _git(snapshot, "init", "-q")
        try:
            graph = build_ontology(str(snapshot))
            colmena = select_tests_for_changes(
                graph, commit["changed_source"], max_depth=2
            )
            colmena_selected = sorted({
                str(item.get("test_file", "")).replace("\\", "/")
                for item in colmena.get("selected_tests", [])
                if isinstance(item, dict)
            })
            rc, out, err, _ = _run(
                competitor_cmd + ["incremental-index", "--json"], snapshot, timeout=180
            )
            if rc != 0:
                records.append({"sha": commit["sha"][:12], "error_competitor_index": err[:200]})
                continue
            rc, out, err, _ = _run(
                competitor_cmd + ["affected", *commit["changed_source"], "--json"],
                snapshot,
                timeout=120,
            )
            if rc != 0:
                records.append({"sha": commit["sha"][:12], "error_competitor_affected": err[:200]})
                continue
            lines = [line for line in out.splitlines() if line.strip().startswith("{")]
            affected = json.loads(lines[-1]) if lines else {}
            competitor_selected = sorted({
                str(item).replace("\\", "/")
                for item in affected.get("tests", [])
                if isinstance(item, str)
            })
            gold = set(commit["changed_tests"])
            colmena_hits = len(gold & set(colmena_selected))
            competitor_hits = len(gold & set(competitor_selected))
            total_tests = int(colmena.get("total_test_files", 0) or 0)
            records.append(
                {
                    "sha": commit["sha"][:12],
                    "changed_source": len(commit["changed_source"]),
                    "changed_tests": len(gold),
                    "total_test_files": total_tests,
                    "colmena_selected": len(colmena_selected),
                    "competitor_selected": len(competitor_selected),
                    "colmena_changed_test_recall": round(colmena_hits / len(gold), 4),
                    "competitor_changed_test_recall": round(competitor_hits / len(gold), 4),
                    "colmena_hit": colmena_hits > 0,
                    "competitor_hit": competitor_hits > 0,
                    "colmena_reduction_pct": (
                        round((1 - len(colmena_selected) / total_tests) * 100, 1)
                        if total_tests else None
                    ),
                    "competitor_reduction_pct_vs_colmena_total": (
                        round((1 - len(competitor_selected) / total_tests) * 100, 1)
                        if total_tests else None
                    ),
                }
            )
        finally:
            shutil.rmtree(snapshot, ignore_errors=True)
    valid = [r for r in records if "colmena_hit" in r]
    return {
        "commits": records,
        "aggregate": {
            "evaluated_commits": len(valid),
            "colmena_changed_test_recall_mean": (
                round(statistics.mean([r["colmena_changed_test_recall"] for r in valid]), 4)
                if valid else None
            ),
            "competitor_changed_test_recall_mean": (
                round(statistics.mean([r["competitor_changed_test_recall"] for r in valid]), 4)
                if valid else None
            ),
            "colmena_any_hit_rate": (
                round(sum(1 for r in valid if r["colmena_hit"]) / len(valid), 4) if valid else None
            ),
            "competitor_any_hit_rate": (
                round(sum(1 for r in valid if r["competitor_hit"]) / len(valid), 4) if valid else None
            ),
            "colmena_mean_selected": (
                round(statistics.mean([r["colmena_selected"] for r in valid]), 2) if valid else None
            ),
            "competitor_mean_selected": (
                round(statistics.mean([r["competitor_selected"] for r in valid]), 2) if valid else None
            ),
        },
    }


def _benchmark_repo(
    name: str,
    repo: Path,
    competitor_cmd: list[str],
    encoders: dict[str, Any],
    temp_root: Path,
    test_commits: int,
    symbol_limit: int,
) -> dict[str, Any]:
    work_dir = temp_root / f"work_{name}"
    work_dir.mkdir(parents=True, exist_ok=True)
    snapshot = work_dir / "snapshot"
    copy_code_tree(repo, snapshot)
    _git(snapshot, "init", "-q")
    try:
        colmena_index, graph = _index_colmena(snapshot, work_dir)
        competitor_index, _ = _index_competitor(competitor_cmd, snapshot)
        schemas = _measure_schemas(snapshot, competitor_cmd, encoders)
        impact = _measure_impact_queries(
            snapshot, graph, competitor_cmd, encoders, symbols_limit=symbol_limit
        )
    finally:
        pass
    test_selection = _measure_test_selection(
        repo, name, competitor_cmd, test_commits, temp_root
    ) if test_commits > 0 else {"commits": [], "aggregate": {}}
    head = _git(repo, "rev-parse", "--short", "HEAD", check=False).strip()
    return {
        "head": head,
        "indexing": {"colmena": colmena_index, "code_graph_mcp": competitor_index},
        "mcp_tool_schemas": schemas,
        "impact_query_sample": impact,
        "test_selection": test_selection,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", action="append", default=[], metavar="NAME=PATH")
    parser.add_argument("--code-graph-bin", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--test-commits", type=int, default=3)
    parser.add_argument("--symbols", type=int, default=3)
    args = parser.parse_args()
    repos: list[tuple[str, Path]] = []
    for spec in args.repo:
        if "=" not in spec:
            raise SystemExit(f"--repo must be NAME=PATH, got {spec!r}")
        name, raw_path = spec.split("=", 1)
        path = Path(raw_path).expanduser().resolve()
        if not path.is_dir():
            raise SystemExit(f"repo path not found: {path}")
        repos.append((name, path))
    if not repos:
        raise SystemExit("at least one --repo NAME=PATH is required")

    competitor_cmd = _competitor_cmd(args.code_graph_bin)
    encoders = _tokenizers()
    report: dict[str, Any] = {
        "schema": "colmena.benchmark.code_graph_mcp.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "competitor_version": _competitor_version(competitor_cmd, ROOT),
            "tokenizers": sorted(encoders),
            "colmena_version": __import__("app.mcp_server_full", fromlist=["__version__"]).__version__,
        },
        "methodology": {
            "snapshots": "copy_code_tree excludes .git/.colmena/data/node_modules; snapshots get a fresh git init anchor so competitor indexes them.",
            "colmena_build": "median of 2 fresh in-process build_ontology calls; CLI snapshot create also measured (includes Python startup + gzip snapshot write).",
            "competitor_index": "median of 3 cold incremental-index --json calls after deleting .code-graph.",
            "impact_sample": "top unique non-test functions by Colmena incoming call edges; 5 MCP calls each; medians; direct-caller sets exclude test files.",
            "test_selection": "real commits touching source + tests (latest qualifying, max 10 changed source files); parent snapshot; static selection only.",
            "caveats": "Small samples, heuristic call graphs in both tools, different language parity; not a statistical benchmark.",
        },
        "repos": {},
    }
    temp_root = Path(tempfile.mkdtemp(prefix="colmena_h2h_"))
    try:
        for name, path in repos:
            print(f"[bench] {name} ...", file=sys.stderr, flush=True)
            report["repos"][name] = _benchmark_repo(
                name, path, competitor_cmd, encoders, temp_root,
                max(0, args.test_commits), max(1, args.symbols),
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    text = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
