"""Hardening tests: publish lock + core.active path-escape validation."""

from __future__ import annotations

from pathlib import Path

from infra.ladybug.blue_green import _publish_lock, publish_blue_green, resolve_active_db


def test_publish_is_rejected_while_another_publisher_holds_the_lock(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    with _publish_lock(data_dir) as acquired:
        assert acquired is True
        res = publish_blue_green(changed_files=[], root_dir=str(tmp_path), data_dir=str(data_dir))

    assert res["published"] is False
    assert any("in progress" in e for e in res["errors"])


def test_publish_lock_is_released_after_context_exit(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    with _publish_lock(data_dir) as first:
        assert first is True
    with _publish_lock(data_dir) as second:
        assert second is True


def test_resolve_active_db_rejects_pointer_escaping_data_dir(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    outside = tmp_path / "outside.lbug"
    outside.write_bytes(b"x")
    (data_dir / "core.active").write_text("../outside.lbug\n", encoding="utf-8")

    resolved = resolve_active_db(str(data_dir))

    assert Path(resolved) == data_dir / "core.lbug"


def test_resolve_active_db_accepts_valid_pointer(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    good = data_dir / "core_v1.lbug"
    good.write_bytes(b"x")
    (data_dir / "core.active").write_text("core_v1.lbug\n", encoding="utf-8")

    assert Path(resolve_active_db(str(data_dir))) == good
