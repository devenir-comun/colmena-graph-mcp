"""Read-only Cypher guard tests: graph queries only, writes/procedures blocked."""

from __future__ import annotations

import pytest

from core.cypher_guard import validate_readonly_cypher

ALLOWED = [
    "MATCH (n) RETURN n LIMIT 5",
    "match (n:CodeFunction) where n.name = 'x' return n",
    "RETURN 1",
    "  MATCH (a)-[:FUNCTION_CALLS]->(b) RETURN a.name, b.name  ",
    "MATCH (n:T) WHERE n.name = 'SET' RETURN n",
    "MATCH (n:T) RETURN n // comment DELETE",
    "MATCH (n:T) RETURN n AS `a//b`",
    "MATCH (n:T) RETURN n AS `a;b`",
    "MATCH (n:T) WHERE n.name = 'x;y' RETURN n",
    "MATCH (n:T) RETURN n;",
]

BLOCKED = [
    "",
    "CREATE (n:CodeFunction {id: 'x'})",
    "MATCH (n) SET n.name = 'pwn'",
    "MATCH (n) DELETE n",
    "MATCH (n) DETACH DELETE n",
    "MERGE (n:CodeFunction {id: 'x'})",
    "DROP TABLE x",
    "COPY x FROM 'file'",
    "INSTALL httpfs",
    "LOAD httpfs",
    "CALL db.labels()",
    "CALL { MATCH (n) RETURN n }",
    "SHOW TABLES",
    "MATCH (n) RETURN n; CREATE (x)",
    "MATCH (n:T) RETURN n; EXPORT DATABASE 'exported'",
    "MATCH (n:T) RETURN n; IMPORT DATABASE 'exported'",
    "MATCH (n:T) RETURN n; CHECKPOINT",
    "MATCH (n:T) RETURN n; VACUUM",
    "MATCH (n:T) RETURN n; ATTACH 'x'",
    "MATCH (n:T) RETURN n.id AS `a//b`; COPY (MATCH (n:T) RETURN n.id) TO 'x.csv'",
    "MATCH (n:T) RETURN n AS `a/*b`; EXPORT DATABASE 'exported'",
    "MATCH (n:T) RETURN n AS `a;b`; DELETE n",
    "MATCH (n:T) RETURN n.id AS `a//b`; CREATE (x:CodeFile)",
]


@pytest.mark.parametrize("query", ALLOWED)
def test_allowed(query):
    assert validate_readonly_cypher(query) is None


@pytest.mark.parametrize("query", BLOCKED)
def test_blocked(query):
    assert validate_readonly_cypher(query) is not None
