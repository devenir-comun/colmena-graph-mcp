"""Engineering Harness — test runner and coverage analysis.

Public API:
    TestRunner — run pytest suites, return structured results
    CoverageAnalyzer — run coverage, identify untested code
"""

from infra.engineering.test_runner import TestRunner as TestRunner, TestResult as TestResult
from infra.engineering.coverage_analyzer import (
    CoverageAnalyzer as CoverageAnalyzer,
    CoverageReport as CoverageReport,
    FileCoverage as FileCoverage,
)

__all__ = [
    "TestRunner",
    "TestResult",
    "CoverageAnalyzer",
    "CoverageReport",
    "FileCoverage",
]
