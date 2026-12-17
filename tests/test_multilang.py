"""Tests for Rust and TS/JS multi-language parsing and dependency edges."""

from __future__ import annotations

import json
from pathlib import Path

from infra.code_intel import build_ontology
from infra.code_intel.ast_parser import (
    find_all_source_files,
    is_source_file,
    parse_file,
)


def _file_edges(graph, edge_type: str) -> set[tuple[str, str]]:
    names = {
        nid: str(node.get("name", ""))
        for nid, node in graph.nodes.items()
        if node.get("type") == "file"
    }
    return {
        (names.get(edge["from"], ""), names.get(edge["to"], ""))
        for edge in graph.edges
        if edge["type"] == edge_type
    }


def test_rust_parser_extracts_functions_methods_calls_imports_and_docs(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "crates" / "engine" / "src").mkdir(parents=True)
    (root / "crates" / "engine" / "src" / "helper.rs").write_text(
        "/// Adds one.\npub fn helper(x: i32) -> i32 {\n    x + 1\n}\n",
        encoding="utf-8",
    )
    (root / "crates" / "engine" / "src" / "model.rs").write_text(
        "pub struct Engine {\n    pub n: i32,\n}\n\n"
        "impl Engine {\n"
        "    /// Run engine.\n"
        "    pub fn run(&self) -> i32 {\n"
        "        helper(self.n)\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "crates" / "engine" / "src" / "lib.rs").write_text(
        "//! Engine crate.\n"
        "mod helper;\nmod model;\n"
        "use crate::helper::helper;\n\n"
        "pub fn top() -> i32 {\n    helper(1)\n}\n",
        encoding="utf-8",
    )

    helper = parse_file(str(root / "crates" / "engine" / "src" / "helper.rs"))
    assert helper.language == "rust"
    assert helper.functions[0].name == "helper"
    assert helper.functions[0].docstring == "Adds one."

    lib = parse_file(str(root / "crates" / "engine" / "src" / "lib.rs"))
    assert lib.docstring == "Engine crate."
    assert {imp.module for imp in lib.imports} >= {
        "self::helper", "self::model", "crate::helper::helper",
    }

    model = parse_file(str(root / "crates" / "engine" / "src" / "model.rs"))
    assert model.classes[0].name == "Engine"
    assert model.classes[0].methods == ["run"]
    assert model.functions[0].qualname == "Engine::run"
    assert model.functions[0].calls == ["helper"]

    graph = build_ontology(str(root))
    files = {n["name"]: n for n in graph.nodes.values() if n.get("type") == "file"}
    assert files["crates/engine/src/helper.rs"]["language"] == "rust"
    assert ("crates/engine/src/lib.rs", "crates/engine/src/helper.rs") in _file_edges(
        graph, "imports_file"
    )
    fn_names = {n["name"] for n in graph.nodes.values() if n.get("type") == "function"}
    assert {"helper", "run", "top"} <= fn_names
    assert [m.name for m in graph.modules] == ["crates/engine"]


def test_typescript_parser_extracts_class_methods_calls_and_relative_imports(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "util.ts").write_text(
        "export function add(a: number, b: number): number {\n  return a + b;\n}\n",
        encoding="utf-8",
    )
    (root / "app" / "service.ts").write_text(
        "import { add } from './util';\n\n"
        "/** Service docs */\n"
        "export class Service {\n"
        "  run(): number {\n"
        "    return add(1, 2);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "app" / "arrow.js").write_text(
        "const double = (x) => x * 2;\nexport function useDouble() { return double(2); }\n",
        encoding="utf-8",
    )
    (root / "app" / "fallback.ts").write_text(
        "import { add } from './util.js';\n"
        "export const compute = async (x: number) => add(x, 1);\n",
        encoding="utf-8",
    )

    service = parse_file(str(root / "app" / "service.ts"))
    assert service.language == "typescript"
    assert service.imports[0].module == "./util"
    assert service.classes[0].name == "Service"
    assert service.classes[0].docstring == "Service docs"
    assert service.classes[0].methods == ["run"]
    assert service.functions[0].qualname == "Service.run"
    assert service.functions[0].calls == ["add"]

    arrow = parse_file(str(root / "app" / "arrow.js"))
    assert arrow.language == "javascript"
    assert {fn.name for fn in arrow.functions} == {"double", "useDouble"}

    graph = build_ontology(str(root))
    languages = {
        n["name"]: n["language"]
        for n in graph.nodes.values()
        if n.get("type") == "file"
    }
    assert languages["app/service.ts"] == "typescript"
    assert languages["app/arrow.js"] == "javascript"
    assert ("app/service.ts", "app/util.ts") in _file_edges(graph, "imports_file")
    # TypeScript ESM imports often use .js specifiers that map to .ts files.
    assert ("app/fallback.ts", "app/util.ts") in _file_edges(graph, "imports_file")


