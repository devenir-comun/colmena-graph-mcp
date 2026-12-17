"""Post-commit incremental re-indexer for data/core.lbug.

Usage:
    python scripts/post_commit_reindex.py                 # Re-index .py files changed in HEAD
    python scripts/post_commit_reindex.py --install-hook  # Install .git/hooks/post-commit
"""

from __future__ import annotations

import argparse
import os
import stat
import subprocess
import sys
from pathlib import Path

_PACKAGE_ROOT = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, _PACKAGE_ROOT)


def _default_db_path(repo_root: Path = Path(".")) -> str:
    """Prefer the CLI workspace (.colmena) and fall back to data/."""
    if (repo_root / ".colmena").is_dir():
        return ".colmena/core.lbug"
    return "data/core.lbug"


def get_changed_py_files(commit: str = "HEAD") -> list[str]:
    out = subprocess.check_output(
        ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", commit],
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    files = []
    for line in out.splitlines():
        rel = line.strip().replace("\\", "/")
        if rel.endswith(".py") and os.path.isfile(rel):
            files.append(rel)
    return files


def install_post_commit_hook(repo_root: str = ".") -> Path:
    hook_path = Path(repo_root) / ".git" / "hooks" / "post-commit"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "#!/bin/sh\n"
        "# Colmena incremental core.lbug re-indexer: detached so commits never wait on it.\n"
        "# Output goes to <data-dir>/post_commit.log (gitignored) so failures stay visible.\n"
        "DIR=data; [ -d .colmena ] && DIR=.colmena\n"
        "mkdir -p \"$DIR\"\n"
        "(python scripts/post_commit_reindex.py >> \"$DIR/post_commit.log\" 2>&1 &) \n"
    )
    hook_path.write_text(script, encoding="utf-8")
    try:
        st = os.stat(hook_path)
        os.chmod(hook_path, st.st_mode | stat.S_IEXEC)
    except Exception:
        pass
    return hook_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Colmena post-commit incremental re-indexer")
    parser.add_argument("--install-hook", action="store_true", help="Install .git/hooks/post-commit")
    parser.add_argument("--commit", default="HEAD", help="Git commit to inspect")
    parser.add_argument(
        "--db",
        default=None,
        help="Target LadybugDB path (defaults to .colmena/core.lbug if .colmena exists, else data/core.lbug)",
    )
    args = parser.parse_args()

    if args.install_hook:
        p = install_post_commit_hook(".")
        print(f"Installed post-commit hook at {p}")
        return

    changed = get_changed_py_files(args.commit)
    if not changed:
        return

    from infra.ladybug.blue_green import publish_blue_green
    db_path = args.db or _default_db_path()
    data_dir = os.path.dirname(db_path) or "data"
    res = publish_blue_green(changed_files=changed, root_dir=".", data_dir=data_dir)
    if res.get("published"):
        print(
            f"[colmena] post-commit Blue-Green published {os.path.basename(res['active_db'])}: "
            f"{res['ok_files']} ok, {res['blocked_files']} gate-blocked, "
            f"gc={res['gc_removed']} ({res['elapsed_ms']}ms)"
        )
    else:
        print(
            f"[colmena] post-commit skipped publish: {res['blocked_files']} gate-blocked, "
            f"errors={res.get('errors')}",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
