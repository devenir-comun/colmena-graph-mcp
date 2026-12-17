"""Lightweight tests for benchmark helper scripts (no external tools required)."""
from __future__ import annotations

import pytest

from scripts import benchmark_e2e as bench
from scripts import benchmark_gitnexus as gitnexus
from scripts import benchmark_repomap as repomap
from scripts import benchmark_testmon as testmon


def test_metrics_for_ranking_reports_precision_recall_at_top_k():
    metrics = bench._metrics_for_ranking(
        {"seed.py": ["a.py", "b.py", "c.py"]},
        {"a.py", "d.py", "seed.py"},
        "seed.py",
        top_k=3,
    )
    assert metrics["recall_at_k"] == pytest.approx(1 / 2)
    assert metrics["precision_at_k"] == pytest.approx(1 / 3)
    assert metrics["mrr"] == pytest.approx(1.0)
    summary = bench._summarize_metrics(
        {
            "seeds": 1,
            "mrr": [metrics["mrr"]],
            "recall": [metrics["recall_at_k"]],
            "precision": [metrics["precision_at_k"]],
            "tp": metrics["tp"],
            "fp": metrics["fp"],
            "fn": metrics["fn"],
        },
        top_k=3,
    )
    assert summary["recall_at_3"] == pytest.approx(0.5)
    assert summary["precision_at_3"] == 0.3333


def test_gitnexus_parsers_handle_prefixed_json_and_markdown_tables():
    assert gitnexus._parse_json_output('log line\n{"row_count": 2}\n') == {"row_count": 2}
    rows = gitnexus._markdown_table_rows(
        "| t | c |\n| --- | --- |\n| IMPORTS | 3 |\n| CALLS | 7 |\n"
    )
    assert rows == [["IMPORTS", "3"], ["CALLS", "7"]]


def test_repomap_blocks_and_tokens_are_parsed_per_file():
    text = (
        "src\\pkg\\a.py:\n"
        "│def alpha():\n"
        "│    return 1\n\n"
        "src/pkg/b.py:\n"
        "│class Beta:\n"
        "│    pass\n"
    )
    blocks = repomap._repomap_file_blocks(text)
    assert "src/pkg/a.py" in blocks
    assert "src/pkg/b.py" in blocks
    assert "alpha" in blocks["src/pkg/a.py"]
    assert repomap._rough_tokens("abcd" * 10) == 10


def test_testmon_pytest_line_regex_matches_test_ids():
    lines = [
        "tests/test_a.py::test_one PASSED",
        "tests/test_b.py::TestX::test_two FAILED",
        "short test summary info",
    ]
    matches = [testmon._TEST_LINE_RE.match(line) for line in lines]
    assert [m.group(1) if m else None for m in matches] == [
        "tests/test_a.py::test_one",
        "tests/test_b.py::TestX::test_two",
        None,
    ]
