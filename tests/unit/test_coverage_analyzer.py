"""Tests for CoverageAnalyzer — parse coverage output, no subprocess."""

import sys



sys.path.insert(0, '.')
import pytest
from unittest.mock import AsyncMock, patch


SAMPLE_COV_OUTPUT = """
Name                            Stmts   Miss  Cover
---------------------------------------------------
app/foo.py                         10      2    80%
infra/bar.py                      100     50    50%
core/baz.py                        50     10    80%
---------------------------------------------------
TOTAL                             160     62    61%
"""


class TestFileCoverage:
    def test_import(self):
        from infra.engineering.coverage_analyzer import FileCoverage, CoverageReport, CoverageAnalyzer
        assert FileCoverage is not None
        assert CoverageReport is not None
        assert CoverageAnalyzer is not None


class TestParseCoverage:
    @pytest.fixture
    def analyzer(self):
        from infra.engineering.coverage_analyzer import CoverageAnalyzer
        return CoverageAnalyzer(threshold=60.0)

    def test_parse_output(self, analyzer):
        report = analyzer._parse_coverage_output(SAMPLE_COV_OUTPUT, ["app/", "infra/", "core/"])
        assert len(report.files) == 4
        assert len(report.low_coverage_files) > 0

    def test_parse_empty(self, analyzer):
        report = analyzer._parse_coverage_output("", ["app/"])
        assert report.total_coverage == 0.0

    def test_parse_no_table(self, analyzer):
        report = analyzer._parse_coverage_output("No coverage data", ["app/"])
        assert report.total_coverage == 0.0

    def test_parse_total_calculation(self, analyzer):
        report = analyzer._parse_coverage_output(SAMPLE_COV_OUTPUT, ["app/"])
        assert 60 <= report.total_coverage <= 62

    def test_parse_low_coverage(self, analyzer):
        report = analyzer._parse_coverage_output(SAMPLE_COV_OUTPUT, ["app/"])
        low_files = [f for f in report.files if f.coverage_pct < analyzer._threshold]
        assert len(low_files) >= 1


class TestAnalyze:
    @pytest.mark.asyncio
    async def test_analyze_subprocess_fails(self):
        from infra.engineering.coverage_analyzer import CoverageAnalyzer
        a = CoverageAnalyzer()
        with patch("asyncio.create_subprocess_exec") as mock_sub:
            mock_proc = AsyncMock()
            mock_proc.communicate = AsyncMock(return_value=(b"", b"error"))
            mock_sub.return_value = mock_proc
            report = await a.analyze(["tests/"])
            assert report.total_coverage == 0.0
            assert mock_sub.call_args.args[0] == sys.executable
