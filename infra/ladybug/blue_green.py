"""Windows-safe Blue-Green versioned LadybugDB manager for data/core.lbug.

Avoids RW/RO file lock collisions on Windows by:
1. Copying the current active DB into a new versioned file `core_v<ts>.lbug`.
2. Applying incremental per-file re-indexing + explicit CHECKPOINT on the new file.
3. Atomically updating `core.active` via temp file + `os.replace`.
4. Garbage-collecting old `core_v*.lbug` files safely (Windows itself blocks deletion of
   any version still held open by a slow reader).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import time
from collections.abc import Iterator
from pathlib import Path

try:
    import real_ladybug as lb
except ModuleNotFoundError:  # optional [storage] extra; only needed when publishing a DB
    lb = None  # type: ignore[assignment]
import structlog

from infra.code_intel.incremental_indexer import reindex_file

log = structlog.get_logger()


@contextlib.contextmanager
def _publish_lock(data_dir: Path) -> Iterator[bool]:
    """Non-blocking inter-process lock. Yields True if acquired, False otherwise."""
    data_dir.mkdir(parents=True, exist_ok=True)
    f = open(data_dir / ".publish.lock", "a+b")  # noqa: SIM115
    acquired = False
    try:
        try:
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        f.close()


def resolve_active_db(data_dir: str = "data", fallback_name: str = "core.lbug") -> str:
    """Return the active core.lbug path from `core.active`, or fallback if absent."""
    base = Path(data_dir)
    pointer = base / "core.active"
    if pointer.is_file():
        try:
            target = pointer.read_text(encoding="utf-8").strip()
            if target:
                candidate = Path(target) if Path(target).is_absolute() else (base / target)
                if not candidate.resolve().is_relative_to(base.resolve()):
                    log.error("blue_green.pointer_escapes_data_dir", target=target)
                elif candidate.is_file():
                    return str(candidate)
                else:
                    log.warning("blue_green.pointer_target_missing", target=target)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            log.error("blue_green.pointer_unreadable", error=str(e)[:120])
    return str(base / fallback_name)


def _atomic_write_pointer(pointer_path: Path, filename: str) -> None:
    tmp_path = pointer_path.with_suffix(".active.tmp")
    tmp_path.write_text(filename + "\n", encoding="utf-8")
    # On Windows, replacing core.active can briefly fail with a sharing
    # violation while concurrent readers open/close the pointer file.
    for attempt in range(20):
        try:
            os.replace(tmp_path, pointer_path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(min(0.05, 0.005 * (attempt + 1)))


def _gc_old_versions(data_dir: Path, keep_names: set[str], retain_extra: int = 1) -> int:
    """Delete old core_v*.lbug files not in keep_names (OS prevents deleting in-use files)."""
    versioned = sorted(
        data_dir.glob("core_v*.lbug"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    kept_extra = 0
    for p in versioned:
        if p.name in keep_names:
            continue
        if kept_extra < retain_extra:
            kept_extra += 1
            continue
        try:
            p.unlink()
            for suffix in (".wal", ".shadow"):
                side = Path(str(p) + suffix)
                if side.exists():
                    try:
                        side.unlink()
                    except OSError:
                        pass
            removed += 1
        except OSError:
            # Still open by a reader process — OS acts as lease; skip safely
            pass
    return removed


def publish_blue_green(
    changed_files: list[str],
    root_dir: str = ".",
    data_dir: str = "data",
) -> dict:
    """Copy active DB to a new versioned file, incrementally re-index, checkpoint, and swap core.active.

    Serialized across processes via a non-blocking lock: a concurrent publisher is rejected.
    """
    t0 = time.time()
    base = Path(data_dir)
    with _publish_lock(base) as acquired:
        if not acquired:
            return {
                "published": False,
                "ok_files": 0,
                "blocked_files": 0,
                "errors": ["publish already in progress"],
                "elapsed_ms": round((time.time() - t0) * 1000, 2),
            }
        return _publish_locked(base, changed_files, root_dir, t0)


def _publish_locked(base: Path, changed_files: list[str], root_dir: str, t0: float) -> dict:
    current_active = Path(resolve_active_db(str(base)))

    new_name = f"core_v{int(time.time() * 1000)}.lbug"
    new_path = base / new_name

    copied_active = current_active.is_file()
    baseline_active_bytes = current_active.stat().st_size if copied_active else 0
    copy_started = time.perf_counter()
    if copied_active:
        shutil.copy2(current_active, new_path)
    copy_ms = (time.perf_counter() - copy_started) * 1000.0
    copy_bytes = new_path.stat().st_size if new_path.is_file() else 0

    reindex_started = time.perf_counter()
    ok_files = 0
    blocked_files = 0
    errors: list[str] = []

    for f in changed_files:
        try:
            res = reindex_file(f, root_dir=root_dir, db_path=str(new_path))
            if res.get("gate_passed"):
                ok_files += 1
            else:
                blocked_files += 1
        except Exception as e:
            errors.append(f"{f}: {str(e)[:80]}")

    reindex_ms = (time.perf_counter() - reindex_started) * 1000.0
    telemetry = {
        "copied_active": copied_active,
        "baseline_active_bytes": baseline_active_bytes,
        "copy_ms": round(copy_ms, 3),
        "copy_bytes": copy_bytes,
        "reindex_ms": round(reindex_ms, 3),
    }
    if changed_files and ok_files == 0:
        # Gate rejected (or errored on) all changes — discard staged file without swapping pointer
        try:
            new_path.unlink(missing_ok=True)
        except OSError:
            pass
        return {
            "published": False,
            "ok_files": 0,
            "blocked_files": blocked_files,
            "errors": errors,
            **telemetry,
            "elapsed_ms": round((time.time() - t0) * 1000, 2),
        }

    # Explicit CHECKPOINT before publishing so .wal is cleanly flushed
    if lb is None:
        new_path.unlink(missing_ok=True)
        raise ModuleNotFoundError(
            "real_ladybug is required to publish a LadybugDB snapshot; "
            "install colmena-graph-mcp[storage]",
            name="real_ladybug",
        )
    checkpoint_started = time.perf_counter()
    db = lb.Database(str(new_path))
    conn = lb.Connection(db)
    try:
        conn.execute("CHECKPOINT")
    finally:
        conn.close()
        db.close()
    checkpoint_ms = (time.perf_counter() - checkpoint_started) * 1000.0

    swap_started = time.perf_counter()
    _atomic_write_pointer(base / "core.active", new_name)
    pointer_swap_ms = (time.perf_counter() - swap_started) * 1000.0
    gc_removed = _gc_old_versions(base, keep_names={new_name, current_active.name}, retain_extra=1)

    return {
        "published": True,
        "active_db": str(new_path),
        "ok_files": ok_files,
        "blocked_files": blocked_files,
        "gc_removed": gc_removed,
        "errors": errors,
        **telemetry,
        "checkpoint_ms": round(checkpoint_ms, 3),
        "pointer_swap_ms": round(pointer_swap_ms, 3),
        "elapsed_ms": round((time.time() - t0) * 1000, 2),
    }
