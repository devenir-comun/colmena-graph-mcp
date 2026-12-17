"""Tests for real import resolution: tsconfig/barrels, go.mod, Cargo.toml."""

from __future__ import annotations

from pathlib import Path

from infra.code_intel import build_ontology
from infra.code_intel.ast_parser import parse_file


def test_typescript_type_aliases_enums_and_declare_functions(tmp_path: Path):
    path = tmp_path / "types.ts"
    path.write_text(
        "/** User id type. */\nexport type UserId = string;\n"
        "export type Result<T> =\n"
        "  | { ok: true; value: T }\n"
        "  | { ok: false };\n"
        "export enum Color { Red, Green }\n"
        "export declare function remoteCall(x: string): number;\n"
        "export interface Port { send(): void }\n",
        encoding="utf-8",
    )
    parsed = parse_file(str(path))
    class_names = {cls.name for cls in parsed.classes}
    assert {"UserId", "Result", "Color", "Port"} <= class_names
    user = next(cls for cls in parsed.classes if cls.name == "UserId")
    assert user.docstring == "User id type."
    assert user.line_start == 2 and user.line_end == 2
    result_type = next(cls for cls in parsed.classes if cls.name == "Result")
    assert result_type.line_end == 5
    assert [fn.name for fn in parsed.functions] == ["remoteCall"]


def test_typescript_arrow_const_function_expression_and_reexports(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "util.ts").write_text(
        "export function helper(): number { return 1; }\n", encoding="utf-8"
    )
    (tmp_path / "src" / "util2.ts").write_text(
        "export const other = 2;\n", encoding="utf-8"
    )
    (tmp_path / "src" / "app.ts").write_text(
        "export const add = (a: number, b: number): number => a + b;\n"
        "export const asyncFn = async <T>(x: T): Promise<T> => x;\n"
        "export const typed: (x: number) => number = (x) => x + 1;\n"
        "export const fnExpr = function (x: number) { return x; };\n"
        "export { helper } from './util';\n"
        "export * from './util2';\n",
        encoding="utf-8",
    )
    parsed = parse_file(str(tmp_path / "src" / "app.ts"))
    assert {fn.name for fn in parsed.functions} >= {
        "add", "asyncFn", "typed", "fnExpr",
    }
    edges = _file_edges(build_ontology(str(tmp_path)))
    assert ("src/app.ts", "src/util.ts") in edges
    assert ("src/app.ts", "src/util2.ts") in edges


def _file_edges(graph) -> set[tuple[str, str]]:
    names = {
        nid: str(node.get("name", ""))
        for nid, node in graph.nodes.items()
        if node.get("type") == "file"
    }
    return {
        (names.get(edge["from"], ""), names.get(edge["to"], ""))
        for edge in graph.edges
        if edge["type"] == "imports_file"
    }


def test_typescript_generic_function_parsing_and_local_calls(tmp_path: Path):
    path = tmp_path / "generics.ts"
    path.write_text(
        "function inner(x: number) { return x; }\n"
        "export function wrap<T>(x: T): T {\n"
        "  inner(x.value);\n"
        "  return x;\n"
        "}\n",
        encoding="utf-8",
    )
    parsed = parse_file(str(path))
    wrap = next(fn for fn in parsed.functions if fn.name == "wrap")
    assert "inner" in wrap.calls
    assert wrap.exported is True


