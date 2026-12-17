"""Tests for opt-in cross-language boundary profiles and profile claims."""

from __future__ import annotations

import json
from pathlib import Path

import real_ladybug as lb

from infra.code_intel.boundary_profiles import extract_profile_data
from infra.code_intel.claim_verifier import verify_claim
from infra.code_intel.ontology_builder import build_ontology
from scripts.initialize_and_index import main as full_index


def _make_profile_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "frontend" / "src").mkdir(parents=True)
    (repo / "core").mkdir()
    (repo / "proto").mkdir()
    (repo / "worker").mkdir()
    (repo / "messaging").mkdir()

    (repo / "app" / "main.py").write_text(
        "from fastapi import FastAPI\n\napp = FastAPI()\n\n"
        '@app.get("/users/{user_id}")\n'
        "def get_user(user_id: str):\n"
        '    return {"id": user_id}\n',
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "api.ts").write_text(
        "export async function loadUser(id: string) {\n"
        "  return fetch(`/users/${id}`);\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "core" / "user_model.py").write_text(
        "class User:\n    pass\n", encoding="utf-8"
    )
    (repo / "openapi.json").write_text(
        json.dumps({
            "openapi": "3.0.0",
            "paths": {
                "/users/{user_id}": {
                    "get": {"operationId": "get_user", "responses": {"200": {}}},
                },
            },
            "components": {"schemas": {"User": {"type": "object"}}},
        }),
        encoding="utf-8",
    )
    (repo / "proto" / "order.proto").write_text(
        'syntax = "proto3";\npackage shop;\nmessage Order { string id = 1; }\n'
        "enum Status { NEW = 0; }\nservice Orders { rpc Get(Order) returns (Order); }\n",
        encoding="utf-8",
    )
    (repo / "worker" / "tasks.py").write_text(
        "@celery.task\ndef send_email(user_id):\n    return user_id\n",
        encoding="utf-8",
    )
    (repo / "worker" / "publisher.py").write_text(
        "def enqueue():\n    send_email.delay(1)\n", encoding="utf-8"
    )
    (repo / "messaging" / "pub.py").write_text(
        'async def pub(nc):\n    await nc.publish("orders.created", b"x")\n',
        encoding="utf-8",
    )
    (repo / "messaging" / "sub.ts").write_text(
        "export function subscribe(nc) {\n  nc.subscribe('orders.*');\n}\n",
        encoding="utf-8",
    )
    return repo


def test_profiles_extract_http_schemas_and_event_channels(tmp_path: Path):
    repo = _make_profile_repo(tmp_path)
    graph = build_ontology(str(repo))
    data = extract_profile_data(graph, repo, ["fastapi", "openapi", "event-bus"])
    boundaries = data["boundaries"]
    links = data["links"]

    assert data["stats"]["boundary_count"] >= 4
    endpoint_bounds = [b for b in boundaries if b["kind"] == "endpoint" and b["profile"] == "fastapi"]
    assert any(b["method"] == "GET" and b["path"] == "/users/{param}" for b in endpoint_bounds)
    schema_keys = {b["boundary_key"] for b in boundaries if b["kind"] == "schema"}
    assert {"User", "Order", "Status", "Orders"} <= schema_keys
    channel_keys = {b["boundary_key"] for b in boundaries if b["kind"] == "channel"}
    assert {"send_email", "orders.created", "orders.*"} <= channel_keys

    call_links = [
        link for link in links
        if link["role"] == "calls"
        and link["source_file"] == "frontend/src/api.ts"
    ]
    assert call_links
    assert any(link["confidence"] <= 0.85 for link in call_links)
    assert any(
        link["role"] == "defines" and link["source_file"] == "app/main.py"
        for link in links
    )
    assert any(
        link["role"] == "uses"
        and link["source_file"] == "core/user_model.py"
        and any(
            b["id"] == link["boundary_id"] and b["boundary_key"] == "User"
            for b in boundaries
        )
        for link in links
    )
    assert any(
        link["role"] == "publishes" and link["source_file"] == "worker/publisher.py"
        for link in links
    )
    assert any(
        link["role"] == "publishes" and link["source_file"] == "messaging/pub.py"
        for link in links
    )
    assert any(
        link["role"] == "subscribes" and link["source_file"] == "messaging/sub.ts"
        for link in links
    )


