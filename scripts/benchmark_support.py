"""Shared helpers for offline reproducibility and system benchmarks.

Everything here is intentionally $0 LLM and deterministic:

- Exact percentile statistics (nearest-rank) instead of averages only.
- Cross-platform process RSS sampling with `psutil`.
- Subprocess execution with wall-clock, peak RSS and prefixed JSON extraction.
- Deterministic repository snapshots that never touch the working tree.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

try:  # psutil is optional for lightweight installs; only benchmark process sampling needs it.
    import psutil
except ImportError:  # pragma: no cover - exercised only without the optional extra
    psutil = None  # type: ignore[assignment]


def percentile_ms(samples: list[float] | tuple[float, ...], percent: float) -> float:
    """Return a nearest-rank percentile for latencies expressed in milliseconds."""
    if not samples:
        return 0.0
    ordered = sorted(samples)
    rank = int((float(percent) / 100.0) * len(ordered) + 0.999999)
    index = max(0, min(len(ordered) - 1, rank - 1))
    return round(float(ordered[index]), 3)


def timing_stats(samples_ms: list[float] | tuple[float, ...]) -> dict[str, Any]:
    """Return a compact latency summary with explicit sample count and p99."""
    values = [float(v) for v in samples_ms]
    return {
        "samples": len(values),
        "min_ms": round(min(values), 3) if values else 0.0,
        "p50_ms": percentile_ms(values, 50.0),
        "p95_ms": percentile_ms(values, 95.0),
        "p99_ms": percentile_ms(values, 99.0),
        "max_ms": round(max(values), 3) if values else 0.0,
        "mean_ms": round(sum(values) / len(values), 3) if values else 0.0,
    }


class ProcessMemorySampler:
    """Poll a child process RSS until it exits.

    Windows does not expose `ru_maxrss`, and `pmem.peak_rss` is not portable to
    every platform, so the benchmark samples `rss` while the process runs.
    """

    def __init__(self, pid: int, interval_s: float = 0.02) -> None:
        self._process = psutil.Process(pid)  # type: ignore[union-attr]
        self._interval_s = max(0.0005, float(interval_s))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._peak_bytes = 0

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                rss = int(self._process.memory_info().rss)
            except (ProcessLookupError, OSError):
                return
            self._peak_bytes = max(self._peak_bytes, rss)
            self._stop_event.wait(self._interval_s)

    def stop(self) -> int:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        return self._peak_bytes


class ProcessRunResult:
    """Return type kept simple and JSON friendly."""

    def __init__(
        self,
        *,
        command: list[str],
        returncode: int,
        wall_ms: float,
        rss_peak_bytes: int,
        output: str,
        payload: dict[str, Any] | None,
    ) -> None:
        self.command = command
        self.returncode = returncode
        self.wall_ms = wall_ms
        self.rss_peak_bytes = rss_peak_bytes
        self.output = output
        self.payload = payload

    def as_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "returncode": self.returncode,
            "wall_ms": round(self.wall_ms, 3),
            "rss_peak_bytes": self.rss_peak_bytes,
            "rss_peak_mb": round(self.rss_peak_bytes / (1024 * 1024), 3),
            "output_tail": "\n".join(self.output.strip().splitlines()[-20:]),
            "payload": self.payload,
        }


def run_command_and_measure(
    command: list[str],
    cwd: Path,
    timeout_s: float | None = None,
    env: dict[str, str] | None = None,
    json_prefix: str = "BENCH_JSON ",
) -> ProcessRunResult:
    """Run a command, sample peak RSS and extract a prefixed JSON payload.

    The child must emit exactly `json_prefix + json.dumps(payload)` to allow
    logs to coexist with machine-readable output.
    """
    if psutil is None:
        raise RuntimeError("psutil is required for benchmark process sampling; install .[bench]")
    started = time.perf_counter()
    proc = psutil.Popen(
        command,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    sampler = ProcessMemorySampler(proc.pid)
    sampler.start()
    timeout: subprocess.TimeoutExpired | None = None
    stdout = ""
    try:
        stdout, _ = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timeout = subprocess.TimeoutExpired(command, timeout_s)
        proc.kill()
        stdout, _ = proc.communicate()
    finally:
        rss_peak_bytes = sampler.stop()
    wall_ms = (time.perf_counter() - started) * 1000.0

    if timeout is not None:
        raise RuntimeError(f"command timed out after {timeout_s}s: {' '.join(command)}") from timeout

    payload = extract_prefixed_json(stdout, prefix=json_prefix)
    result = ProcessRunResult(
        command=command,
        returncode=int(proc.returncode),
        wall_ms=wall_ms,
        rss_peak_bytes=rss_peak_bytes,
        output=stdout,
        payload=payload,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed rc={proc.returncode}: {' '.join(command)}\n{result.as_dict()['output_tail']}"
        )
    return result


def extract_prefixed_json(output: str, *, prefix: str = "BENCH_JSON ") -> dict[str, Any] | None:
    """Extract the last `prefix + JSON` line from a subprocess output."""
    for line in reversed((output or "").splitlines()):
        line = line.strip()
        if line.startswith(prefix):
            return json.loads(line[len(prefix) :])
    return None


_COPY_IGNORE = shutil.ignore_patterns(
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "*.pyc",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "htmlcov",
    ".coverage",
    ".coverage.*",
    "*.lbug",
    "*.lbug.wal",
    "*.lbus",
    "*.duckdb",
    "*.wal",
    "*.shadow",
    "data",
    "node_modules",
    "dist",
    "build",
)


def copy_code_tree(repo_dir: str | Path, dst_dir: str | Path) -> Path:
    """Copy a repository snapshot without version control or heavy artifacts."""
    src = Path(repo_dir).resolve()
    dst = Path(dst_dir).resolve()
    shutil.copytree(src, dst, ignore=_COPY_IGNORE, dirs_exist_ok=True)
    return dst


def deterministic_env(repo_dir: str | Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a deterministic subprocess environment for Python benchmarks."""
    env = dict(os.environ)
    repo_root = str(Path(repo_dir).resolve())
    env["PYTHONPATH"] = repo_root + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env.pop("COVERAGE_PROCESS_START", None)
    env.pop("PYTEST_CURRENT_TEST", None)
    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return env


