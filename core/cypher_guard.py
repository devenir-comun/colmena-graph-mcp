"""Pure domain guard for read-only Cypher queries shared by all MCP gateways."""

from __future__ import annotations

import re

_WRITE_CLAUSE_RE = re.compile(
    r"\b(CREATE|MERGE|SET|DELETE|DETACH|DROP|ALTER|COPY|INSTALL|LOAD|"
    r"CALL|EXPORT|IMPORT|ATTACH|CHECKPOINT|VACUUM|REMOVE)\b"
)


def _strip_literals_and_comments(cypher: str) -> str:
    """Remove string literals and comments so keywords inside them are ignored."""
    out: list[str] = []
    i = 0
    n = len(cypher or "")
    while i < n:
        ch = cypher[i]
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                if quote != "`" and cypher[i] == "\\":
                    i += 2
                    continue
                if cypher[i] == quote:
                    if i + 1 < n and cypher[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(" ")
            continue
        if ch == "/" and i + 1 < n and cypher[i + 1] == "/":
            i += 2
            while i < n and cypher[i] not in "\r\n":
                i += 1
            out.append(" ")
            continue
        if ch == "/" and i + 1 < n and cypher[i + 1] == "*":
            i += 2
            end = cypher.find("*/", i)
            i = n if end == -1 else end + 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out).strip()


def validate_readonly_cypher(cypher: str) -> str | None:
    """Return an error string if `cypher` is not strictly read-only, else None."""
    cleaned = _strip_literals_and_comments(cypher)
    if not cleaned:
        return "Empty query"
    body = cleaned.rstrip().rstrip(";").rstrip()
    if ";" in body:
        return "Multiple statements are not allowed"
    query_upper = body.upper()
    if not (
        query_upper.startswith("MATCH")
        or query_upper.startswith("RETURN")
    ):
        return "Only MATCH/RETURN queries are allowed"
    if _WRITE_CLAUSE_RE.search(query_upper):
        return "Write/DDL/procedure Cypher clauses are blocked on read-only query_code_graph"
    return None
