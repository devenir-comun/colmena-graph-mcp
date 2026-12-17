"""Tests for atomic code-graph refresh helpers."""

from __future__ import annotations

from pathlib import Path
import time

from scripts.refresh_code_graph import _default_data_dir, _next_version_path, _old_versions


def test_default_data_dir_prefers_colmena_workspace(tmp_path: Path):
    assert _default_data_dir(tmp_path) == tmp_path / "data"
    (tmp_path / ".colmena").mkdir()
    assert _default_data_dir(tmp_path) == tmp_path / ".colmena"


def test_next_version_path_is_collision_safe(tmp_path: Path):
    first = _next_version_path(tmp_path)
    first.write_bytes(b"x")
    second = _next_version_path(tmp_path)
    assert first != second
    assert not second.exists()


def test_old_versions_protects_active_and_keeps_rollback(tmp_path: Path):
    names = ["core_v1.lbug", "core_v2.lbug", "core_v3.lbug", "core_v4.lbug", "core_v5.lbug"]
    paths = [tmp_path / name for name in names]
    for index, path in enumerate(paths):
        path.write_bytes(b"x")
        ts = time.time() + index
        import os
        os.utime(path, (ts, ts))
    removable = _old_versions(tmp_path, keep=2, protected={"core_v5.lbug"})
    assert [path.name for path in removable] == ["core_v2.lbug", "core_v1.lbug"]