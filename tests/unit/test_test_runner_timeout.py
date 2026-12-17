"""TestRunner must kill the subprocess on timeout (no orphans)."""

from __future__ import annotations

import asyncio
import sys

from infra.engineering.test_runner import TestRunner as Runner


class _FakeProc:
    def __init__(self) -> None:
        self.returncode = None
        self.killed = False

    async def communicate(self):
        await asyncio.sleep(60)

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    async def wait(self) -> int:
        return self.returncode


def test_run_suite_kills_process_on_timeout(monkeypatch, tmp_path):
    proc = _FakeProc()
    seen_args: list[tuple] = []

    async def fake_exec(*args, **kwargs):
        seen_args.append(args)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    result = asyncio.run(Runner(str(tmp_path)).run_suite(["tests/"], timeout_s=0, coverage=False))

    assert result.exit_code == -1
    assert proc.killed is True
    assert seen_args[0][0] == sys.executable
