"""Route tracing over boundary profiles and the call graph."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from infra.code_intel.ontology_builder import build_ontology
from infra.code_intel.route_tracer import parse_route_target, trace_http_route


def _make_route_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "frontend" / "src").mkdir(parents=True)
    (repo / "app" / "main.py").write_text(
        "from fastapi import FastAPI\n\napp = FastAPI()\n\n"
        "def fetch_db(user_id):\n"
        "    return {'id': user_id}\n\n"
        "def load_user(user_id):\n"
        "    return fetch_db(user_id)\n\n"
        '@app.get("/users/{user_id}")\n'
        "def get_user(user_id):\n"
        "    return load_user(user_id)\n\n"
        '@app.post("/users")\n'
        "def create_user(name):\n"
        "    return {'name': name}\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "api.ts").write_text(
        "export async function loadUser(id: string) {\n"
        "  return fetch(`/users/${id}`);\n"
        "}\n",
        encoding="utf-8",
    )
    return repo


def test_parse_route_target():
    assert parse_route_target("GET /users/{user_id}") == ("GET", "/users/{param}")
    assert parse_route_target("/users/42", "post") == ("POST", "/users/42")
    with pytest.raises(ValueError):
        parse_route_target("/users", "TRACE")


def test_trace_http_route_matches_handler_callers_and_downstream(tmp_path: Path):
    repo = _make_route_repo(tmp_path)
    graph = build_ontology(str(repo))

    data = trace_http_route(graph, str(repo), "GET /users/42", max_depth=2)
    assert data["found"] is True
    assert data["profile_source"] == "computed"
    assert data["total_matches"] == 1
    match = data["matches"][0]
    assert match["method"] == "GET"
    assert match["match_type"] == "parameterized"
    assert match["handler"]["file"] == "app/main.py"
    assert match["handler"]["symbol"] == "get_user"
    assert match["handler"]["node_id"]
    assert any(caller["file"] == "frontend/src/api.ts" for caller in match["callers"])
    downstream = {call["name"]: call for call in match["downstream_calls"]}
    assert downstream["load_user"]["depth"] == 1
    assert downstream["fetch_db"]["depth"] == 2

    shallow = trace_http_route(graph, str(repo), "GET /users/42", max_depth=1)
    names = {call["name"] for call in shallow["matches"][0]["downstream_calls"]}
    assert "load_user" in names
    assert "fetch_db" not in names

    post = trace_http_route(graph, str(repo), "POST /users")
    assert post["matches"][0]["handler"]["symbol"] == "create_user"


def test_trace_http_route_not_found_returns_suggestions(tmp_path: Path):
    repo = _make_route_repo(tmp_path)
    graph = build_ontology(str(repo))
    missing = trace_http_route(graph, str(repo), "DELETE /users/42")
    assert missing["found"] is False
    assert missing["matches"] == []
    assert missing["suggestions"]
    assert any(item["path"] == "/users/{param}" for item in missing["suggestions"])


def test_mcp_trace_route_tool_uses_on_demand_profiles(tmp_path: Path, monkeypatch):
    import app.mcp_server_full as srv

    repo = _make_route_repo(tmp_path)
    graph = build_ontology(str(repo))
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_get_ontology", lambda force=False: graph)
    monkeypatch.setattr(srv, "_ROUTE_PROFILE_CACHE", None)
    result = json.loads(asyncio.run(srv.trace_route("GET /users/123")))
    assert result["found"] is True
    assert result["matches"][0]["handler"]["symbol"] == "get_user"
    assert result["matches"][0]["callers"]
