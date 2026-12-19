"""Coverage drift computation and background refresh scheduling."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any

from infra.code_intel.source_hash import source_tree_sha256

DEFAULT_MIN_COMMITS = 15
DEFAULT_MIN_CHANGED_FILES = 20
DEFAULT_MIN_CHANGED_HUNKS = 60
_COMMIT_HEX_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _coverage_artifact_reasons(cov: Path, manifest: dict[str, Any]) -> list[str]:
    """Validate the coverage JSON size/checksum recorded in the manifest."""
    meta = manifest.get("coverage_json")
    if not isinstance(meta, dict):
        return []
    try:
        data = cov.read_bytes()
    except OSError:
        return ["coverage file unreadable"]
    reasons: list[str] = []
    expected_bytes = meta.get("bytes")
    if isinstance(expected_bytes, int) and len(data) != expected_bytes:
        reasons.append(
            f"coverage file size changed ({len(data)} != {expected_bytes})"
        )
    expected_sha = meta.get("sha256")
    if isinstance(expected_sha, str) and expected_sha:
        if hashlib.sha256(data).hexdigest() != expected_sha:
            reasons.append("coverage file checksum changed")
    return reasons


def resolve_coverage_paths(
    repo_dir: str | Path, cov_path: str | Path | None = None,
) -> tuple[Path, Path, Path]:
    repo = Path(repo_dir).resolve()
    if cov_path is None:
        data_dir = repo / ".colmena" if (repo / ".colmena").is_dir() else repo / "data"
        cov = data_dir / "coverage_contexts.json"
    else:
        cov = Path(cov_path)
        if not cov.is_absolute():
            cov = repo / cov
    manifest = cov.with_suffix(".manifest.json")
    return cov, manifest, cov.parent


def _git(repo: Path, args: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "core.fsmonitor=false", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def compute_coverage_drift(
    repo_dir: str | Path,
    cov_path: str | Path | None = None,
    min_commits: int = DEFAULT_MIN_COMMITS,
    min_changed_files: int = DEFAULT_MIN_CHANGED_FILES,
    min_changed_hunks: int = DEFAULT_MIN_CHANGED_HUNKS,
) -> dict[str, Any]:
    """Compute combined commit/file/hunk/source-hash drift for a coverage artifact."""
    repo = Path(repo_dir).resolve()
    cov, manifest_path, _ = resolve_coverage_paths(repo, cov_path)
    thresholds = {
        "min_commits": min_commits,
        "min_changed_files": min_changed_files,
        "min_changed_hunks": min_changed_hunks,
    }
    result: dict[str, Any] = {
        "repo_root": str(repo),
        "coverage_path": str(cov),
        "manifest_path": str(manifest_path),
        "coverage_exists": cov.is_file(),
        "manifest_exists": manifest_path.is_file(),
        "stored_head": None,
        "current_head": None,
        "commits_since": None,
        "changed_files": 0,
        "changed_hunks": 0,
        "source_tree_changed": None,
        "thresholds": thresholds,
        "exceeded": False,
        "needs_refresh": False,
        "status": "missing",
        "reasons": [],
    }
    reasons: list[str] = result["reasons"]
    if not cov.is_file() or not manifest_path.is_file():
        if not cov.is_file():
            reasons.append("coverage file missing")
        if not manifest_path.is_file():
            reasons.append("coverage manifest missing")
        result["needs_refresh"] = True
        return result

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        reasons.append("coverage manifest unreadable")
        result["status"] = "unknown"
        result["needs_refresh"] = True
        return result
    if not isinstance(manifest, dict):
        reasons.append("coverage manifest invalid")
        result["status"] = "unknown"
        result["needs_refresh"] = True
        return result

    manifest_incomplete = False
    artifact_reasons = _coverage_artifact_reasons(cov, manifest)
    if artifact_reasons:
        reasons.extend(artifact_reasons)

    git_meta = manifest.get("git") if isinstance(manifest.get("git"), dict) else {}
    raw_stored_head = git_meta.get("head")
    stored_head = (
        raw_stored_head.lower()
        if isinstance(raw_stored_head, str)
        and _COMMIT_HEX_RE.fullmatch(raw_stored_head)
        else None
    )
    if raw_stored_head and stored_head is None:
        reasons.append("manifest has invalid git HEAD")
        manifest_incomplete = True
    result["stored_head"] = stored_head
    current = _git(repo, ["rev-parse", "HEAD"])
    current_head = (
        current.stdout.strip()
        if current is not None and current.returncode == 0 and current.stdout.strip()
        else None
    )
    result["current_head"] = current_head

    expected_tree = manifest.get("source_tree_sha256")
    if isinstance(expected_tree, str) and expected_tree:
        result["source_tree_changed"] = source_tree_sha256(repo) != expected_tree
        if result["source_tree_changed"]:
            reasons.append("source tree changed since coverage generation")
    else:
        reasons.append("manifest has no source_tree_sha256")
        manifest_incomplete = True

    exceeded = False
    if stored_head and current_head:
        if stored_head == current_head:
            result["commits_since"] = 0
        else:
            ancestor = _git(repo, ["merge-base", "--is-ancestor", stored_head, current_head])
            if ancestor is None or ancestor.returncode != 0:
                reasons.append("git history diverged from coverage baseline")
                exceeded = True
            else:
                rev = _git(repo, ["rev-list", "--count", f"{stored_head}..{current_head}"])
                commits_since: int | None = None
                if rev is not None and rev.returncode == 0:
                    try:
                        commits_since = int(rev.stdout.strip())
                    except ValueError:
                        commits_since = None
                result["commits_since"] = commits_since
                changed = _git(
                    repo,
                    [
                        "diff", "--no-ext-diff", "--no-textconv", "--name-only",
                        "-z", stored_head, current_head, "--",
                    ],
                )
                if changed is not None and changed.returncode == 0:
                    names = [name for name in changed.stdout.split("\0") if name]
                    result["changed_files"] = len(names)
                diff = _git(
                    repo,
                    [
                        "diff", "--no-ext-diff", "--no-textconv", "-U0",
                        stored_head, current_head, "--",
                    ],
                )
                if diff is not None and diff.returncode == 0:
                    result["changed_hunks"] = sum(
                        1 for line in diff.stdout.splitlines() if line.startswith("@@")
                    )
                if commits_since is not None and commits_since >= min_commits:
                    reasons.append(f"commits_since={commits_since} >= {min_commits}")
                    exceeded = True
                if result["changed_files"] >= min_changed_files:
                    reasons.append(
                        f"changed_files={result['changed_files']} >= {min_changed_files}"
                    )
                    exceeded = True
                if result["changed_hunks"] >= min_changed_hunks:
                    reasons.append(
                        f"changed_hunks={result['changed_hunks']} >= {min_changed_hunks}"
                    )
                    exceeded = True
    elif not stored_head:
        if raw_stored_head is None:
            reasons.append("manifest has no git HEAD")
        manifest_incomplete = True
    elif not current_head:
        reasons.append("git HEAD unavailable")

    artifact_mismatch = bool(artifact_reasons)
    result["exceeded"] = exceeded
    result["needs_refresh"] = (
        exceeded
        or bool(result["source_tree_changed"])
        or not cov.is_file()
        or artifact_mismatch
        or manifest_incomplete
    )
    if exceeded:
        result["status"] = "drift"
    elif result["source_tree_changed"]:
        result["status"] = "modified"
    elif artifact_mismatch:
        result["status"] = "stale"
    elif manifest_incomplete:
        result["status"] = "unknown"
    elif stored_head and current_head and stored_head == current_head:
        result["status"] = "fresh"
    else:
        result["status"] = "unknown"
    return result


def _acquire_lock(lock_path: Path, mode: str) -> bool:
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            info = json.loads(lock_path.read_text(encoding="utf-8"))
            started = float(info.get("started_epoch", 0.0))
            if time.time() - started > 3600.0:
                lock_path.unlink(missing_ok=True)
                return _acquire_lock(lock_path, mode)
        except (OSError, ValueError, TypeError):
            try:
                if time.time() - lock_path.stat().st_mtime > 3600.0:
                    lock_path.unlink(missing_ok=True)
                    return _acquire_lock(lock_path, mode)
            except OSError:
                pass
        return False
    payload = {
        "pid": os.getpid(),
        "started_epoch": time.time(),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": mode,
    }
    try:
        os.write(fd, json.dumps(payload).encode("utf-8"))
    finally:
        os.close(fd)
    return True


def maybe_schedule_coverage_refresh(
    repo_dir: str | Path,
    cov_path: str | Path | None = None,
    mode: str = "fast",
    background: bool = True,
    force: bool = False,
    min_commits: int = DEFAULT_MIN_COMMITS,
    min_changed_files: int = DEFAULT_MIN_CHANGED_FILES,
    min_changed_hunks: int = DEFAULT_MIN_CHANGED_HUNKS,
) -> dict[str, Any]:
    """Spawn a detached coverage refresh when drift thresholds are exceeded."""
    if mode not in {"fast", "safe"}:
        raise ValueError("mode must be 'fast' or 'safe'")
    if not background:
        return {"triggered": False, "reason": "background_disabled"}
    repo = Path(repo_dir).resolve()
    cov, _manifest, data_dir = resolve_coverage_paths(repo, cov_path)
    drift = compute_coverage_drift(
        repo,
        cov_path=cov,
        min_commits=min_commits,
        min_changed_files=min_changed_files,
        min_changed_hunks=min_changed_hunks,
    )
    if not force and not drift.get("needs_refresh"):
        return {"triggered": False, "reason": "drift_below_threshold", "drift": drift}

    data_dir.mkdir(parents=True, exist_ok=True)
    lock_path = data_dir / "coverage.refresh.lock"
    if not _acquire_lock(lock_path, mode):
        return {"triggered": False, "reason": "refresh_already_running", "drift": drift}

    package_root = Path(__file__).resolve().parents[2]
    script = package_root / "scripts" / "generate_coverage_contexts.py"
    log_path = data_dir / "coverage.refresh.log"
    command = [
        sys.executable,
        "-P",
        str(script),
        "--repo",
        str(repo),
        "--out",
        str(cov),
        "--mode",
        mode,
        "--lock-file",
        str(lock_path),
    ]
    log_handle = None
    try:
        log_handle = log_path.open("a", encoding="utf-8")
        kwargs: dict[str, Any] = {
            "cwd": str(repo),
            "stdin": subprocess.DEVNULL,
            "stdout": log_handle,
            "stderr": subprocess.STDOUT,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
            )
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(command, **kwargs)
    except Exception as exc:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass
        return {
            "triggered": False,
            "reason": "spawn_failed",
            "error": f"{type(exc).__name__}: {exc}",
            "drift": drift,
        }
    finally:
        if log_handle is not None:
            log_handle.close()
    return {
        "triggered": True,
        "pid": proc.pid,
        "mode": mode,
        "drift": drift,
        "lock_file": str(lock_path),
        "log_file": str(log_path),
    }
