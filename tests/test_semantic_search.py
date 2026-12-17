"""Tests for optional semantic search (injectable backend; no model download)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from infra.code_intel import search_symbols
from infra.code_intel.ontology_builder import build_ontology
from infra.code_intel.semantic_search import (
    SemanticSearchUnavailable,
    hybrid_search_symbols,
    semantic_search_symbols,
)


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "auth.py").write_text(
        'def authenticate_session(token):\n'
        '    """Validate the login session for a user."""\n'
        '    return bool(token)\n\n'
        'def render_invoice(order):\n'
        '    """Format a billing invoice PDF."""\n'
        '    return order\n',
        encoding="utf-8",
    )
    return repo


class _FakeEmbedder:
    def __init__(self) -> None:
        self.doc_calls = 0
        self.query_calls = 0

    @staticmethod
    def _vec(text: str) -> list[float]:
        low = text.lower()
        return [
            float(low.count("login") + low.count("session")),
            float(low.count("invoice") + low.count("billing")),
            float(low.count("database") + low.count("query")),
        ]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.doc_calls += 1
        return [self._vec(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        self.query_calls += 1
        return self._vec(text)


def test_semantic_search_ranks_by_meaning_and_caches_embeddings(tmp_path: Path):
    repo = _make_repo(tmp_path)
    graph = build_ontology(str(repo))
    embedder = _FakeEmbedder()
    cache_dir = tmp_path / "cache"

    hits = semantic_search_symbols(
        graph,
        "user login",
        limit=2,
        embed_documents=embedder.embed_documents,
        embed_query=embedder.embed_query,
        cache_dir=cache_dir,
    )
    assert hits[0]["name"] == "authenticate_session"
    assert hits[0]["semantic"] is True
    assert hits[0]["score"] == 1.0
    assert embedder.doc_calls == 1

    second = semantic_search_symbols(
        graph,
        "billing invoice",
        limit=1,
        embed_documents=embedder.embed_documents,
        embed_query=embedder.embed_query,
        cache_dir=cache_dir,
    )
    assert second[0]["name"] == "render_invoice"
    # Cached vectors avoid re-embedding documents.
    assert embedder.doc_calls == 1
    assert embedder.query_calls == 2


def test_hybrid_search_fuses_lexical_and_semantic(tmp_path: Path):
    repo = _make_repo(tmp_path)
    graph = build_ontology(str(repo))
    embedder = _FakeEmbedder()
    lexical = search_symbols(graph, "invoice", limit=5)
    assert lexical and lexical[0]["name"] == "render_invoice"

    hybrid = hybrid_search_symbols(
        graph,
        "invoice",
        limit=5,
        embed_documents=embedder.embed_documents,
        embed_query=embedder.embed_query,
    )
    top = hybrid[0]
    assert top["name"] == "render_invoice"
    assert "rrf_score" in top
    assert top.get("lexical_rank") == 1
    assert "semantic_rank" in top


def test_semantic_unavailable_returns_install_hint(monkeypatch):
    monkeypatch.setattr(
        "infra.code_intel.semantic_search._load_fastembed",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            SemanticSearchUnavailable(
                'semantic search requires the [semantic] extra (pip install "colmena-graph-mcp[semantic]")'
            )
        ),
    )
    from infra.code_intel.ontology_builder import OntologyGraph

    with pytest.raises(SemanticSearchUnavailable) as exc:
        semantic_search_symbols(OntologyGraph(), "hello")
    assert "colmena-graph-mcp[semantic]" in str(exc.value)


def test_mcp_search_code_semantic_mode_error_and_fake_backend(tmp_path: Path, monkeypatch):
    import app.mcp_server_full as srv
    import infra.code_intel.semantic_search as sem

    repo = _make_repo(tmp_path)
    graph = build_ontology(str(repo))
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_get_ontology", lambda force=False: graph)

    embedder = _FakeEmbedder()

    def fake_load(model_name: str, cache_dir: str | None = None):
        return embedder.embed_documents, embedder.embed_query

    monkeypatch.setattr(sem, "_load_fastembed", fake_load)
    monkeypatch.setattr(srv, "_data_dir", lambda: str(tmp_path / "data"))

    out = json.loads(asyncio.run(srv.search_code("user login", limit=2, mode="semantic")))
    assert out[0]["name"] == "authenticate_session"
    assert out[0]["semantic"] is True

    hybrid = json.loads(
        asyncio.run(srv.search_code("invoice", limit=2, mode="hybrid", compact=True))
    )
    assert hybrid[0]["name"] == "render_invoice"
    assert "rrf_score" in hybrid[0]

    bad = json.loads(asyncio.run(srv.search_code("x", mode="nope")))
    assert "error" in bad


def test_mcp_search_code_semantic_reports_missing_extra(tmp_path: Path, monkeypatch):
    import app.mcp_server_full as srv
    import infra.code_intel.semantic_search as sem

    repo = _make_repo(tmp_path)
    graph = build_ontology(str(repo))
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_get_ontology", lambda force=False: graph)
    monkeypatch.setattr(srv, "_data_dir", lambda: str(tmp_path / "data"))

    def unavailable(*args, **kwargs):
        raise sem.SemanticSearchUnavailable(
            f"semantic search requires the [semantic] extra ({sem.INSTALL_HINT})"
        )

    monkeypatch.setattr(sem, "_load_fastembed", unavailable)
    result: dict[str, Any] = json.loads(
        asyncio.run(srv.search_code("login", mode="semantic"))
    )
    assert "colmena-graph-mcp[semantic]" in result["error"]
    assert result["install"] == "pip install \"colmena-graph-mcp[semantic]\""