def test_go_parser_extracts_struct_methods_calls_and_imports(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "pkg" / "model").mkdir(parents=True)
    (root / "pkg" / "server").mkdir(parents=True)
    (root / "cmd" / "app").mkdir(parents=True)
    (root / "pkg" / "model" / "engine.go").write_text(
        "package model\n\n// Engine model.\ntype Engine struct {\n\tName string\n}\n\n"
        "func (e *Engine) Run() error {\n\te.Start()\n\treturn nil\n}\n\n"
        "func (e *Engine) Start() {}\n",
        encoding="utf-8",
    )
    (root / "pkg" / "server" / "handler.go").write_text(
        "package server\n\n"
        'import "example.com/proj/pkg/model"\n\n'
        "type Handler struct{}\n\n"
        "func NewHandler() *Handler {\n\treturn &Handler{}\n}\n\n"
        "func (h *Handler) Serve() {\n\th.helper()\n}\n\n"
        "func (h *Handler) helper() {}\n",
        encoding="utf-8",
    )
    (root / "cmd" / "app" / "main.go").write_text(
        "package main\n\n"
        "import (\n\t\"fmt\"\n\t\"example.com/proj/pkg/server\"\n)\n\n"
        "func main() {\n\ts := server.NewHandler()\n\ts.Serve()\n\tfmt.Println(\"ok\")\n}\n",
        encoding="utf-8",
    )

    engine = parse_file(str(root / "pkg" / "model" / "engine.go"))
    assert engine.language == "go"
    assert engine.classes[0].name == "Engine"
    assert engine.classes[0].methods == ["Run", "Start"]
    run_fn = next(fn for fn in engine.functions if fn.name == "Run")
    assert run_fn.qualname == "Engine.Run"
    assert "Start" in run_fn.calls
    assert run_fn.docstring == ""

    handler = parse_file(str(root / "pkg" / "server" / "handler.go"))
    assert handler.imports[0].module == "example.com/proj/pkg/model"
    assert [c.name for c in handler.classes] == ["Handler"]
    assert handler.classes[0].methods == ["Serve", "helper"]

    main_file = parse_file(str(root / "cmd" / "app" / "main.go"))
    assert {imp.module for imp in main_file.imports} == {
        "fmt", "example.com/proj/pkg/server",
    }

    graph = build_ontology(str(root))
    files = {
        n["name"]: n for n in graph.nodes.values() if n.get("type") == "file"
    }
    assert files["pkg/model/engine.go"]["language"] == "go"
    assert (
        "pkg/server/handler.go", "pkg/model/engine.go"
    ) in _file_edges(graph, "imports_file")
    assert (
        "cmd/app/main.go", "pkg/server/handler.go"
    ) in _file_edges(graph, "imports_file")


def test_cpp_parser_extracts_classes_functions_includes_calls_and_cuda(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "engine.hpp").write_text(
        "/** Engine header. */\nclass Engine {\npublic:\n    void run();\n};\n",
        encoding="utf-8",
    )
    (root / "src" / "util.hpp").write_text("int helper();\n", encoding="utf-8")
    (root / "src" / "util.cpp").write_text(
        '#include "util.hpp"\n\n// Helper impl.\n'
        "int helper() {\n    if (true) {\n        return 2;\n    }\n    return 0;\n}\n",
        encoding="utf-8",
    )
    (root / "src" / "engine.cpp").write_text(
        '#include "engine.hpp"\n#include "util.hpp"\n\n'
        "void Engine::run() {\n    helper();\n}\n",
        encoding="utf-8",
    )
    (root / "src" / "kernel.cu").write_text(
        '#include "util.hpp"\n\n'
        "__global__ void kernel(float* x) {\n    x[0] = 1.0f;\n}\n",
        encoding="utf-8",
    )

    header = parse_file(str(root / "src" / "engine.hpp"))
    assert header.language == "cpp"
    assert header.classes[0].name == "Engine"
    assert header.classes[0].docstring == "Engine header."

    engine = parse_file(str(root / "src" / "engine.cpp"))
    assert {imp.module for imp in engine.imports} == {"engine.hpp", "util.hpp"}
    run_fn = next(fn for fn in engine.functions if fn.name == "run")
    assert run_fn.qualname == "Engine::run"
    assert "helper" in run_fn.calls

    util = parse_file(str(root / "src" / "util.cpp"))
    helper = next(fn for fn in util.functions if fn.name == "helper")
    assert helper.docstring == "Helper impl."
    assert helper.complexity >= 1.0

    kernel = parse_file(str(root / "src" / "kernel.cu"))
    assert kernel.language == "cpp"
    assert [fn.name for fn in kernel.functions] == ["kernel"]

    graph = build_ontology(str(root))
    files = {
        n["name"]: n for n in graph.nodes.values() if n.get("type") == "file"
    }
    assert files["src/kernel.cu"]["language"] == "cpp"
    assert ("src/engine.cpp", "src/engine.hpp") in _file_edges(graph, "imports_file")
    assert ("src/engine.cpp", "src/util.hpp") in _file_edges(graph, "imports_file")
    assert ("src/util.cpp", "src/util.hpp") in _file_edges(graph, "imports_file")
    assert ("src/kernel.cu", "src/util.hpp") in _file_edges(graph, "imports_file")
    fn_names = {n["name"] for n in graph.nodes.values() if n.get("type") == "function"}
    assert {"run", "helper", "kernel"} <= fn_names


