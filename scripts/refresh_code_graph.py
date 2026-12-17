"""Build a fresh code graph in a new versioned file and atomically publish `core.active`.

This addresses stale active-DB drift without in-place mutation: cold build first,
publish second, old versions are kept for rollback until safe garbage collection.

Usage:
    python scripts/refresh_code_graph.py --repo . --data-dir data
    python scripts/refresh_code_graph.py --dry-run
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infra.ladybug.blue_green import _atomic_write_pointer, _publish_lock


def _default_data_dir(repo: Path) -> Path:
    """Prefer the CLI workspace (.colmena) and fall back to data/."""
    colmena = repo / ".colmena"
    return colmena if colmena.is_dir() else repo / "data"


def _next_version_path(data_dir: Path) -> Path:
    timestamp = int(time.time() * 1000)
    candidate = data_dir / f"core_v{timestamp}.lbug"
    suffix = 1
    while candidate.exists():
        candidate = data_dir / f"core_v{timestamp}_{suffix}.lbug"
        suffix += 1
    return candidate


def _count_nodes(db_path: Path) -> int:
    import real_ladybug as lb

    db = lb.Database(str(db_path), read_only=True)
    conn = lb.Connection(db)
    try:
        result = conn.execute("MATCH (n) RETURN count(n)").get_all()
        return int(result[0][0]) if result else 0
    finally:
        conn.close()
        db.close()


def _old_versions(data_dir: Path, keep: int, protected: set[str]) -> list[Path]:
    candidates = sorted(
        (path for path in data_dir.glob("core_v*.lbug") if path.name not in protected),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return candidates[max(0, keep):]


def refresh_code_graph(
    repo_dir: str = ".", data_dir: str | None = None, keep: int = 3
) -> dict[str, Any]:
    import real_ladybug as lb
    from scripts.initialize_and_index import main as initialize_and_index

    repo = Path(repo_dir).resolve()
    data = Path(data_dir) if data_dir else _default_data_dir(repo)
    if not data.is_absolute():
        data = repo / data
    data.mkdir(parents=True, exist_ok=True)

    with _publish_lock(data) as acquired:
        if not acquired:
            raise RuntimeError("another publish/refresco is already in progress")
        new_path = _next_version_path(data)
        initialize_and_index(db_path=str(new_path), root_dir=str(repo))

        db = lb.Database(str(new_path))
        conn = lb.Connection(db)
        try:
            conn.execute("CHECKPOINT")
        finally:
            conn.close()
            db.close()

        node_count = _count_nodes(new_path)
        previous_name = ""
        pointer = data / "core.active"
        if pointer.is_file():
            previous_name = pointer.read_text(encoding="utf-8").strip()
        _atomic_write_pointer(pointer, new_path.name)

        protected = {new_path.name, previous_name} - {""}
        removable = _old_versions(data, keep=keep, protected=protected)
        removed: list[str] = []
        for path in removable:
            try:
                path.unlink()
                removed.append(path.name)
            except OSError:
                # Windows may block deletion while a slow reader still holds the file.
                pass

        if data.resolve() == _default_data_dir(repo).resolve():
            from scripts.colmena_cli import _write_index_meta
            _write_index_meta(repo)
        return {
            "published": True,
            "active_db": new_path.name,
            "previous_active_db": previous_name or None,
            "nodes": node_count,
            "kept_versions": len(protected) + len(removable) - len(removed),
            "removed_versions": removed,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--data-dir", default=None, help="Defaults to .colmena if present, else data")
    parser.add_argument("--keep", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    repo = Path(args.repo).resolve()
    data = Path(args.data_dir) if args.data_dir else _default_data_dir(repo)
    if not data.is_absolute():
        data = repo / data
    if args.dry_run:
        active = data / "core.active"
        current = active.read_text(encoding="utf-8").strip() if active.is_file() else None
        print(json.dumps({
            "dry_run": True,
            "data_dir": str(data),
            "current_active_db": current,
            "versioned_dbs": sorted(p.name for p in data.glob("core_v*.lbug")),
        }, indent=2))
        return
    print(json.dumps(refresh_code_graph(repo_dir=args.repo, data_dir=args.data_dir, keep=args.keep), indent=2))


if __name__ == "__main__":
    main()