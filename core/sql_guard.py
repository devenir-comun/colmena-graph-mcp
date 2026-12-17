"""Pure domain guard for read-only DuckDB SQL exposed through MCP.

DuckDB SELECTs can read arbitrary files (read_text/read_csv/glob/replacement scans)
and a single execute() call runs several statements, so a `startswith("SELECT")`
check is not a security boundary. This guard is an allow-list on the first keyword
plus a deny-list on file/system access, evaluated after stripping SQL comments and
string literals with a single-pass scanner (including E'...' escape strings and
dollar-quoted strings, so quote parity cannot be desynchronized).
"""

from __future__ import annotations

import re

_ALLOWED_FIRST = ("SELECT", "WITH", "SHOW", "DESCRIBE", "EXPLAIN", "PRAGMA")
_SAFE_PRAGMAS = ("TABLE_INFO", "SHOW_TABLES", "DATABASE_SIZE", "TABLE_STORAGE_INFO")

_DENY_RE = re.compile(
    r"\b("
    r"READ_\w+|\w+_SCAN|PARQUET_\w+|GLOB|SNIFF_CSV|READ|"
    r"COPY|ATTACH|DETACH|INSTALL|LOAD|EXPORT|IMPORT|"
    r"CREATE|INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|REPLACE|MERGE|"
    r"SET|RESET|CALL|VACUUM|CHECKPOINT|"
    r"GETENV|CURRENT_SETTING|EXECUTE|PREPARE"
    r")\b"
)
# After normalization single-quoted strings are `''`, double-quoted identifiers keep
# their quotes. DuckDB replacement scans allow FROM 'file.csv' / FROM "file.csv".
_REPLACEMENT_SCAN_RE = re.compile(
    r"\b(?:FROM|JOIN)\s*(?:LATERAL\s*)?\(?\s*(?:''|\"[^\"]*\")"
)
_DOLLAR_TAG_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")


def _normalize(sql: str) -> str:
    """Strip SQL comments and replace literals in a single lexer pass."""
    out: list[str] = []
    i = 0
    n = len(sql or "")
    while i < n:
        ch = sql[i]
        # DuckDB/Postgres escape string: E'...' (backslash escapes the next char)
        if (
            ch in "Ee"
            and i + 1 < n
            and sql[i + 1] == "'"
            and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_"))
        ):
            i += 2
            while i < n:
                if sql[i] == "\\":
                    i += 2
                    continue
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append("''")
            continue
        if ch == "'":
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append("''")
            continue
        if ch == "$":
            match = _DOLLAR_TAG_RE.match(sql, i)
            if match:
                tag = match.group(0)
                end = sql.find(tag, match.end())
                i = n if end == -1 else end + len(tag)
                out.append("''")
                continue
        if ch == '"':
            start = i
            i += 1
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(sql[start:i])
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] not in "\r\n":
                i += 1
            out.append(" ")
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            end = sql.find("*/", i)
            i = n if end == -1 else end + 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out).strip()


def validate_readonly_sql(sql: str) -> str | None:
    """Return an error string if `sql` is not a single, read-only, file-free statement."""
    s = _normalize(sql)
    if not s:
        return "Empty query"
    body = s.rstrip().rstrip(";").rstrip()
    if ";" in body:
        return "Multiple statements are not allowed"
    upper = body.upper()
    first = upper.split(None, 1)[0]
    if first not in _ALLOWED_FIRST:
        return "Only SELECT/WITH/SHOW/DESCRIBE/EXPLAIN/PRAGMA queries are allowed"
    if first == "PRAGMA":
        rest = upper.split(None, 1)[1] if len(upper.split(None, 1)) > 1 else ""
        if not rest.lstrip().startswith(_SAFE_PRAGMAS):
            return "Only table_info/show_tables/database_size/table_storage_info pragmas are allowed"
        return None
    if _REPLACEMENT_SCAN_RE.search(upper):
        return "External file/URL replacement scans are blocked"
    if _DENY_RE.search(upper):
        return "Query uses file access, DDL/DML or system functions, which are blocked"
    return None
