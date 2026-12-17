"""Canonical Python source-tree hash shared by coverage manifests and status checks."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

_EXCLUDED = {
    ".git", ".venv", "venv", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache",
}


def source_tree_sha256(repo_dir: str | Path) -> str:
    """Hash all Python source files by relative path and raw bytes."""
    from infra.code_intel.ast_parser import _is_link_or_junction, is_skipped_dir

    root = Path(repo_dir).resolve()
    digest = hashlib.sha256()
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(
                name for name in dirnames
                if not is_skipped_dir(name, _EXCLUDED)
                and not _is_link_or_junction(os.path.join(dirpath, name))
            )
            for filename in sorted(filenames):
                if not filename.endswith(".py"):
                    continue
                path = Path(dirpath) / filename
                if _is_link_or_junction(str(path)):
                    continue
                rel = path.relative_to(root).as_posix()
                digest.update(rel.encode("utf-8"))
                digest.update(b"\0")
                try:
                    digest.update(path.read_bytes())
                except OSError:
                    continue
                digest.update(b"\0")
    except OSError:
        pass
    return digest.hexdigest()
