"""Opt-in subprocess coverage hook for pytest child processes (e.g. MCP stdio E2E tests).

Activate by setting:
    COVERAGE_PROCESS_START=pyproject.toml
    PYTHONPATH=scripts/cov_subprocess;<repo_root>

Does nothing unless COVERAGE_PROCESS_START is explicitly set in the environment.
"""

from __future__ import annotations

import os

if os.environ.get("COVERAGE_PROCESS_START"):
    try:
        import coverage

        coverage.process_startup()
    except Exception:
        pass
