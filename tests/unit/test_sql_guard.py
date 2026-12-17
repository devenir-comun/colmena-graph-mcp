"""Read-only SQL guard tests: no file access, no multi-statement, no DDL/DML."""

from __future__ import annotations

import pytest

from core.sql_guard import validate_readonly_sql

ALLOWED = [
    "SELECT 1",
    "select count(*) from t",
    "SELECT a, b FROM t WHERE a > 1 ORDER BY b LIMIT 5;",
    "WITH x AS (SELECT 1 AS a) SELECT * FROM x",
    "SHOW TABLES",
    "DESCRIBE t",
    "EXPLAIN SELECT 1",
    "SELECT 'read_text(secret); drop' AS harmless_literal",
    "SELECT '--' AS literal",
    "SELECT 1 -- comment with ; CREATE TABLE ignored\n",
    "PRAGMA table_info('t')",
]

BLOCKED = [
    "SELECT * FROM read_text('.env')",
    "SELECT * FROM read_csv('x.csv')",
    "SELECT * FROM READ_PARQUET('x.parquet')",
    "SELECT * FROM \"read_text\"('.env')",
    "SELECT * FROM glob('*')",
    "SELECT 1; CREATE TABLE pwn(x INT)",
    "SELECT 1; SELECT 2",
    "CREATE TABLE t2 AS SELECT 1",
    "INSERT INTO t VALUES (1)",
    "DELETE FROM t",
    "DROP TABLE t",
    "COPY t TO 'out.csv'",
    "ATTACH 'other.db'",
    "INSTALL httpfs",
    "LOAD httpfs",
    "PRAGMA enable_external_access",
    "SET enable_external_access=true",
    "SELECT getenv('OPENCODE_API_KEY')",
    "WITH x AS (SELECT * FROM read_text('.env')) SELECT * FROM x",
    "SELECT 1 /* ; */ ; DROP TABLE t",
    "SELECT '--'; DROP TABLE t",
    "SELECT '/*'; ATTACH 'other.db'",
    "SELECT 1; DROP TABLE t",
    "WITH x AS (SELECT E'\\'' AS s) SELECT * FROM read_text('.env')",
    "WITH x AS (SELECT E'\\'' AS s) SELECT 1; COPY (SELECT 'x') TO 'out.txt'",
    "SELECT * FROM 'secret.csv'",
    "SELECT * FROM \"secret.csv\"",
    "DESCRIBE SELECT * FROM 'https://example.com/x.csv'",
    "SELECT * FROM read_text($$ignored$$)",
    "",
    "   ",
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed(sql):
    assert validate_readonly_sql(sql) is None


@pytest.mark.parametrize("sql", BLOCKED)
def test_blocked(sql):
    assert validate_readonly_sql(sql) is not None