def test_tsconfig_paths_baseurl_and_barrels(tmp_path: Path):
    (tmp_path / "src" / "core" / "ui").mkdir(parents=True)
    (tmp_path / "src" / "app").mkdir(parents=True)
    (tmp_path / "tsconfig.json").write_text(
        '{\n  // comments are tolerated\n  "compilerOptions": {\n'
        '    "baseUrl": ".",\n'
        '    "paths": {"@/*": ["src/*"], "@core": ["src/core/index.ts"],},\n'
        "  },\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "core" / "index.ts").write_text(
        "export * from './engine';\n", encoding="utf-8"
    )
    (tmp_path / "src" / "core" / "engine.ts").write_text(
        "export function startEngine(): number { return 1; }\n", encoding="utf-8"
    )
    (tmp_path / "src" / "core" / "ui" / "index.ts").write_text(
        "export const button = 1;\n", encoding="utf-8"
    )
    (tmp_path / "src" / "app" / "main.ts").write_text(
        "import { startEngine } from '@core';\n"
        "import { button } from '../core/ui';\n"
        "import { util } from 'src/util';\n"
        "import { far } from '@/far/mod';\n"
        "export function main() { return startEngine() + button + util() + far(); }\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "util.ts").write_text("export const util = () => 1;\n", encoding="utf-8")
    (tmp_path / "src" / "far" / "mod.ts").parent.mkdir(parents=True)
    (tmp_path / "src" / "far" / "mod.ts").write_text("export const far = () => 1;\n", encoding="utf-8")

    edges = _file_edges(build_ontology(str(tmp_path)))
    source = "src/app/main.ts"
    assert (source, "src/core/index.ts") in edges
    assert (source, "src/core/ui/index.ts") in edges
    assert (source, "src/util.ts") in edges
    assert (source, "src/far/mod.ts") in edges


def test_go_module_path_resolution_prefers_module_root(tmp_path: Path):
    (tmp_path / "internal" / "orders").mkdir(parents=True)
    (tmp_path / "internal" / "payments").mkdir(parents=True)
    (tmp_path / "other" / "internal" / "payments").mkdir(parents=True)
    (tmp_path / "go.mod").write_text("module example.com/project\n\ngo 1.23\n", encoding="utf-8")
    (tmp_path / "internal" / "orders" / "service.go").write_text(
        'package orders\nimport "example.com/project/internal/payments"\n'
        "func Run() { payments.Pay() }\n",
        encoding="utf-8",
    )
    (tmp_path / "internal" / "payments" / "pay.go").write_text(
        "package payments\nfunc Pay() {}\n", encoding="utf-8"
    )
    (tmp_path / "other" / "internal" / "payments" / "wrong.go").write_text(
        "package payments\nfunc Wrong() {}\n", encoding="utf-8"
    )
    edges = _file_edges(build_ontology(str(tmp_path)))
    assert ("internal/orders/service.go", "internal/payments/pay.go") in edges
    assert ("internal/orders/service.go", "other/internal/payments/wrong.go") not in edges


def test_rust_cargo_names_mod_and_workspace_imports(tmp_path: Path):
    (tmp_path / "crates" / "engine" / "src").mkdir(parents=True)
    (tmp_path / "crates" / "app" / "src").mkdir(parents=True)
    (tmp_path / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["crates/engine", "crates/app"]\n', encoding="utf-8"
    )
    (tmp_path / "crates" / "engine" / "Cargo.toml").write_text(
        '[package]\nname = "engine-core"\n[lib]\nname = "engine_core"\n',
        encoding="utf-8",
    )
    (tmp_path / "crates" / "engine" / "src" / "lib.rs").write_text(
        "pub mod math;\npub use crate::math::add;\n", encoding="utf-8"
    )
    (tmp_path / "crates" / "engine" / "src" / "math.rs").write_text(
        "pub fn add(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8"
    )
    (tmp_path / "crates" / "app" / "Cargo.toml").write_text(
        '[package]\nname = "app-cli"\n', encoding="utf-8"
    )
    (tmp_path / "crates" / "app" / "src" / "main.rs").write_text(
        "use engine_core::math::add;\nfn main() { let _ = add(1, 2); }\n",
        encoding="utf-8",
    )
    edges = _file_edges(build_ontology(str(tmp_path)))
    assert ("crates/engine/src/lib.rs", "crates/engine/src/math.rs") in edges
    assert ("crates/app/src/main.rs", "crates/engine/src/math.rs") in edges


def test_typescript_package_self_exports_and_workspace_packages(tmp_path: Path):
    (tmp_path / "packages" / "zod" / "src" / "v4" / "classic" / "tests").mkdir(
        parents=True
    )
    (tmp_path / "packages" / "zod" / "package.json").write_text(
        '{\n  "name": "zod",\n  "exports": {\n'
        '    "./v4": {\n'
        '      "@zod/source": "./src/v4/index.ts",\n'
        '      "import": "./v4/index.js",\n'
        "    },\n"
        "  },\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "packages" / "zod" / "src" / "v4" / "index.ts").write_text(
        "export const v4 = 1;\n", encoding="utf-8"
    )
    (tmp_path / "packages" / "zod" / "src" / "v4" / "classic" / "tests" / "validate.test.ts").write_text(
        'import * as z from "zod/v4";\nconsole.log(z.v4);\n', encoding="utf-8"
    )
    (tmp_path / "packages" / "core" / "src").mkdir(parents=True)
    (tmp_path / "packages" / "core" / "package.json").write_text(
        '{\n  "name": "@acme/core",\n  "exports": {"./*": "./src/*"},\n}\n',
        encoding="utf-8",
    )
    (tmp_path / "packages" / "core" / "src" / "math.ts").write_text(
        "export const add = (a: number, b: number) => a + b;\n",
        encoding="utf-8",
    )
    (tmp_path / "apps" / "web" / "src").mkdir(parents=True)
    (tmp_path / "apps" / "web" / "src" / "main.ts").write_text(
        'import { add } from "@acme/core/math";\nconsole.log(add(1, 2));\n',
        encoding="utf-8",
    )
    (tmp_path / "packages" / "plain" / "src").mkdir(parents=True)
    (tmp_path / "packages" / "plain" / "package.json").write_text(
        '{"name": "plain-lib"}\n', encoding="utf-8"
    )
    (tmp_path / "packages" / "plain" / "src" / "index.ts").write_text(
        "export const plain = 1;\n", encoding="utf-8"
    )
    (tmp_path / "apps" / "web" / "src" / "fallback.ts").write_text(
        'import { plain } from "plain-lib";\nconsole.log(plain);\n',
        encoding="utf-8",
    )

    edges = _file_edges(build_ontology(str(tmp_path)))
    assert (
        "packages/zod/src/v4/classic/tests/validate.test.ts",
        "packages/zod/src/v4/index.ts",
    ) in edges
    assert (
        "apps/web/src/main.ts",
        "packages/core/src/math.ts",
    ) in edges
    assert (
        "apps/web/src/fallback.ts",
        "packages/plain/src/index.ts",
    ) in edges
