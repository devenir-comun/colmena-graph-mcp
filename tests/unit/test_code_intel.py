"""Unit tests for infra/code_intel modules."""

import sys



sys.path.insert(0, '.')


class TestASTParser:
    def test_import(self):
        from infra.code_intel.ast_parser import parse_file, find_all_py_files, detect_language
        assert parse_file is not None
        assert find_all_py_files is not None
        assert detect_language is not None

    def test_detect_language_python(self):
        from infra.code_intel.ast_parser import detect_language
        assert detect_language("test.py") == "python"

    def test_detect_language_unknown(self):
        from infra.code_intel.ast_parser import detect_language
        assert detect_language("test.xyz") == "unknown"

    def test_find_all_py_files(self, tmp_path):
        from infra.code_intel.ast_parser import find_all_py_files
        (tmp_path / "a.py").write_text("")
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "b.py").write_text("")
        files = find_all_py_files(str(tmp_path))
        assert len(files) == 2
        assert any("a.py" in f for f in files)

    def test_parse_file(self, tmp_path):
        from infra.code_intel.ast_parser import parse_file
        f = tmp_path / "test.py"
        f.write_text("def foo():\n    pass\n")
        result = parse_file(str(f))
        assert result is not None
        assert len(result.functions) > 0
        assert result.functions[0].name == "foo"


class TestOntologyBuilder:
    def test_import(self):
        from infra.code_intel import build_ontology, OntologyGraph
        assert build_ontology is not None
        assert OntologyGraph is not None

    def test_build_small(self, tmp_path):
        from infra.code_intel import build_ontology
        (tmp_path / "mod.py").write_text("x = 1\n")
        graph = build_ontology(str(tmp_path), max_files=5)
        assert graph.node_count > 0
        assert graph.edge_count >= 0

    def test_build_empty_dir(self, tmp_path):
        from infra.code_intel import build_ontology
        graph = build_ontology(str(tmp_path), max_files=5)
        assert graph.node_count == 0


class TestImpactAnalyzer:
    def test_import(self):
        from infra.code_intel import analyze_impact
        assert analyze_impact is not None

    def test_analyze_on_graph(self, tmp_path):
        from infra.code_intel import build_ontology, analyze_impact
        (tmp_path / "mod.py").write_text("def foo():\n    pass\n")
        graph = build_ontology(str(tmp_path), max_files=5)
        impact = analyze_impact(graph, "foo")
        assert impact.risk_level in ("none", "low", "medium", "high", "critical")
