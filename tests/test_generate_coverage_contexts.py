"""Provenance tests for same-revision coverage-context generation."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

import scripts.generate_coverage_contexts as generator


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_discover_source_dirs_supports_src_layout_and_skips_tests(tmp_path: Path):
    from scripts.generate_coverage_contexts import discover_source_dirs

    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_pkg.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    assert discover_source_dirs(tmp_path) == ["src/pkg"]

    flat = tmp_path / "flat"
    (flat / "pkg").mkdir(parents=True)
    (flat / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    assert discover_source_dirs(flat) == ["pkg"]


def test_strict_pytest_aborts_on_target_failure(tmp_path: Path, monkeypatch):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "a.py").write_text("x = 1\n", encoding="utf-8")

    def failing_run(command: list[str], *, cwd: Path, env: dict[str, str]) -> None:
        if "pytest" in command:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(generator, "_run", failing_run)
    with pytest.raises(subprocess.CalledProcessError):
        generator.generate_coverage_contexts(
            repo_dir=str(tmp_path),
            out_path="data/coverage_contexts.json",
            initialize=False,
            strict_pytest=True,
        )


def test_manifest_separates_source_state_from_generated_outputs(tmp_path: Path, monkeypatch):
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "bench@example.invalid")
    _git(tmp_path, "config", "user.name", "Benchmark")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "base")

    commands: list[list[str]] = []
    envs: list[dict[str, str]] = []

    def fake_run(command: list[str], *, cwd: Path, env: dict[str, str]) -> None:
        commands.append(command)
        envs.append(dict(env))
        if "json" in command and "coverage" in command:
            out = Path(command[command.index("-o") + 1])
            out.write_text('{"files": {}}\n', encoding="utf-8")

    monkeypatch.setattr(generator, "_run", fake_run)
    manifest = generator.generate_coverage_contexts(
        repo_dir=str(tmp_path),
        out_path="data/coverage_contexts.json",
        initialize=False,
    )

    assert manifest["git"]["dirty"] is False
    assert manifest["post_generation_git"]["dirty"] is True
    assert len(manifest["source_tree_sha256"]) == 64
    assert len(manifest["coverage_json"]["sha256"]) == 64
    assert manifest["generation"]["coverage_data_file_policy"] == (
        "temporary_directory_combined_then_deleted"
    )
    pytest_command = next(cmd for cmd in commands if "pytest" in cmd)
    assert "--cov=config" not in pytest_command
    assert "--cov=config" not in manifest["generation"]["command"]
    assert "--cov=app" in pytest_command
    assert manifest["generation"]["source_dirs"] == ["app"]
    assert manifest["coverage_json"]["format"] == "colmena.test_line_coverage.v2"
    assert manifest["generation"]["partial"] is False
    assert any(env.get("COVERAGE_CORE") == "ctrace" for env in envs)
    written = json.loads(Path(manifest["coverage_json"]["path"]).read_text(encoding="utf-8"))
    assert written["kind"] == "colmena.test_line_coverage"
    assert written["schema_version"] == 2


def test_end_to_end_dynamic_contexts_are_generated_and_loaded(tmp_path: Path):
    from infra.code_intel.test_selector import load_line_coverage_from_json

    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "test_calc.py").write_text(
        "from app.calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    manifest = generator.generate_coverage_contexts(
        repo_dir=str(tmp_path),
        out_path="data/coverage_contexts.json",
        initialize=False,
    )
    assert manifest["generation"]["pytest_exit_code"] == 0
    assert manifest["generation"]["partial"] is False
    assert manifest["coverage_json"]["format"] == "colmena.test_line_coverage.v2"
    line_cov = load_line_coverage_from_json(manifest["coverage_json"]["path"])
    assert "app/calc.py" in line_cov
    assert any("tests/test_calc.py" in tests for tests in line_cov["app/calc.py"].values())


def test_end_to_end_src_layout_imports_local_package(tmp_path: Path):
    from infra.code_intel.test_selector import load_line_coverage_from_json

    (tmp_path / "src" / "mypkg").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "mypkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "mypkg" / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "test_calc.py").write_text(
        "from mypkg.calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    manifest = generator.generate_coverage_contexts(
        repo_dir=str(tmp_path),
        out_path="data/coverage_contexts.json",
        initialize=False,
    )
    assert manifest["generation"]["source_dirs"] == ["src/mypkg"]
    assert manifest["generation"]["pytest_exit_code"] == 0
    line_cov = load_line_coverage_from_json(manifest["coverage_json"]["path"])
    assert line_cov, "src-layout package should be imported from repo/src"
    assert any(path.endswith("mypkg/calc.py") for path in line_cov)
    calc_key = next(path for path in line_cov if path.endswith("mypkg/calc.py"))
    assert any(
        "tests/test_calc.py" in tests for tests in line_cov[calc_key].values()
    )
