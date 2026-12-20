"""Historical co-change miner (CO_CHANGED_WITH edges from git log).

Captures temporal coupling that static AST cannot see (config <-> code, parallel modules,
shared external API migrations), while filtering out giant reformat commits.
"""

from __future__ import annotations

import subprocess
from collections import Counter, defaultdict

from infra.code_intel.ast_parser import is_source_file


def build_cochange_matrix(
    commits: list[dict],
    min_count: int = 2,
    max_files_per_commit: int = 10,
) -> dict[str, dict[str, dict]]:
    """Build weighted co-change adjacency map: file_a -> {file_b: {count, weight}}."""
    file_freq: Counter[str] = Counter()
    pair_freq: Counter[tuple[str, str]] = Counter()

    for c in commits:
        files = sorted(set(c.get("files", [])))
        if len(files) < 2 or len(files) > max_files_per_commit:
            continue
        for f in files:
            file_freq[f] += 1
        for i in range(len(files)):
            for j in range(i + 1, len(files)):
                pair_freq[(files[i], files[j])] += 1

    matrix: dict[str, dict[str, dict]] = defaultdict(dict)
    for (fa, fb), cnt in pair_freq.items():
        if cnt < min_count:
            continue
        # Conditional coupling weight: P(fb | fa) and P(fa | fb)
        wa = round(cnt / max(1, file_freq[fa]), 4)
        wb = round(cnt / max(1, file_freq[fb]), 4)
        matrix[fa][fb] = {"count": cnt, "weight": wa}
        matrix[fb][fa] = {"count": cnt, "weight": wb}
    return dict(matrix)


def _read_git_commits(
    max_commits: int, repo_dir: str, until_commit: str | None = None,
) -> list[dict] | None:
    """Return recent commits with changed supported source files, or None outside git."""
    command = [
        "git", "-C", repo_dir, "-c", "core.fsmonitor=false", "log", f"-n{max_commits}",
        "--name-only", "--pretty=format:COMMIT:%h",
    ]
    if until_commit:
        command.append(until_commit)
    try:
        out = subprocess.check_output(
            command,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    commits: list[dict] = []
    cur: dict | None = None
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("COMMIT:"):
            if cur:
                commits.append(cur)
            cur = {"sha": s[7:], "files": []}
        elif s and cur is not None and is_source_file(s):
            cur["files"].append(s.replace("\\", "/"))
    if cur:
        commits.append(cur)
    return commits


def mine_git_cochanges(
    max_commits: int = 150,
    min_count: int = 2,
    max_files_per_commit: int = 10,
    repo_dir: str = ".",
    until_commit: str | None = None,
) -> dict[str, dict[str, dict]]:
    """Mine source-file co-change pairs from git history.

    ``until_commit`` is an inclusive upper revision bound, allowing walk-forward
    evaluation with zero future leakage. Non-git directories return an empty matrix.
    """
    commits = _read_git_commits(max_commits, repo_dir, until_commit=until_commit)
    if commits is None:
        return {}
    return build_cochange_matrix(
        commits, min_count=min_count, max_files_per_commit=max_files_per_commit
    )


def mine_git_churn(
    max_commits: int = 100, repo_dir: str = ".", until_commit: str | None = None,
) -> dict[str, int] | None:
    """Count recent commits touching each source file; None outside git."""
    commits = _read_git_commits(max_commits, repo_dir, until_commit=until_commit)
    if commits is None:
        return None
    churn: Counter[str] = Counter()
    for commit in commits:
        for file_name in sorted(set(commit.get("files", []))):
            churn[file_name] += 1
    return dict(churn)
