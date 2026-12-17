"""Opt-in cross-language boundary profiles (FastAPI/HTTP, OpenAPI/Protobuf, event bus)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, cast
from urllib.parse import urlsplit

from infra.code_intel.ast_parser import SOURCE_EXTENSIONS, _is_link_or_junction, is_skipped_dir, is_source_file

PROFILE_NAMES = ("fastapi", "openapi", "event-bus")
_ROLE_REL = {
    "defines": "DEFINES_BOUNDARY",
    "calls": "CALLS_BOUNDARY",
    "uses": "USES_BOUNDARY",
    "publishes": "PUBLISHES_BOUNDARY",
    "subscribes": "SUBSCRIBES_BOUNDARY",
}

_FASTAPI_DEC_RE = re.compile(
    r"@([A-Za-z_]\w*)\.(get|post|put|patch|delete|options|head)\(\s*['\"]([^'\"]+)['\"]",
    re.MULTILINE,
)
_ROUTER_PREFIX_RE = re.compile(
    r"([A-Za-z_]\w*)\s*=\s*(?:APIRouter|FastAPI)\([^)]*prefix\s*=\s*['\"]([^'\"]+)['\"]",
    re.DOTALL,
)
_DEF_AFTER_RE = re.compile(r"\n\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(")
_STRING_SPAN = r"(?:\"([^\"]+)\"|'([^']+)'|`([^`]+)`)"

_FETCH_RE = re.compile(r"\bfetch\(\s*" + _STRING_SPAN, re.DOTALL)
_AXIOS_RE = re.compile(r"\baxios\.(get|post|put|patch|delete)\(\s*" + _STRING_SPAN, re.DOTALL)
_REQUESTS_RE = re.compile(r"\brequests\.(get|post|put|patch|delete)\(\s*f?" + _STRING_SPAN, re.DOTALL)
_GO_HTTP_RE = re.compile(r"\bhttp\.(Get|Post|Head|PostForm)\(\s*\"([^\"]+)\"")
_REQWEST_GET_RE = re.compile(r"\breqwest::get\(\s*\"([^\"]+)\"")
_REQWEST_REQ_RE = re.compile(r"\.request\(\s*(?:reqwest::)?Method::([A-Z]+)\s*,\s*\"([^\"]+)\"")
_PUBLISH_RE = re.compile(r"\.(?:publish|Publish)\(\s*" + _STRING_SPAN, re.DOTALL)
_SUBSCRIBE_RE = re.compile(r"\.(?:subscribe|Subscribe)\(\s*" + _STRING_SPAN, re.DOTALL)
_CELERY_TASK_RE = re.compile(
    r"@([A-Za-z_]\w*)\.task\b(?:\(([^)]*)\))?|@shared_task\b(?:\(([^)]*)\))?"
)
_DEF_AFTER_SIMPLE_RE = re.compile(r"\n\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(")
_CELERY_CALL_RE = re.compile(r"\b([A-Za-z_]\w*)\.(?:delay|apply_async)\(")
_SEND_TASK_RE = re.compile(r"\bsend_task\(\s*" + _STRING_SPAN, re.DOTALL)


def _nid(prefix: str, value: str) -> str:
    return hashlib.md5(f"{prefix}:{value}".encode("utf-8")).hexdigest()[:12]


def _pick_string(match: re.Match[str], start_group: int) -> str:
    for group in range(start_group, match.re.groups + 1):
        value = match.group(group)
        if value:
            return value
    return ""


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _walk_profile_files(repo: Path) -> list[str]:
    files: list[str] = []
    allowed = set(SOURCE_EXTENSIONS) | {".proto", ".json"}
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = [
            name for name in dirnames
            if not is_skipped_dir(name) and not _is_link_or_junction(os.path.join(dirpath, name))
        ]
        for filename in filenames:
            path = Path(dirpath) / filename
            if path.suffix.lower() not in allowed or _is_link_or_junction(str(path)):
                continue
            files.append(path.relative_to(repo).as_posix())
    return sorted(files)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _normalize_path(path: str) -> str:
    value = path.strip()
    if "://" in value:
        value = urlsplit(value).path
    value = value.split("?", 1)[0].split("#", 1)[0] or "/"
    if not value.startswith("/"):
        value = "/" + value
    value = re.sub(r"/+", "/", value)
    if len(value) > 1 and value.endswith("/"):
        value = value[:-1]
    value = re.sub(r"\{[^}]+\}", "{param}", value)
    value = re.sub(r"\$\{[^}]+\}", "{param}", value)
    value = re.sub(r"(?<=/):[A-Za-z_]\w*", "{param}", value)
    return value


def _join_paths(prefix: str, path: str) -> str:
    if not prefix:
        return _normalize_path(path)
    return _normalize_path(prefix.rstrip("/") + "/" + path.lstrip("/"))


def _path_match(client_path: str, endpoint_path: str) -> tuple[bool, bool]:
    client_parts = _normalize_path(client_path).split("/")
    endpoint_parts = _normalize_path(endpoint_path).split("/")
    if len(client_parts) != len(endpoint_parts):
        return False, False
    parameterized = False
    for client_part, endpoint_part in zip(client_parts, endpoint_parts):
        if endpoint_part == "{param}":
            parameterized = True
            continue
        if client_part == "{param}":
            parameterized = True
            continue
        if client_part != endpoint_part:
            return False, False
    return True, parameterized


def _subject_matches(subject: str, pattern: str) -> bool:
    if subject == pattern:
        return True
    subject_parts = subject.split(".")
    pattern_parts = pattern.split(".")
    for index, token in enumerate(pattern_parts):
        if token == ">":
            return index < len(subject_parts)
        if index >= len(subject_parts):
            return False
        if token != "*" and token != subject_parts[index]:
            return False
    return len(pattern_parts) == len(subject_parts)


class _ProfileBuilder:
    def __init__(self, profile: str) -> None:
        self.profile = profile
        self.boundaries: dict[str, dict[str, Any]] = {}
        self.links: list[dict[str, Any]] = []
        self._link_keys: set[tuple[str, str, str]] = set()

    def add_boundary(
        self,
        kind: str,
        key: str,
        *,
        file: str = "",
        symbol: str = "",
        method: str = "",
        path: str = "",
        detail: str = "",
        confidence: float = 1.0,
    ) -> str:
        id_parts = [self.profile, kind, key]
        if kind != "channel":
            id_parts.extend([file, symbol])
        boundary_id = _nid("boundary", ":".join(id_parts))
        existing = self.boundaries.get(boundary_id)
        if existing is None:
            self.boundaries[boundary_id] = {
                "id": boundary_id,
                "kind": kind,
                "boundary_key": key,
                "profile": self.profile,
                "file": file,
                "symbol": symbol,
                "method": method,
                "path": path,
                "detail": detail,
                "confidence": round(confidence, 3),
            }
        elif not existing["file"] and file:
            existing.update({
                "file": file,
                "symbol": symbol,
                "method": method,
                "path": path,
                "detail": detail,
                "confidence": round(max(existing["confidence"], confidence), 3),
            })
        return boundary_id

    def add_link(
        self,
        source_file: str,
        boundary_id: str,
        role: str,
        confidence: float,
        evidence: str,
    ) -> None:
        if not source_file or not boundary_id:
            return
        key = (source_file, boundary_id, role)
        if key in self._link_keys:
            return
        self._link_keys.add(key)
        self.links.append({
            "source_file": source_file,
            "boundary_id": boundary_id,
            "role": role,
            "profile": self.profile,
            "confidence": round(confidence, 3),
            "evidence": evidence,
        })


def _find_fastapi_endpoints(repo: Path, py_files: list[str]) -> list[dict[str, Any]]:
    endpoints: list[dict[str, Any]] = []
    for rel in py_files:
        text = _read(repo / rel)
        prefixes = {match.group(1): match.group(2) for match in _ROUTER_PREFIX_RE.finditer(text)}
        for match in _FASTAPI_DEC_RE.finditer(text):
            obj, method, raw_path = match.group(1), match.group(2).upper(), match.group(3)
            tail = text[match.end():match.end() + 400]
            def_match = _DEF_AFTER_RE.search(tail)
            symbol = def_match.group(1) if def_match else ""
            path = _join_paths(prefixes.get(obj, ""), raw_path)
            endpoints.append({
                "method": method,
                "path": path,
                "raw_path": raw_path,
                "file": rel,
                "symbol": symbol,
                "line": _line_of(text, match.start()),
                "object": obj,
            })
    return endpoints


def _collect_http_calls(repo: Path, rel: str, text: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for match in _FETCH_RE.finditer(text):
        url = _pick_string(match, 1)
        if not url:
            continue
        tail = text[match.end():match.end() + 300]
        method_match = re.search(r"method\s*:\s*['\"]([A-Za-z]+)['\"]", tail)
        method = method_match.group(1).upper() if method_match else "GET"
        calls.append({
            "method": method, "path": _normalize_path(url), "line": _line_of(text, match.start()),
            "file": rel, "evidence": f"fetch('{url}')",
        })
    for regex, is_requests in ((_AXIOS_RE, False), (_REQUESTS_RE, True)):
        for match in regex.finditer(text):
            method = match.group(1).upper()
            url = _pick_string(match, 2)
            if not url:
                continue
            prefix = "requests" if is_requests else "axios"
            calls.append({
                "method": method, "path": _normalize_path(url), "line": _line_of(text, match.start()),
                "file": rel, "evidence": f"{prefix}.{method.lower()}('{url}')",
            })
    for match in _GO_HTTP_RE.finditer(text):
        method = "POST" if match.group(1) == "PostForm" else match.group(1).upper()
        url = match.group(2)
        calls.append({
            "method": method, "path": _normalize_path(url),
            "line": _line_of(text, match.start()), "file": rel,
            "evidence": f"http.{match.group(1)}('{url}')",
        })
    for match in _REQWEST_GET_RE.finditer(text):
        url = match.group(1)
        calls.append({
            "method": "GET", "path": _normalize_path(url),
            "line": _line_of(text, match.start()), "file": rel,
            "evidence": f"reqwest::get('{url}')",
        })
    for match in _REQWEST_REQ_RE.finditer(text):
        url = match.group(2)
        calls.append({
            "method": match.group(1).upper(), "path": _normalize_path(url),
            "line": _line_of(text, match.start()), "file": rel,
            "evidence": f"request(Method::{match.group(1)}, '{url}')",
        })
    return calls


def _extract_fastapi(repo: Path, files: list[str]) -> tuple[list[dict], list[dict], list[dict]]:
    builder = _ProfileBuilder("fastapi")
    py_files = [rel for rel in files if rel.endswith(".py")]
    endpoints = _find_fastapi_endpoints(repo, py_files)
    endpoint_records: list[tuple[dict[str, Any], str]] = []
    for endpoint in endpoints:
        key = f"{endpoint['method']} {endpoint['path']}"
        boundary_id = builder.add_boundary(
            "endpoint", key,
            file=endpoint["file"], symbol=endpoint["symbol"],
            method=endpoint["method"], path=endpoint["path"],
            detail=f"fastapi:{endpoint['object']}.{endpoint['method'].lower()}",
            confidence=1.0,
        )
        builder.add_link(
            endpoint["file"], boundary_id, "defines", 1.0,
            f"{endpoint['file']}:{endpoint['line']}: @{endpoint['object']}."
            f"{endpoint['method'].lower()}('{endpoint['raw_path']}')",
        )
        endpoint_records.append((endpoint, boundary_id))

    for rel in files:
        if not is_source_file(rel):
            continue
        text = _read(repo / rel)
        for call in _collect_http_calls(repo, rel, text):
            for endpoint, boundary_id in endpoint_records:
                if call["method"] != endpoint["method"]:
                    continue
                matched, parameterized = _path_match(call["path"], endpoint["path"])
                if not matched:
                    continue
                confidence = 0.95 if not parameterized and call["path"] == endpoint["path"] else 0.8
                builder.add_link(
                    call["file"], boundary_id, "calls", confidence,
                    f"{call['file']}:{call['line']}: {call['evidence']} -> "
                    f"{endpoint['method']} {endpoint['path']}",
                )
    return (
        list(builder.boundaries.values()),
        builder.links,
        [{"method": e["method"], "path": e["path"], "file": e["file"], "symbol": e["symbol"]}
         for e in endpoints],
    )


def _extract_openapi_proto(
    graph: Any, repo: Path, files: list[str],
) -> tuple[list[dict], list[dict], list[dict]]:
    builder = _ProfileBuilder("openapi")
    code_names: dict[str, set[str]] = {}
    for node in graph.nodes.values():
        if node.get("type") in {"class", "function"}:
            name = str(node.get("name", ""))
            file_name = str(node.get("file", "")).replace("\\", "/")
            if name and file_name:
                code_names.setdefault(name, set()).add(file_name)

    def add_schema(name: str, file_name: str, detail: str) -> str:
        boundary_id = builder.add_boundary(
            "schema", name, file=file_name, symbol=name, detail=detail, confidence=1.0
        )
        for code_file in sorted(code_names.get(name, set())):
            if code_file == file_name:
                continue
            builder.add_link(
                code_file, boundary_id, "uses", 0.85,
                f"{code_file}: symbol '{name}' matches {detail} in {file_name}",
            )
        return boundary_id

    schema_facts: list[dict[str, Any]] = []
    for rel in files:
        if not rel.lower().endswith(".proto"):
            continue
        text = _read(repo / rel)
        for match in re.finditer(r"^\s*(message|enum|service)\s+([A-Za-z_]\w*)", text, re.MULTILINE):
            kind, name = match.group(1), match.group(2)
            add_schema(name, rel, f"protobuf:{kind}")
            schema_facts.append({"name": name, "file": rel, "detail": f"protobuf:{kind}"})
        for match in re.finditer(r"^\s*import\s+\"([^\"]+)\"", text, re.MULTILINE):
            schema_facts.append({"name": match.group(1), "file": rel, "detail": "protobuf:import"})

    py_files = [rel for rel in files if rel.endswith(".py")]
    endpoint_facts = _find_fastapi_endpoints(repo, py_files)
    for rel in files:
        name_lower = Path(rel).name.lower()
        if not (rel.lower().endswith(".json") and ("openapi" in name_lower or "swagger" in name_lower)):
            continue
        try:
            payload = json.loads(_read(repo / rel))
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        components = payload.get("components")
        schemas = components.get("schemas") if isinstance(components, dict) else None
        if isinstance(schemas, dict):
            for schema_name in sorted(str(name) for name in schemas):
                add_schema(schema_name, rel, "openapi:schema")
                schema_facts.append({
                    "name": schema_name, "file": rel, "detail": "openapi:schema",
                })
        paths = payload.get("paths")
        if isinstance(paths, dict):
            for raw_path, operations in paths.items():
                if not isinstance(operations, dict):
                    continue
                normalized = _normalize_path(str(raw_path))
                for method in ("get", "post", "put", "patch", "delete", "options", "head"):
                    operation = operations.get(method)
                    if not isinstance(operation, dict):
                        continue
                    upper = method.upper()
                    operation_id = str(operation.get("operationId", "") or "")
                    key = f"{upper} {normalized}"
                    boundary_id = builder.add_boundary(
                        "endpoint", key, file=rel, symbol=operation_id,
                        method=upper, path=normalized,
                        detail=f"openapi:operation:{operation_id}", confidence=1.0,
                    )
                    for endpoint in endpoint_facts:
                        if endpoint["method"] != upper:
                            continue
                        matched, parameterized = _path_match(endpoint["path"], normalized)
                        if not matched:
                            continue
                        confidence = 0.95 if operation_id and operation_id == endpoint["symbol"] else (
                            0.9 if not parameterized else 0.75
                        )
                        builder.add_link(
                            endpoint["file"], boundary_id, "defines", confidence,
                            f"{endpoint['file']}:{endpoint.get('line', '?')}: "
                            f"{endpoint['method']} {endpoint['path']} matches "
                            f"{rel}:{upper} {normalized}",
                        )
    return list(builder.boundaries.values()), builder.links, schema_facts


def _extract_event_bus(repo: Path, files: list[str]) -> tuple[list[dict], list[dict], list[dict]]:
    builder = _ProfileBuilder("event-bus")
    task_boundaries: dict[str, str] = {}
    facts: list[dict[str, Any]] = []

    for rel in files:
        if not rel.endswith(".py"):
            continue
        text = _read(repo / rel)
        for match in _CELERY_TASK_RE.finditer(text):
            args = match.group(2) or match.group(3) or ""
            tail = text[match.end():match.end() + 400]
            def_match = _DEF_AFTER_SIMPLE_RE.search(tail)
            if not def_match:
                continue
            func_name = def_match.group(1)
            name_match = re.search(r"name\s*=\s*['\"]([^'\"]+)['\"]", args)
            task_name = name_match.group(1) if name_match else func_name
            boundary_id = builder.add_boundary(
                "channel", task_name, file=rel, symbol=func_name,
                detail="celery_task", confidence=1.0,
            )
            builder.add_link(
                rel, boundary_id, "subscribes", 0.95,
                f"{rel}:{_line_of(text, match.start())}: celery task {task_name}",
            )
            task_boundaries[task_name] = boundary_id
            facts.append({"kind": "celery_task", "key": task_name, "file": rel})

    pubs: list[dict[str, Any]] = []
    subs: list[dict[str, Any]] = []
    for rel in files:
        if not is_source_file(rel):
            continue
        text = _read(repo / rel)
        for match in _CELERY_CALL_RE.finditer(text):
            task_name = match.group(1)
            if task_name in task_boundaries:
                builder.add_link(
                    rel, task_boundaries[task_name], "publishes", 0.9,
                    f"{rel}:{_line_of(text, match.start())}: {task_name}.delay/apply_async",
                )
                facts.append({"kind": "celery_call", "key": task_name, "file": rel})
        for match in _SEND_TASK_RE.finditer(text):
            task_name = _pick_string(match, 1)
            boundary_id = task_boundaries.get(task_name)
            if not boundary_id:
                boundary_id = builder.add_boundary(
                    "channel", task_name, detail="celery_task_unresolved", confidence=0.5
                )
            builder.add_link(
                rel, boundary_id, "publishes", 0.85,
                f"{rel}:{_line_of(text, match.start())}: send_task('{task_name}')",
            )
            facts.append({"kind": "celery_send", "key": task_name, "file": rel})
        for match in _PUBLISH_RE.finditer(text):
            subject = _pick_string(match, 1)
            if not subject:
                continue
            boundary_id = builder.add_boundary("channel", subject, detail="event_bus")
            builder.add_link(
                rel, boundary_id, "publishes", 0.9,
                f"{rel}:{_line_of(text, match.start())}: publish('{subject}')",
            )
            pubs.append({
                "subject": subject, "file": rel, "line": _line_of(text, match.start()),
                "boundary_id": boundary_id, "evidence": match.group(0)[:120],
            })
        for match in _SUBSCRIBE_RE.finditer(text):
            subject = _pick_string(match, 1)
            if not subject:
                continue
            boundary_id = builder.add_boundary("channel", subject, detail="event_bus")
            builder.add_link(
                rel, boundary_id, "subscribes", 0.9,
                f"{rel}:{_line_of(text, match.start())}: subscribe('{subject}')",
            )
            subs.append({
                "subject": subject, "file": rel, "line": _line_of(text, match.start()),
                "boundary_id": boundary_id, "evidence": match.group(0)[:120],
            })

    for pub in pubs:
        for sub in subs:
            if pub["subject"] == sub["subject"]:
                continue
            if not _subject_matches(pub["subject"], sub["subject"]):
                continue
            builder.add_link(
                pub["file"], sub["boundary_id"], "publishes", 0.7,
                f"{pub['file']}:{pub['line']}: '{pub['subject']}' matches pattern "
                f"'{sub['subject']}'",
            )
            builder.add_link(
                sub["file"], pub["boundary_id"], "subscribes", 0.7,
                f"{sub['file']}:{sub['line']}: pattern '{sub['subject']}' matches "
                f"'{pub['subject']}'",
            )
    for item in (*pubs, *subs):
        facts.append({"kind": "event", "key": item["subject"], "file": item["file"]})
    return list(builder.boundaries.values()), builder.links, facts


def extract_profile_data(
    graph: Any, repo_dir: str | Path, profiles: list[str] | None = None,
) -> dict[str, Any]:
    """Extract opt-in cross-language profile facts without changing default ranking."""
    selected = list(profiles) if profiles else list(PROFILE_NAMES)
    invalid = [name for name in selected if name not in PROFILE_NAMES]
    if invalid:
        raise ValueError(
            "unknown profile(s): " + ", ".join(invalid) +
            "; supported: " + ", ".join(PROFILE_NAMES)
        )
    repo = Path(repo_dir).resolve()
    files = _walk_profile_files(repo)
    boundaries: dict[str, dict[str, Any]] = {}
    links: list[dict[str, Any]] = []
    facts: list[dict[str, Any]] = []
    for profile in selected:
        if profile == "fastapi":
            profile_bounds, profile_links, profile_facts = _extract_fastapi(repo, files)
        elif profile == "openapi":
            profile_bounds, profile_links, profile_facts = _extract_openapi_proto(graph, repo, files)
        else:
            profile_bounds, profile_links, profile_facts = _extract_event_bus(repo, files)
        for boundary in profile_bounds:
            boundaries.setdefault(boundary["id"], boundary)
        links.extend(profile_links)
        facts.extend({"profile": profile, **item} for item in profile_facts)
    # Deduplicate links across profiles by (source_file, boundary_id, role).
    unique_links: list[dict[str, Any]] = []
    seen_links: set[tuple[str, str, str]] = set()
    for link in links:
        key = (link["source_file"], link["boundary_id"], link["role"])
        if key not in seen_links:
            seen_links.add(key)
            unique_links.append(link)
    by_profile = {profile: 0 for profile in selected}
    for link in unique_links:
        by_profile[link["profile"]] = by_profile.get(link["profile"], 0) + 1
    return {
        "repo_root": str(repo),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "profiles": selected,
        "boundaries": sorted(boundaries.values(), key=lambda item: item["id"]),
        "links": sorted(
            unique_links,
            key=lambda item: (item["source_file"], item["boundary_id"], item["role"]),
        ),
        "facts": facts,
        "stats": {
            "boundary_count": len(boundaries),
            "link_count": len(unique_links),
            "link_count_by_profile": by_profile,
        },
    }


def write_profile_artifact(path: str | Path, data: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return target


def load_profile_artifact(path: str | Path) -> dict[str, Any] | None:
    target = Path(path)
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def persist_profile_data(db_path: str | Path, data: dict[str, Any]) -> dict[str, int]:
    """Persist boundary nodes/links into additive LadybugDB tables."""
    import real_ladybug as lb

    from infra.ladybug.schema_ddl import PROFILE_NODES, PROFILE_RELS

    db = lb.Database(str(db_path))
    conn = lb.Connection(db)
    written_boundaries = 0
    written_links = 0
    try:
        for ddl in (*PROFILE_NODES, *PROFILE_RELS):
            try:
                conn.execute(ddl)
            except Exception:
                pass
        rows_result: Any = conn.execute("MATCH (f:CodeFile) RETURN f.id, f.name")
        file_rows = cast("list[Any]", rows_result.get_all())
        files = {
            str(row[1]).replace("\\", "/"): str(row[0])
            for row in file_rows
        }
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute("MATCH (b:CodeBoundary) DETACH DELETE b")
            for boundary in data.get("boundaries", []):
                conn.execute(
                    "CREATE (:CodeBoundary {id: $id, kind: $kind, boundary_key: $key, "
                    "profile_name: $profile_name, file: $file, symbol: $symbol, method: $method, "
                    "path: $path, detail: $detail, confidence: $confidence})",
                    {
                        "id": boundary["id"],
                        "kind": boundary["kind"],
                        "key": boundary["boundary_key"],
                        "profile_name": boundary["profile"],
                        "file": boundary.get("file", ""),
                        "symbol": boundary.get("symbol", ""),
                        "method": boundary.get("method", ""),
                        "path": boundary.get("path", ""),
                        "detail": boundary.get("detail", ""),
                        "confidence": float(boundary.get("confidence", 0.0)),
                    },
                )
                written_boundaries += 1
            for link in data.get("links", []):
                file_id = files.get(link.get("source_file", ""))
                rel = _ROLE_REL.get(link.get("role", ""))
                if not file_id or not rel:
                    continue
                conn.execute(
                    f"MATCH (f:CodeFile {{id: $fid}}), (b:CodeBoundary {{id: $bid}}) "
                    f"CREATE (f)-[r:{rel}]->(b) "
                    "SET r.profile_name = $profile_name, r.confidence = $confidence, "
                    "r.evidence = $evidence",
                    {
                        "fid": file_id,
                        "bid": link["boundary_id"],
                        "profile_name": link.get("profile", ""),
                        "confidence": float(link.get("confidence", 0.0)),
                        "evidence": link.get("evidence", ""),
                    },
                )
                written_links += 1
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
    finally:
        conn.close()
        db.close()
    return {"boundaries": written_boundaries, "links": written_links}