def test_java_parser_extracts_classes_methods_calls_and_package_imports(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "src" / "main" / "java" / "com" / "acme" / "util").mkdir(parents=True)
    (root / "src" / "main" / "java" / "com" / "acme").mkdir(parents=True, exist_ok=True)
    (root / "src" / "main" / "java" / "com" / "acme" / "util" / "Helper.java").write_text(
        "package com.acme.util;\n\n"
        "public class Helper {\n"
        "    // Help method.\n"
        "    public static void help() {}\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "src" / "main" / "java" / "com" / "acme" / "Service.java").write_text(
        "package com.acme;\n\n"
        "import com.acme.util.Helper;\n\n"
        "/** Service doc. */\n"
        "public class Service extends Base implements Runnable {\n"
        "    public void run() {\n"
        "        Helper.help();\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    service = parse_file(str(root / "src" / "main" / "java" / "com" / "acme" / "Service.java"))
    assert service.language == "java"
    assert service.imports[0].module == "com.acme.util.Helper"
    assert service.classes[0].name == "Service"
    assert service.classes[0].bases == ["Base", "Runnable"]
    assert service.classes[0].methods == ["run"]
    assert service.classes[0].docstring == "Service doc."
    assert service.functions[0].qualname == "Service.run"
    # Receiver preserved (Helper.help) so resolution prefers Helper's method.
    assert "Helper.help" in service.functions[0].calls

    graph = build_ontology(str(root))
    files = {n["name"]: n for n in graph.nodes.values() if n.get("type") == "file"}
    assert files["src/main/java/com/acme/Service.java"]["language"] == "java"
    assert (
        "src/main/java/com/acme/Service.java",
        "src/main/java/com/acme/util/Helper.java",
    ) in _file_edges(graph, "imports_file")


def test_kotlin_parser_extracts_classes_methods_and_expression_functions(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "src" / "com" / "acme" / "util").mkdir(parents=True)
    (root / "src" / "com" / "acme" / "util" / "Greet.kt").write_text(
        "package com.acme.util\n\n"
        "class Greet {\n"
        "    fun hello(): String = \"hi\"\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "src" / "com" / "acme" / "App.kt").write_text(
        "package com.acme\n\n"
        "import com.acme.util.Greet\n\n"
        "/** App doc. */\n"
        "class App {\n"
        "    fun run(): String {\n"
        "        return Greet().hello()\n"
        "    }\n"
        "}\n\n"
        "fun topLevel(x: Int) = x + 1\n",
        encoding="utf-8",
    )

    app = parse_file(str(root / "src" / "com" / "acme" / "App.kt"))
    assert app.language == "kotlin"
    assert app.imports[0].module == "com.acme.util.Greet"
    assert app.classes[0].name == "App"
    assert app.classes[0].methods == ["run"]
    assert app.classes[0].docstring == "App doc."
    fn_names = {fn.name for fn in app.functions}
    assert {"run", "topLevel"} <= fn_names
    top = next(fn for fn in app.functions if fn.name == "topLevel")
    assert top.line_start == top.line_end

    greet = parse_file(str(root / "src" / "com" / "acme" / "util" / "Greet.kt"))
    hello = next(fn for fn in greet.functions if fn.name == "hello")
    assert hello.line_start == hello.line_end

    graph = build_ontology(str(root))
    assert (
        "src/com/acme/App.kt",
        "src/com/acme/util/Greet.kt",
    ) in _file_edges(graph, "imports_file")


def test_csharp_parser_extracts_classes_methods_calls_and_usings(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "src" / "MyApp" / "Utils").mkdir(parents=True)
    (root / "src" / "MyApp" / "Services").mkdir(parents=True)
    (root / "src" / "MyApp" / "Utils" / "Helper.cs").write_text(
        "namespace MyApp.Utils;\n\n"
        "public static class Helper {\n"
        "    /// Help method.\n"
        "    public static void Help() {}\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "src" / "MyApp" / "Services" / "Service.cs").write_text(
        "using MyApp.Utils;\n"
        "using System;\n\n"
        "namespace MyApp.Services;\n\n"
        "public class Service : BaseService, IDisposable {\n"
        "    public void Run() {\n"
        "        Helper.Help();\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    service = parse_file(str(root / "src" / "MyApp" / "Services" / "Service.cs"))
    assert service.language == "csharp"
    assert {imp.module for imp in service.imports} == {"MyApp.Utils", "System"}
    assert service.classes[0].name == "Service"
    assert service.classes[0].bases == ["BaseService", "IDisposable"]
    assert service.classes[0].methods == ["Run"]
    assert service.functions[0].qualname == "Service.Run"
    assert "Helper.Help" in service.functions[0].calls

    helper = parse_file(str(root / "src" / "MyApp" / "Utils" / "Helper.cs"))
    help_fn = next(fn for fn in helper.functions if fn.name == "Help")
    assert help_fn.docstring == "Help method."

    graph = build_ontology(str(root))
    files = {n["name"]: n for n in graph.nodes.values() if n.get("type") == "file"}
    assert files["src/MyApp/Services/Service.cs"]["language"] == "csharp"
    assert (
        "src/MyApp/Services/Service.cs",
        "src/MyApp/Utils/Helper.cs",
    ) in _file_edges(graph, "imports_file")


def test_source_scanner_includes_rust_ts_go_cpp_java_kotlin_cs_and_skips_venv(tmp_path: Path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "b.rs").write_text("fn b() {}\n", encoding="utf-8")
    (tmp_path / "c.ts").write_text("export const c = 1;\n", encoding="utf-8")
    (tmp_path / "d.go").write_text("package d\nfunc D() {}\n", encoding="utf-8")
    (tmp_path / "e.cpp").write_text("int e() { return 1; }\n", encoding="utf-8")
    (tmp_path / "f.cu").write_text("__global__ void f() {}\n", encoding="utf-8")
    (tmp_path / "G.java").write_text("class G { void run() {} }\n", encoding="utf-8")
    (tmp_path / "H.kt").write_text("fun h() = 1\n", encoding="utf-8")
    (tmp_path / "I.cs").write_text("class I { void Run() {} }\n", encoding="utf-8")
    venv = tmp_path / ".venv-py312" / "lib"
    venv.mkdir(parents=True)
    (venv / "hidden.py").write_text("x = 2\n", encoding="utf-8")
    (venv / "hidden.rs").write_text("fn hidden() {}\n", encoding="utf-8")
    (venv / "hidden.cpp").write_text("int hidden() { return 0; }\n", encoding="utf-8")
    (venv / "hidden.java").write_text("class Hidden {}\n", encoding="utf-8")
    assert is_source_file("x.rs") and is_source_file("x.tsx") and is_source_file("x.cu")
    assert is_source_file("x.go") and is_source_file("x.java") and is_source_file("x.kt")
    assert is_source_file("x.kts") and is_source_file("x.cs") and not is_source_file("x.md")
    found = {Path(p).name for p in find_all_source_files(str(tmp_path))}
    assert found == {
        "a.py", "b.rs", "c.ts", "d.go", "e.cpp", "f.cu", "G.java", "H.kt", "I.cs",
    }


def test_mcp_source_fingerprint_reacts_to_rust_edits(tmp_path: Path, monkeypatch):
    import app.mcp_server_full as srv

    (tmp_path / "lib.rs").write_text("pub fn a() {}\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(tmp_path))
    first = srv._source_fingerprint()
    (tmp_path / "lib.rs").write_text("pub fn renamed_longer() {}\n", encoding="utf-8")
    second = srv._source_fingerprint()
    assert first != second


def test_mcp_health_reports_multilang_counts(tmp_path: Path, monkeypatch):
    import app.mcp_server_full as srv

    (tmp_path / "rs").mkdir()
    (tmp_path / "ts").mkdir()
    (tmp_path / "rs" / "main.rs").write_text("pub fn main() {}\n", encoding="utf-8")
    (tmp_path / "ts" / "ui.ts").write_text("export function render() {}\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(srv, "_ONTOLOGY_CACHE", None)
    monkeypatch.setattr(srv, "_ONTOLOGY_TS", 0.0)
    monkeypatch.setattr(srv, "_ONTOLOGY_FP_TS", 0.0)
    monkeypatch.setattr(srv, "_get_ladybug", lambda: None)
    import asyncio

    data = json.loads(asyncio.run(srv.get_code_stats()))
    assert data["total_files"] == 2
    assert len(data["modules"]) == 2