def source_tree_sha256(repo_dir: str | Path) -> str:
    """Hash every Python source file by relative path and bytes, including untracked files."""
    from infra.code_intel.source_hash import source_tree_sha256 as _hash

    return _hash(repo_dir)


def git_metadata(repo_dir: str | Path) -> dict[str, Any]:
    """Return HEAD, dirty state, and a diff hash without mutating the repository."""
    try:
        commit = (
            subprocess.check_output(
                ["git", "-C", str(Path(repo_dir).resolve()), "rev-parse", "HEAD"],
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            .strip()
        )
        status = (
            subprocess.check_output(
                ["git", "-C", str(Path(repo_dir).resolve()), "status", "--porcelain"],
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            .strip()
        )
        diff = subprocess.check_output(
            ["git", "-C", str(Path(repo_dir).resolve()), "diff", "--binary", "--no-ext-diff", "--no-textconv", "HEAD"],
        )
        return {
            "git": True,
            "head": commit,
            "dirty": bool(status),
            "diff_sha256": hashlib.sha256(diff).hexdigest(),
        }
    except (subprocess.CalledProcessError, OSError):
        return {"git": False, "head": None, "dirty": None, "diff_sha256": None}


def environment_metadata() -> dict[str, Any]:
    """Return a compact environment fingerprint for benchmark artifacts."""
    packages = ("real_ladybug", "psutil", "pytest", "coverage", "tree-sitter", "pytest-xdist")
    versions: dict[str, str] = {}
    for package in packages:
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = "not-installed"
    uname = platform.uname()
    return {
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "python_implementation": platform.python_implementation(),
        "cpu_count": (psutil.cpu_count() if psutil is not None else None) or os.cpu_count() or 0,
        "processor": uname.processor,
        "machine": uname.machine,
        "dependency_versions": versions,
        "pid_parent": os.getpid(),
    }


def count_graph(graph: Any) -> dict[str, int]:
    """Return node/edge/loc counts from an `OntologyGraph` without importing it."""
    files = sum(1 for n in graph.nodes.values() if n.get("type") == "file")
    source_files = 0
    test_files = 0
    loc_total = 0
    source_loc = 0
    test_loc = 0
    for node in graph.nodes.values():
        if node.get("type") != "file":
            continue
        name = str(node.get("name", ""))
        loc = int(node.get("loc", 0) or 0)
        loc_total += loc
        if name.startswith("tests/"):
            test_files += 1
            test_loc += loc
        else:
            source_files += 1
            source_loc += loc
    return {
        "files": files,
        "source_files": source_files,
        "test_files": test_files,
        "nodes": int(graph.node_count),
        "edges": int(graph.edge_count),
        "loc": loc_total,
        "source_loc": source_loc,
        "test_loc": test_loc,
    }


def mb(bytes_value: int | float) -> float:
    """Return a value in MiB."""
    return round(float(bytes_value) / (1024 * 1024), 3)