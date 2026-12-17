"""Reliability tests: portable canonical IDs and exact storage parity."""

from __future__ import annotations

from pathlib import Path

import real_ladybug as lb

from infra.code_intel import build_ontology
from infra.code_intel.incremental_indexer import reindex_file
from infra.ladybug.blue_green import publish_blue_green, resolve_active_db
from scripts.initialize_and_index import main as full_index


def _write_repo(root: Path, crlf: bool = False) -> None:
    (root / "app").mkdir(parents=True)
    (root / "app" / "util.ts").write_text(
        "export function add(a: number, b: number): number { return a + b; }\n",
        encoding="utf-8", newline="\r\n" if crlf else "\n",
    )
    (root / "app" / "main.py").write_text(
        "from app.helper import helper\n\ndef run():\n    return helper()\n",
        encoding="utf-8", newline="\r\n" if crlf else "\n",
    )
    (root / "app" / "helper.py").write_text(
        "def helper():\n    return 1\n",
        encoding="utf-8", newline="\r\n" if crlf else "\n",
    )


def _graph_export(root: Path) -> dict:
    graph = build_ontology(str(root))
    nodes = sorted(
        (
            nid,
            str(node.get("type", "")),
            str(node.get("name", "")),
        )
        for nid, node in graph.nodes.items()
    )
    languages = sorted(
        (nid, str(node.get("language", "")))
        for nid, node in graph.nodes.items()
        if node.get("type") == "file"
    )
    edges = []
    for edge in graph.edges:
        etype = str(edge.get("type", ""))
        src, dst = str(edge.get("from", "")), str(edge.get("to", ""))
        if etype == "defined_in":
            src_type = graph.nodes.get(src, {}).get("type")
            if src_type == "function":
                edges.append(("defined_in_func", src, dst))
            elif src_type == "class":
                edges.append(("defined_in_class", src, dst))
        else:
            edges.append((etype, src, dst))
    return {"nodes": nodes, "languages": languages, "edges": sorted(edges)}


def _db_export(db_path: Path) -> dict:
    db = lb.Database(str(db_path), read_only=True)
    conn = lb.Connection(db)
    try:
        nodes: list[tuple[str, str, str]] = []
        languages: list[tuple[str, str]] = []
        for nid, name, language in conn.execute(
            "MATCH (f:CodeFile) RETURN f.id, f.name, f.language"
        ).get_all():
            nodes.append((str(nid), "file", str(name)))
            languages.append((str(nid), str(language or "")))
        for query, kind in (
            ("MATCH (f:CodeFunction) RETURN f.id, f.name", "function"),
            ("MATCH (c:CodeClass) RETURN c.id, c.name", "class"),
            ("MATCH (m:CodeModule) RETURN m.id, m.name", "module"),
        ):
            for nid, name in conn.execute(query).get_all():
                nodes.append((str(nid), kind, str(name)))
        edges: list[tuple[str, str, str]] = []
        for query, kind in (
            (
                "MATCH (f:CodeFile)-[:BELONGS_TO_MODULE]->(m:CodeModule) "
                "RETURN f.id, m.id",
                "belongs_to_module",
            ),
            (
                "MATCH (f:CodeFile)-[:CONTAINS_FUNCTION]->(fn:CodeFunction) "
                "RETURN fn.id, f.id",
                "defined_in_func",
            ),
            (
                "MATCH (f:CodeFile)-[:CONTAINS_CLASS]->(c:CodeClass) RETURN c.id, f.id",
                "defined_in_class",
            ),
            (
                "MATCH (a:CodeFunction)-[:FUNCTION_CALLS]->(b:CodeFunction) "
                "RETURN a.id, b.id",
                "calls",
            ),
            (
                "MATCH (a:CodeFile)-[:IMPORTS_FILE]->(b:CodeFile) RETURN a.id, b.id",
                "imports_file",
            ),
            (
                "MATCH (a:CodeFile)-[:DEPENDS_ON]->(b:CodeModule) RETURN a.id, b.id",
                "depends_on",
            ),
        ):
            for src, dst in conn.execute(query).get_all():
                edges.append((kind, str(src), str(dst)))
        return {
            "nodes": sorted(nodes),
            "languages": sorted(languages),
            "edges": sorted(edges),
        }
    finally:
        conn.close()
        db.close()


def test_symbol_ids_are_portable_across_roots_and_line_endings(tmp_path: Path):
    root_a = tmp_path / "a" / "repo"
    root_b = tmp_path / "b" / "nested" / "repo"
    _write_repo(root_a, crlf=False)
    _write_repo(root_b, crlf=True)
    assert _graph_export(root_a) == _graph_export(root_b)


def test_cold_incremental_and_blue_green_storage_parity(tmp_path: Path):
    repo = tmp_path / "repo"
    _write_repo(repo)
    expected_initial = _graph_export(repo)

    data = tmp_path / "data"
    data.mkdir()
    db_path = data / "core.lbug"
    full_index(db_path=str(db_path), root_dir=str(repo))
    assert _db_export(db_path) == expected_initial

    # Incremental edit must land on exactly the same graph as a fresh build.
    main_py = repo / "app" / "main.py"
    main_py.write_text(
        "from app.helper import helper\n\n"
        "def run():\n    return helper()\n\n"
        "def run_two():\n    return helper() + 1\n",
        encoding="utf-8",
    )
    reindex_file(str(main_py), root_dir=str(repo), db_path=str(db_path))
    expected_edit = _graph_export(repo)
    assert _db_export(db_path) == expected_edit

    # Blue-Green publish from the active DB after another edit.
    main_py.write_text(
        "from app.helper import helper\n\n"
        "def run():\n    return helper()\n\n"
        "def run_two():\n    return helper() + 2\n\n"
        "def run_three():\n    return helper() + 3\n",
        encoding="utf-8",
    )
    result = publish_blue_green(
        changed_files=[str(main_py)], root_dir=str(repo), data_dir=str(data)
    )
    assert result["published"] is True
    active = Path(resolve_active_db(str(data)))
    assert _db_export(active) == _graph_export(repo)
