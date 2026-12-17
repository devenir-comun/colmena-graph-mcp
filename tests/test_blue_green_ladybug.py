"""TDD test for Windows-safe Blue-Green versioned LadybugDB swap with atomic core.active pointer."""

from __future__ import annotations

from pathlib import Path

import real_ladybug as lb

from scripts.initialize_and_index import main as full_index


def test_blue_green_publish_succeeds_while_readonly_reader_holds_active_db(tmp_path: Path):
    from infra.ladybug.blue_green import publish_blue_green, resolve_active_db

    repo = tmp_path / "repo"
    (repo / "core").mkdir(parents=True)
    mod_py = repo / "core" / "calc.py"
    mod_py.write_text("def v1_fn():\n    return 1\n")

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    initial_db = str(data_dir / "core.lbug")
    full_index(db_path=initial_db, root_dir=str(repo))

    # Simulate Antigravity's colmena-graph-mcp holding initial_db open in READ_ONLY mode
    ro_reader = lb.Database(initial_db, read_only=True)
    ro_conn = lb.Connection(ro_reader)
    try:
        # Modify file and publish Blue-Green while RO reader is STILL open!
        mod_py.write_text("def v2_fn():\n    return 2\n")
        res = publish_blue_green(
            changed_files=[str(mod_py)],
            root_dir=str(repo),
            data_dir=str(data_dir),
        )

        assert res["published"] is True
        assert res["ok_files"] == 1
        assert res["copied_active"] is True
        assert res["copy_bytes"] > 0
        assert res["baseline_active_bytes"] > 0
        assert res["copy_ms"] >= 0
        assert res["reindex_ms"] >= 0
        assert res["checkpoint_ms"] >= 0
        assert res["pointer_swap_ms"] >= 0
        new_active = resolve_active_db(str(data_dir))
        assert new_active != initial_db
        assert Path(new_active).is_file()
        assert (data_dir / "core.active").is_file()

        # Verify new version contains v2_fn and NOT v1_fn
        ro2 = lb.Database(new_active, read_only=True)
        c2 = lb.Connection(ro2)
        try:
            names = {r[0] for r in c2.execute("MATCH (f:CodeFunction) RETURN f.name").get_all()}
            assert "v2_fn" in names
            assert "v1_fn" not in names
        finally:
            c2.close()
            ro2.close()
    finally:
        ro_conn.close()
        ro_reader.close()
