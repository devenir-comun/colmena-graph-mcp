"""Generate same-revision pytest coverage contexts plus a provenance manifest.

Offline, $0 LLM. Coverage data files live in a temporary directory; only the
requested JSON and its sidecar manifest are written to the repository.

Works for the Colmena repo itself and for external Python repositories: source
packages are auto-discovered (or can be passed), tests/ is auto-detected, and
the coverage config is materialized when the target repo doesn't ship one.

Usage:
    python scripts/generate_coverage_contexts.py --repo .
    python scripts/generate_coverage_contexts.py --repo /path/to/worktree --out data/coverage_contexts.json
    colmena coverage-contexts --path /path/to/repo
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infra.code_intel.test_selector import normalize_test_context_file
from scripts.benchmark_support import environment_metadata, git_metadata, source_tree_sha256

_DISCOVERY_SKIP_DIRS = {
    "tests",
    "test",
    "testing",
    "docs",
    "doc",
    ".github",
    "scripts",
    ".venv",
    "venv",
    "env",
    "build",
    "dist",
    "node_modules",
    ".colmena",
    "data",
    "benchmarks",
    "examples",
    "notebooks",
}


def _has_python_files(path: Path) -> bool:
    from infra.code_intel.ast_parser import _is_link_or_junction

    try:
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames[:] = [
                d for d in dirnames
                if not _is_link_or_junction(os.path.join(dirpath, d))
            ]
            for filename in filenames:
                if filename.endswith(".py") and not _is_link_or_junction(
                    os.path.join(dirpath, filename)
                ):
                    return True
        return False
    except OSError:
        return False


def discover_source_dirs(repo: Path) -> list[str]:
    """Auto-discover source roots for ``--cov`` in a generic Python repository."""
    discovered: list[str] = []
    src = repo / "src"
    src_children: list[str] = []
    if src.is_dir():
        for child in sorted(src.iterdir()):
            if (
                child.is_dir()
                and not child.name.startswith(".")
                and _has_python_files(child)
            ):
                src_children.append(child.relative_to(repo).as_posix())
        discovered.extend(src_children)
        if not src_children and _has_python_files(src):
            discovered.append("src")

    for child in sorted(repo.iterdir()):
        if not child.is_dir():
            continue
        if (
            child.name in _DISCOVERY_SKIP_DIRS
            or child.name.startswith(".")
            or child.name.endswith(".egg-info")
            or child == src
        ):
            continue
        if _has_python_files(child):
            discovered.append(child.name)

    if not discovered and any(repo.glob("*.py")):
        discovered.append(".")
    return discovered


def _run(command: list[str], *, cwd: Path, env: dict[str, str]) -> None:
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=str(cwd), env=env, check=True)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _git_output(repo: Path, args: list[str]) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo), *args],
            text=True,
            encoding="utf-8",
            errors="replace",
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return ""


def _fast_changed_files(repo: Path) -> list[str]:
    from infra.code_intel.ast_parser import is_source_file

    changed: set[str] = set()
    status = _git_output(repo, ["status", "--porcelain"])
    for line in status.splitlines():
        if not line.strip() or len(line) < 4:
            continue
        path_part = line[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1]
        path_part = path_part.strip('"').replace("\\", "/")
        if is_source_file(path_part):
            changed.add(path_part)
    if not changed:
        show = _git_output(repo, ["diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"])
        for line in show.splitlines():
            path_part = line.strip().replace("\\", "/")
            if path_part and is_source_file(path_part):
                changed.add(path_part)
    return sorted(changed)


def _select_fast_test_targets(repo: Path) -> list[str]:
    """Select static regression test files for changed files (empty means full suite)."""
    changed = _fast_changed_files(repo)
    if not changed:
        return []
    try:
        from infra.code_intel import build_ontology
        from infra.code_intel.test_selector import select_tests_for_changes

        graph = build_ontology(str(repo))
        selected = select_tests_for_changes(graph, changed, max_depth=2)
        if selected.get("fallback_full_suite"):
            return []
        tests = [
            str(item.get("test_file", "")).replace("\\", "/")
            for item in selected.get("selected_tests", [])
        ]
        return [test for test in tests if test and (repo / test).is_file()]
    except Exception:
        return []


def _compact_coverage_json(raw: dict[str, Any]) -> dict[str, Any]:
    """Intern test-file IDs and store per-line integer indices (much smaller JSON)."""
    per_file: dict[str, dict[int, set[str]]] = {}
    all_tests: set[str] = set()
    for src_file, info in (raw.get("files", {}) if isinstance(raw, dict) else {}).items():
        if not isinstance(info, dict):
            continue
        norm_src = src_file.replace("\\", "/")
        for line_str, ctx_list in (info.get("contexts", {}) or {}).items():
            try:
                line_no = int(line_str)
            except (TypeError, ValueError):
                continue
            for ctx in ctx_list or []:
                if "::" not in ctx:
                    continue
                test_file = normalize_test_context_file(ctx.split("::", 1)[0])
                if not test_file:
                    continue
                per_file.setdefault(norm_src, {}).setdefault(line_no, set()).add(test_file)
                all_tests.add(test_file)
    tests = sorted(all_tests)
    test_index = {name: idx for idx, name in enumerate(tests)}
    files_out: dict[str, dict[str, list[list[int]]]] = {}
    for src in sorted(per_file):
        lines = [
            [line_no, sorted(test_index[tf] for tf in tfs)]
            for line_no, tfs in sorted(per_file[src].items())
            if tfs
        ]
        if lines:
            files_out[src] = {"lines": lines}
    return {
        "schema_version": 2,
        "kind": "colmena.test_line_coverage",
        "tests": tests,
        "files": files_out,
    }


def generate_coverage_contexts(
    repo_dir: str = ".",
    out_path: str | None = None,
    initialize: bool = True,
    extra_pytest_args: list[str] | None = None,
    source_dirs: list[str] | None = None,
    strict_pytest: bool = False,
    mode: str = "safe",
) -> dict[str, Any]:
    if mode not in {"fast", "safe"}:
        raise ValueError("mode must be 'fast' or 'safe'")
    effective_strict = strict_pytest or mode == "safe"
    repo = Path(repo_dir).resolve()
    if out_path is None:
        data_dir = repo / ".colmena" if (repo / ".colmena").is_dir() else repo / "data"
        out = data_dir / "coverage_contexts.json"
    else:
        out = Path(out_path)
        if not out.is_absolute():
            out = repo / out
    sources = list(source_dirs) if source_dirs else discover_source_dirs(repo)
    tests_dir = next(
        (repo / name for name in ("tests", "test") if (repo / name).is_dir()),
        None,
    )
    source_git = git_metadata(repo)
    source_hash = source_tree_sha256(repo)
    out.parent.mkdir(parents=True, exist_ok=True)
    selected_tests: list[str] = []
    if mode == "fast":
        selected_tests = _select_fast_test_targets(repo)

    if initialize:
        init_script = repo / "scripts" / "initialize_and_index.py"
        if init_script.is_file():
            _run([sys.executable, str(init_script)], cwd=repo, env=dict(os.environ))

    with tempfile.TemporaryDirectory(prefix="colmena_coverage_contexts_") as tmp:
        coverage_file = Path(tmp) / ".coverage"
        repo_config = repo / ".coveragerc.subprocess"
        if repo_config.is_file():
            config_path = repo_config
            config_source = "repository"
        else:
            config_path = Path(tmp) / "coveragerc.subprocess"
            config_path.write_text(
                "[run]\nparallel = true\nsigterm = true\n"
                "omit =\n    */__pycache__/*\n    tests/*\n",
                encoding="utf-8",
            )
            config_source = "embedded_fallback"
        env = dict(os.environ)
        env["COVERAGE_FILE"] = str(coverage_file)
        env["COVERAGE_PROCESS_START"] = str(config_path)
        env["COVERAGE_RCFILE"] = str(config_path)
        # Dynamic test contexts require tracing; sysmon (default on newer Python)
        # does not support switch_context and would abort warning-as-error suites.
        env["COVERAGE_CORE"] = "ctrace"
        tool_hook_dir = Path(__file__).resolve().parent / "cov_subprocess"
        repo_hook_dir = repo / "scripts" / "cov_subprocess"
        hook_dir = repo_hook_dir if repo_hook_dir.is_dir() else tool_hook_dir
        pythonpath = [str(hook_dir)]
        src_dir = repo / "src"
        if src_dir.is_dir():
            pythonpath.append(str(src_dir))
        pythonpath.append(str(repo))
        if env.get("PYTHONPATH"):
            pythonpath.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(pythonpath)

        pytest_command = [sys.executable, "-m", "pytest"]
        if selected_tests:
            pytest_command.extend(selected_tests)
        elif tests_dir is not None:
            pytest_command.append(tests_dir.name)
        pytest_command.extend(["-q", "--tb=short"])
        for source in sources:
            pytest_command.append(f"--cov={source}")
        pytest_command.extend([f"--cov-config={config_path}", "--cov-context=test"])
        pytest_command.extend(extra_pytest_args or [])
        pytest_exit_code = 0
        try:
            _run(pytest_command, cwd=repo, env=env)
        except subprocess.CalledProcessError as exc:
            pytest_exit_code = exc.returncode
            if effective_strict:
                raise
            print(
                f"warning: target pytest exited with {pytest_exit_code}; "
                "continuing with recorded partial coverage",
                file=sys.stderr,
            )
        if list(Path(tmp).glob(".coverage.*")):
            _run([sys.executable, "-m", "coverage", "combine", tmp], cwd=repo, env=env)
        else:
            print("+ single coverage data file; combine not required", flush=True)
        raw_json = Path(tmp) / "coverage_raw.json"
        _run(
            [
                sys.executable,
                "-m",
                "coverage",
                "json",
                f"--data-file={coverage_file}",
                "--show-contexts",
                "-o",
                str(raw_json),
            ],
            cwd=repo,
            env=env,
        )
        raw_coverage = json.loads(raw_json.read_text(encoding="utf-8", errors="replace"))
        compact = _compact_coverage_json(raw_coverage)
        _atomic_write_text(
            out, json.dumps(compact, separators=(",", ":"))
        )

    coverage_sha256 = hashlib.sha256(out.read_bytes()).hexdigest()
    manifest_path = out.with_suffix(".manifest.json")
    display_args = [
        "--cov-config=.coveragerc.subprocess"
        if arg.startswith("--cov-config=")
        else arg
        for arg in pytest_command[3:]
    ]
    manifest = {
        "schema_version": 1,
        "kind": "colmena.coverage_contexts_manifest",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "repo": str(repo),
        "git": source_git,
        "source_tree_sha256": source_hash,
        "post_generation_git": git_metadata(repo),
        "coverage_json": {
            "path": str(out),
            "sha256": coverage_sha256,
            "bytes": out.stat().st_size,
            "format": "colmena.test_line_coverage.v2",
            "mapped_files": len(compact["files"]),
            "interned_tests": len(compact["tests"]),
        },
        "generation": {
            "command": "python -m pytest " + " ".join(display_args),
            "mode": mode,
            "source_dirs": sources,
            "tests_target": tests_dir.name if tests_dir is not None else None,
            "selected_tests": selected_tests,
            "pytest_exit_code": pytest_exit_code,
            "partial": pytest_exit_code != 0 or mode == "fast",
            "strict_pytest": effective_strict,
            "extra_pytest_args": extra_pytest_args or [],
            "initialized_code_graph": initialize,
            "coverage_config": str(config_path),
            "coverage_config_source": config_source,
            "coverage_data_file_policy": "temporary_directory_combined_then_deleted",
        },
        "environment": environment_metadata(),
    }
    _atomic_write_text(manifest_path, json.dumps(manifest, indent=2) + "\n")
    print(out)
    print(manifest_path)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--out", default=None)
    parser.add_argument("--source", action="append", default=None, help="Source root for --cov; repeatable")
    parser.add_argument("--no-initialize", action="store_true")
    parser.add_argument("--pytest-arg", action="append", default=[], help="Extra pytest argument; repeatable")
    parser.add_argument("--strict-pytest", action="store_true", help="Abort if target pytest exits nonzero")
    parser.add_argument(
        "--mode", choices=("fast", "safe"), default="safe",
        help="safe = full suite + strict + atomic; fast = targeted subset, partial allowed",
    )
    parser.add_argument("--lock-file", default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        generate_coverage_contexts(
            repo_dir=args.repo,
            out_path=args.out,
            initialize=not args.no_initialize,
            extra_pytest_args=args.pytest_arg,
            source_dirs=args.source,
            strict_pytest=args.strict_pytest,
            mode=args.mode,
        )
    finally:
        if args.lock_file:
            try:
                Path(args.lock_file).unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    main()