def test_profile_claims_verify_endpoints_channels_and_schemas(tmp_path: Path):
    repo = _make_profile_repo(tmp_path)
    graph = build_ontology(str(repo))
    data = extract_profile_data(graph, repo, ["fastapi", "openapi", "event-bus"])

    endpoint_exists = verify_claim(graph, "endpoint_exists", "GET /users/{user_id}", data)
    assert endpoint_exists["verified"] is True

    callers = verify_claim(graph, "endpoint_callers", "GET /users/{user_id}", data)
    assert callers["verified"] is True
    assert any("frontend/src/api.ts" in item for item in callers["evidence"])

    publishers = verify_claim(graph, "channel_publishers", "orders.created", data)
    assert publishers["verified"] is True
    assert any("messaging/pub.py" in item for item in publishers["evidence"])

    subscribers = verify_claim(graph, "channel_subscribers", "orders.created", data)
    assert subscribers["verified"] is True
    assert any("messaging/sub.ts" in item for item in subscribers["evidence"])

    schema_exists = verify_claim(graph, "schema_exists", "Order", data)
    assert schema_exists["verified"] is True
    schema_users = verify_claim(graph, "schema_users", "User", data)
    assert schema_users["verified"] is True
    assert any("core/user_model.py" in item for item in schema_users["evidence"])

    # Without profile data, claims fail closed instead of inventing evidence.
    no_profile = verify_claim(graph, "endpoint_exists", "GET /users/{user_id}", None)
    assert no_profile["verified"] is False


def test_cli_profile_persist_writes_additive_ladybug_tables(tmp_path: Path, capsys):
    from scripts import colmena_cli as cli

    repo = _make_profile_repo(tmp_path)
    (repo / ".colmena").mkdir()
    db_path = repo / ".colmena" / "core.lbug"
    full_index(db_path=str(db_path), root_dir=str(repo))
    capsys.readouterr()

    code = cli.main([
        "profile", "--path", str(repo), "--profile", "fastapi",
        "--persist", "--json",
    ])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["stats"]["boundary_count"] >= 1
    assert (repo / ".colmena" / "profiles.json").is_file()
    assert payload["persisted"]["links"] >= 1

    db = lb.Database(str(db_path), read_only=True)
    conn = lb.Connection(db)
    try:
        calls = conn.execute(
            "MATCH (f:CodeFile)-[r:CALLS_BOUNDARY]->(b:CodeBoundary {kind:'endpoint'}) "
            "RETURN f.name, b.method, b.path, b.symbol"
        ).get_all()
        assert any(
            row[0] == "frontend/src/api.ts"
            and row[1] == "GET"
            and row[2] == "/users/{param}"
            for row in calls
        )
        defines = conn.execute(
            "MATCH (f:CodeFile)-[r:DEFINES_BOUNDARY]->(b:CodeBoundary {profile_name:'fastapi'}) "
            "RETURN f.name, b.path"
        ).get_all()
        assert any(row[0] == "app/main.py" for row in defines)
    finally:
        conn.close()
        db.close()


def test_mcp_verify_claim_loads_profile_artifact(tmp_path: Path, monkeypatch):
    import asyncio
    import app.mcp_server_full as srv

    repo = _make_profile_repo(tmp_path)
    graph = build_ontology(str(repo))
    data = extract_profile_data(graph, repo, ["fastapi"])
    (repo / ".colmena").mkdir()
    (repo / ".colmena" / "profiles.json").write_text(
        json.dumps(data), encoding="utf-8"
    )
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_get_ontology", lambda force=False: graph)
    result = json.loads(asyncio.run(
        srv.verify_claim("endpoint_callers", "GET /users/{user_id}")
    ))
    assert result["verified"] is True
    assert any("frontend/src/api.ts" in item for item in result["evidence"])


def test_verify_callers_and_transitive_callers_claims(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "core.py").write_text("def leaf():\n    return 1\n", encoding="utf-8")
    (repo / "mid.py").write_text(
        "from core import leaf\n\ndef caller():\n    return leaf()\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text(
        "from mid import caller\n\ndef top():\n    return caller()\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(repo))

    has_callers = verify_claim(graph, "has_callers", "leaf")
    assert has_callers["verified"] is True
    assert any("mid.py" in item for item in has_callers["evidence"])

    no_callers = verify_claim(graph, "has_callers", "top")
    assert no_callers["verified"] is False

    trans = verify_claim(graph, "has_transitive_callers", "leaf")
    assert trans["verified"] is True
    assert len(trans["evidence"]) >= 1

    no_trans = verify_claim(graph, "no_transitive_callers", "top")
    assert no_trans["verified"] is True

    false_trans = verify_claim(graph, "no_transitive_callers", "leaf")
    assert false_trans["verified"] is False

    unknown = verify_claim(graph, "unknown_claim", "leaf")
    assert unknown["verdict"] == "UNKNOWN_CLAIM_TYPE"
