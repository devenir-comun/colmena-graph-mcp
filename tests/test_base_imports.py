"""Verify the product modules import cleanly when optional dependencies are absent."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_import_check_passes_without_optional_dependencies():
    repo_root = Path(__file__).resolve().parents[1]
    code = (
        "import runpy, sys\n"
        "for name in ('real_ladybug', 'duckdb', 'tree_sitter', 'psutil'):\n"
        "    sys.modules[name] = None\n"
        "runpy.run_path('scripts/ci_import_check.py', run_name='__main__')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
