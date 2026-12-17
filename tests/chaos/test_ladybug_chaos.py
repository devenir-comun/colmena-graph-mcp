"""Chaos regression tests for LadybugDB (second opener, kill -9 mid-transaction)."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest
import real_ladybug as lb

from scripts.initialize_and_index import main as full_index


@pytest.fixture
def seeded_db(tmp_path: Path) -> str:
    repo = tmp_path / "repo"
    (repo / "core").mkdir(parents=True)
    (repo / "core" / "calc.py").write_text("def a():\n    return 1\n\ndef b():\n    return 2\n")
    db = str(tmp_path / "core.lbug")
    full_index(db_path=db, root_dir=str(repo))
    return db


def _spawn_holder(db: str, open_txn: bool) -> subprocess.Popen:
    code = (
        "import real_ladybug as lb,time;"
        f"d=lb.Database(r'{db}');c=lb.Connection(d);"
        + ("c.execute('BEGIN TRANSACTION');" if open_txn else "")
        + "print('up',flush=True);time.sleep(60)"
    )
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "up"
    return p


def test_second_process_is_rejected_by_file_lock(seeded_db):
    holder = _spawn_holder(seeded_db, open_txn=False)
    try:
        with pytest.raises(Exception, match="(?i)lock"):
            lb.Database(seeded_db)
    finally:
        holder.kill()
        holder.wait()


def test_db_survives_repeated_kill_during_transaction(seeded_db):
    for _ in range(3):
        p = _spawn_holder(seeded_db, open_txn=True)
        time.sleep(0.3)
        p.kill()
        p.wait()

    db = lb.Database(seeded_db)
    conn = lb.Connection(db)
    try:
        n = conn.execute("MATCH (f:CodeFunction) RETURN count(f)").get_all()[0][0]
        assert n >= 2
    finally:
        conn.close()
        db.close()
