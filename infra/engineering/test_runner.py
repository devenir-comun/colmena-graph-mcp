"""Test orchestrator — runs pytest suites and captures structured results.

Results are returned in-memory (no colmena_cleaned persistence).
"""

from __future__ import annotations
import asyncio
import os
import re
import structlog
import sys
import time
from dataclasses import dataclass, field
from typing import Any

log = structlog.get_logger()


@dataclass
class TestResult:
    suite: str = ""
    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    errors: int = 0
    duration_ms: float = 0.0
    timestamp: float = field(default_factory=time.time)
    failures: list[dict] = field(default_factory=list)
    coverage_pct: float = 0.0
    exit_code: int = 0


class TestRunner:
    def __init__(self, root_dir: str = "."):
        self._root = os.path.abspath(root_dir)

    @staticmethod
    async def _kill(proc: Any) -> None:
        """Terminate a leftover subprocess so timeouts don't leave orphans."""
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.kill()
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        except (ProcessLookupError, asyncio.TimeoutError):
            pass

    async def run_suite(
        self,
        paths: list[str] | None = None,
        markers: str = "",
        timeout_s: int = 300,
        coverage: bool = True,
    ) -> TestResult:
        """Run pytest suite and return structured results with coverage."""
        if paths is None:
            paths = ["tests/"]

        cmd = [sys.executable, "-m", "pytest", "-v", "--tb=short"]
        if markers:
            cmd.extend(["-m", markers])
        if coverage:
            cov_paths = [p for p in paths if os.path.isdir(os.path.join(self._root, p))]
            cmd.extend([f"--cov={p}" for p in cov_paths])
            cmd.append("--cov-report=term-missing")
        cmd.extend(paths)

        log.info("test_runner.start", paths=paths, markers=markers or "none")
        t0 = time.time()

        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=self._root,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
            dt = (time.time() - t0) * 1000
            output = stdout.decode("utf-8", errors="replace")
        except asyncio.TimeoutError:
            await self._kill(proc)
            log.warning("test_runner.timeout", timeout_s=timeout_s)
            return TestResult(suite="/".join(paths), duration_ms=timeout_s * 1000, exit_code=-1)
        except Exception:
            await self._kill(proc)
            log.error("test_runner.failed", exc_info=True)
            return TestResult(suite="/".join(paths), exit_code=-1)

        result = self._parse_pytest_output(output, dt, proc.returncode or 0)
        if coverage:
            result.coverage_pct = self._parse_coverage(output)

        log.info("test_runner.done", suite=result.suite, total=result.total,
                 passed=result.passed, failed=result.failed, duration_ms=round(result.duration_ms, 1))
        return result

    def _parse_pytest_output(self, output: str, duration_ms: float, exit_code: int) -> TestResult:
        result = TestResult(suite=self._root, duration_ms=duration_ms, exit_code=exit_code)
        passed_m = re.search(r"(\d+)\s+passed", output)
        failed_m = re.search(r"(\d+)\s+failed", output)
        skipped_m = re.search(r"(\d+)\s+skipped", output)
        result.passed = int(passed_m.group(1)) if passed_m else 0
        result.failed = int(failed_m.group(1)) if failed_m else 0
        result.skipped = int(skipped_m.group(1)) if skipped_m else 0
        result.total = result.passed + result.failed + result.skipped
        result.errors = result.failed
        for fail_match in re.finditer(r"FAILED\s+(\S+)\s+-\s+(.+?)(?=\n|$)", output):
            result.failures.append({"test": fail_match.group(1), "error": fail_match.group(2).strip()})
        return result

    def _parse_coverage(self, output: str) -> float:
        match = re.search(r"TOTAL\s+\d+\s+\d+\s+(\d+)%", output)
        return float(match.group(1)) if match else 0.0

    async def run_and_report(self, paths: list[str] | None = None) -> dict:
        """Run tests and return report dict with status/summary/trend."""
        result = await self.run_suite(paths)
        return {
            "status": "passed" if result.exit_code == 0 else "failed",
            "summary": {
                "total": result.total,
                "passed": result.passed,
                "failed": result.failed,
                "skipped": result.skipped,
                "duration_ms": round(result.duration_ms, 1),
                "coverage_pct": result.coverage_pct,
            },
            "failures": result.failures[:10],
            "exit_code": result.exit_code,
        }
