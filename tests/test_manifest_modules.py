"""Manifest-driven module identity: Rust crates, Go modules, JS packages."""

from pathlib import Path

from infra.code_intel.ontology_builder import build_ontology


def _file_modules(root: Path) -> dict[str, str]:
    graph = build_ontology(str(root))
    return {
        str(n["name"]): str(n.get("module", ""))
        for n in graph.nodes.values()
        if n.get("type") == "file"
    }


def test_rust_files_use_cargo_package_names(tmp_path: Path):
    (tmp_path / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["crates/a", "crates/b"]\n', encoding="utf-8"
    )
    for crate_dir, pkg in (("a", "alpha-pkg"), ("b", "beta-pkg")):
        crate = tmp_path / "crates" / crate_dir
        (crate / "src").mkdir(parents=True)
        (crate / "Cargo.toml").write_text(
            f'[package]\nname = "{pkg}"\nversion = "0.1.0"\n', encoding="utf-8"
        )
        (crate / "src" / "lib.rs").write_text("pub fn f() {}\n", encoding="utf-8")
    modules = _file_modules(tmp_path)
    assert modules["crates/a/src/lib.rs"] == "alpha-pkg"
    assert modules["crates/b/src/lib.rs"] == "beta-pkg"


def test_go_files_use_module_path(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.com/proj\n\ngo 1.22\n", encoding="utf-8")
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "a.go").write_text("package pkg\n\nfunc A() {}\n", encoding="utf-8")
    modules = _file_modules(tmp_path)
    assert modules["pkg/a.go"] == "example.com/proj"


def test_ts_files_use_package_json_name(tmp_path: Path):
    (tmp_path / "package.json").write_text('{"name": "@scope/web"}\n', encoding="utf-8")
    src = tmp_path / "src"
    src.mkdir()
    (src / "index.ts").write_text("export function f() {}\n", encoding="utf-8")
    modules = _file_modules(tmp_path)
    assert modules["src/index.ts"] == "@scope/web"


def test_bom_cargo_toml_still_yields_package_name(tmp_path: Path):
    crate = tmp_path / "crates" / "bom"
    (crate / "src").mkdir(parents=True)
    (crate / "Cargo.toml").write_text(
        '[package]\nname = "bom-pkg"\nversion = "0.1.0"\n', encoding="utf-8-sig"
    )
    (crate / "src" / "lib.rs").write_text("pub fn f() {}\n", encoding="utf-8")
    modules = _file_modules(tmp_path)
    assert modules["crates/bom/src/lib.rs"] == "bom-pkg"


def test_python_module_naming_unchanged(tmp_path: Path):
    pkg = tmp_path / "mypkg"
    pkg.mkdir()
    (pkg / "mod.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    modules = _file_modules(tmp_path)
    assert modules["mypkg/mod.py"] == "mypkg"
