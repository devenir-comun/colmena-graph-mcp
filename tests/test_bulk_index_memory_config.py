"""Bulk index must bound the LadybugDB buffer pool and writer threads."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.initialize_and_index import (  # noqa: E402
    _BULK_BUFFER_POOL_BYTES,
    _BULK_MAX_THREADS,
    _bulk_index_db,
)


class _FakeResult:
    pass


class _FakeConnection:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement: str, *args: Any, **kwargs: Any) -> _FakeResult:
        self.statements.append(statement)
        return _FakeResult()

    def close(self) -> None:
        pass


class _FakeDatabase:
    instances: list["_FakeDatabase"] = []

    def __init__(self, path: str, **kwargs: Any) -> None:
        self.path = path
        self.kwargs = kwargs
        self.conn = _FakeConnection()
        self.closed = False
        _FakeDatabase.instances.append(self)

    def close(self) -> None:
        self.closed = True


class _FakeLadybug:
    Database = _FakeDatabase
    Connection = staticmethod(lambda db: db.conn)


def test_bulk_index_bounds_ladybug_buffer_pool_and_threads(tmp_path: Path) -> None:
    _FakeDatabase.instances.clear()
    _bulk_index_db(_FakeLadybug, tmp_path / "core.lbug", {}, {})
    assert len(_FakeDatabase.instances) == 1
    db = _FakeDatabase.instances[0]
    assert db.kwargs["buffer_pool_size"] == _BULK_BUFFER_POOL_BYTES
    assert db.kwargs["max_num_threads"] == _BULK_MAX_THREADS
    assert _BULK_BUFFER_POOL_BYTES <= 128 * 1024 * 1024
    assert _BULK_MAX_THREADS == 1
    assert db.closed is True
