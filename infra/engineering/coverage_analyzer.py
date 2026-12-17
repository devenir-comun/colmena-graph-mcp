"""Coverage analyzer — runs pytest-cov and identifies untested code."""

from __future__ import annotations
import asyncio
import os
import structlog
import sys
import time
from dataclasses import dataclass, field

log = structlog.get_logger()


@dataclass
class FileCoverage:
    file_path: str
    module: str = ""
    statements: int = 0
    missed: int = 0
    coverage_pct: float = 0.0
    uncovered_lines: list[int] = field(default_factory=list)


@dataclass
class CoverageReport:
    total_coverage: float = 0.0
    files: list[FileCoverage] = field(default_factory=list)
    low_coverage_files: list[FileCoverage] = field(default_factory=list)
    modules: dict[str, float] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)


class CoverageAnalyzer:
    def __init__(self, root_dir: str = ".", threshold: float = 80.0):
        self._root = os.path.abspath(root_dir)
        self._threshold = threshold

    async def analyze(self, paths: list[str] | None = None, source_dirs: list[str] | None = None) -> CoverageReport:
        """Run pytest-cov and return a structured coverage report."""
        if paths is None:
            paths = ["tests/"]
        if source_dirs is None:
            source_dirs = ["infra/", "app/", "core/", "scripts/"]

        cmd = [sys.executable, "-m", "pytest"]
        for sd in source_dirs:
            src = os.path.join(self._root, sd)
            if os.path.isdir(src):
                cmd.append(f"--cov={sd}")
        cmd.append("--cov-report=term-missing")
        cmd.extend(paths)

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=self._root, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=300)
            output = stdout.decode("utf-8", errors="replace")
        except Exception as e:
            log.error("coverage.error", error=str(e))
            return CoverageReport()

        report = self._parse_coverage_output(output, source_dirs)
        log.info("coverage.done", total=report.total_coverage, low=len(report.low_coverage_files))
        return report

    def _parse_coverage_output(self, output: str, source_dirs: list[str]) -> CoverageReport:
        report = CoverageReport()
        module_scores: dict[str, list[float]] = {}
        in_table = False
        for line in output.split("\n"):
            if "Stmts" in line and "Miss" in line and "Cover" in line:
                in_table = True
                continue
            if not in_table or not line.strip():
                if "TOTAL" in line:
                    in_table = False
                continue
            parts = line.split()
            if len(parts) >= 4:
                file_rel = parts[0].replace("\\", "/")
                try:
                    stmts = int(parts[1])
                    missed = int(parts[2])
                    cov_str = parts[3].rstrip("%")
                    cov = float(cov_str) if cov_str != "-" else 0.0
                except (ValueError, IndexError):
                    continue
                fc = FileCoverage(file_path=file_rel, module=file_rel.split("/")[0] if "/" in file_rel else "__root__",
                                  statements=stmts, missed=missed, coverage_pct=cov)
                report.files.append(fc)
                module_scores.setdefault(fc.module, []).append(cov)
                if cov < self._threshold:
                    report.low_coverage_files.append(fc)

        if report.files:
            total_stmts = sum(f.statements for f in report.files)
            total_missed = sum(f.missed for f in report.files)
            report.total_coverage = ((total_stmts - total_missed) / total_stmts * 100) if total_stmts > 0 else 0.0
            report.modules = {
                mod: round(sum(vals) / len(vals), 1) for mod, vals in module_scores.items()
            }
        return report
