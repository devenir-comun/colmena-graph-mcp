"""Portable graph snapshots (gzip JSON) for sharing a prebuilt in-memory graph."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from infra.code_intel.ast_parser import _is_link_or_junction, is_skipped_dir, is_source_file
from infra.code_intel.ontology_builder import OntologyGraph, OntologyModule

SNAPSHOT_SCHEMA = "colmena.graph.snapshot.v1"
MAX_SNAPSHOT_BYTES = 256 * 1024 * 1024
# Bound on the *decompressed* payload: the compressed-size check alone let a
# ~300 KB gzip expand to hundreds of MiB in RAM (gzip bomb). Legitimate
# snapshots are far below this; streaming reads abort once exceeded.
MAX_DECOMPRESSED_SNAPSHOT_BYTES = 512 * 1024 * 1024
_SKIP_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__",
    "build", "dist", ".colmena", "data",
}


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, tuple):
        return [_plain(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def source_fingerprint(root_dir: str | Path) -> str:
    """Deterministic stat signature over source files (no file contents read)."""
    root = Path(root_dir).resolve()
    entries: list[str] = []
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(
                name for name in dirnames
                if not is_skipped_dir(name, _SKIP_DIRS)
                and not _is_link_or_junction(os.path.join(dirpath, name))
            )
            for filename in sorted(filenames):
                if not is_source_file(filename):
                    continue
                path = os.path.join(dirpath, filename)
                if _is_link_or_junction(path):
                    continue
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                rel = os.path.relpath(path, root).replace("\\", "/")
                entries.append(f"{rel}:{stat.st_size}:{stat.st_mtime_ns}")
    except OSError:
        pass
    return hashlib.sha256("\n".join(sorted(entries)).encode("utf-8")).hexdigest()


def _graph_stats(graph: OntologyGraph) -> dict[str, int]:
    nodes = graph.nodes
    edges = graph.edges
    files = sum(1 for node in nodes.values() if node.get("type") == "file")
    functions = sum(1 for node in nodes.values() if node.get("type") == "function")
    classes = sum(1 for node in nodes.values() if node.get("type") == "class")
    return {
        "nodes": len(nodes),
        "edges": len(edges),
        "files": files,
        "functions": functions,
        "classes": classes,
        "modules": len(graph.modules),
    }


def _snapshot_checksum(snapshot: dict[str, Any]) -> str:
    """SHA-256 over the canonical JSON of graph+source (integrity, not authenticity)."""
    payload = {
        "schema": snapshot.get("schema"),
        "source": snapshot.get("source", {}),
        "graph": snapshot.get("graph", {}),
        "stats": snapshot.get("stats", {}),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def export_snapshot(
    graph: OntologyGraph,
    *,
    repo_dir: str | Path,
    git_head: str | None = None,
    source_signature: str | None = None,
) -> dict[str, Any]:
    """Serialize an OntologyGraph plus source provenance into a portable dict."""
    repo_root = str(Path(repo_dir).resolve())
    modules = [
        {
            "name": mod.name,
            "path": mod.path,
            "file_count": mod.file_count,
            "function_count": mod.function_count,
            "class_count": mod.class_count,
        }
        for mod in graph.modules
    ]
    snapshot = {
        "schema": SNAPSHOT_SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": {
            "repo_root": repo_root,
            "git_head": git_head,
            "source_signature": source_signature
            if source_signature is not None
            else source_fingerprint(repo_root),
        },
        "stats": _graph_stats(graph),
        "graph": {
            "nodes": _plain(graph.nodes),
            "edges": _plain(graph.edges),
            "modules": modules,
            "built_at": graph.built_at,
        },
    }
    snapshot["checksum_sha256"] = _snapshot_checksum(snapshot)
    return snapshot


def write_snapshot(snapshot: dict[str, Any], path: str | Path) -> Path:
    """Atomically write a snapshot as JSON or gzip JSON when path ends with .gz."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        if target.suffix.lower() == ".gz":
            with gzip.open(tmp, "wb", compresslevel=6) as handle:
                handle.write(payload)
        else:
            tmp.write_bytes(payload)
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return target


def read_snapshot(path: str | Path) -> dict[str, Any]:
    """Read and validate a snapshot file."""
    target = Path(path)
    if not target.is_file():
        raise ValueError(f"snapshot not found: {target}")
    size = target.stat().st_size
    if size > MAX_SNAPSHOT_BYTES:
        raise ValueError(f"snapshot too large ({size} bytes)")
    try:
        if target.suffix.lower() == ".gz":
            # Stream-decompress with an output cap instead of
            # gzip.decompress(), which materialised the entire expansion
            # in memory before any size validation could run.
            chunks: list[bytes] = []
            total = 0
            with gzip.open(target, "rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DECOMPRESSED_SNAPSHOT_BYTES:
                        raise ValueError(
                            "decompressed snapshot too large "
                            f"(>{MAX_DECOMPRESSED_SNAPSHOT_BYTES} bytes)"
                        )
                    chunks.append(chunk)
            raw = b"".join(chunks)
        else:
            raw = target.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, EOFError, zlib.error, ValueError) as exc:
        # The decompressed-size ValueError above must surface with its own
        # message; re-raise it rather than masking it as "invalid".
        if isinstance(exc, ValueError) and "decompressed snapshot too large" in str(exc):
            raise
        raise ValueError(f"invalid snapshot: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != SNAPSHOT_SCHEMA:
        raise ValueError("unsupported snapshot schema")
    graph = data.get("graph")
    if not isinstance(graph, dict):
        raise ValueError("snapshot graph missing")
    if not isinstance(graph.get("nodes"), dict) or not isinstance(graph.get("edges"), list):
        raise ValueError("snapshot graph nodes/edges invalid")
    # Consolidation A3: integrity checksum (tamper-evidence, not authenticity).
    # Snapshots written before A3 have no checksum: accept and mark, so old
    # files keep loading while new ones are verified.
    expected = data.get("checksum_sha256")
    if expected:
        if _snapshot_checksum(data) != expected:
            raise ValueError("snapshot checksum mismatch (tampered or corrupt)")
        data["_checksum_verified"] = True
    else:
        data["_checksum_verified"] = False
    return data


def snapshot_metadata(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Return snapshot metadata without graph payload."""
    return {
        "schema": snapshot.get("schema"),
        "created_at": snapshot.get("created_at"),
        "source": snapshot.get("source", {}),
        "stats": snapshot.get("stats", {}),
        "checksum_sha256": snapshot.get("checksum_sha256"),
        "checksum_verified": snapshot.get("_checksum_verified"),
        "trust_note": (
            "checksum is integrity-only (tamper evidence); snapshot "
            "freshness uses a stat fingerprint and is not authenticity "
            "(REVIEW F10/F11)"
        ),
    }


def _rebase_path(value: str, old_root: str, new_root: str) -> str:
    if not isinstance(value, str) or not old_root:
        return value
    for sep in ("/", "\\"):
        old_prefix = old_root.replace("\\", sep).replace("/", sep).rstrip(sep)
        if old_prefix and value.lower().startswith(old_prefix.lower() + sep):
            rel = value[len(old_prefix) + 1:]
            return os.path.join(new_root, *rel.replace("\\", "/").split("/"))
    return value


def graph_from_snapshot(snapshot: dict[str, Any], *, target_root: str | Path | None = None) -> OntologyGraph:
    """Reconstruct an OntologyGraph, optionally rebasing absolute paths."""
    graph_data = snapshot.get("graph")
    if not isinstance(graph_data, dict):
        raise ValueError("snapshot graph missing")
    source = snapshot.get("source") if isinstance(snapshot.get("source"), dict) else {}
    old_root = str(source.get("repo_root") or "")
    new_root = str(Path(target_root).resolve()) if target_root else old_root
    raw_nodes = graph_data.get("nodes", {})
    raw_edges = graph_data.get("edges", [])
    raw_modules = graph_data.get("modules", [])
    if not isinstance(raw_nodes, dict) or not isinstance(raw_edges, list) or not isinstance(raw_modules, list):
        raise ValueError("snapshot graph nodes/edges/modules invalid")
    nodes: dict[str, dict[str, Any]] = {}
    for nid, node in raw_nodes.items():
        if not isinstance(node, dict):
            raise ValueError("snapshot node is not an object")
        item = _plain(node)
        if old_root and new_root and old_root != new_root:
            for key in ("path", "file"):
                if isinstance(item.get(key), str):
                    item[key] = _rebase_path(item[key], old_root, new_root)
        nodes[str(nid)] = item
    edges = [_plain(edge) for edge in raw_edges if isinstance(edge, dict)]
    modules: list[OntologyModule] = []
    for mod in raw_modules:
        if not isinstance(mod, dict):
            continue
        mod_path = str(mod.get("path", ""))
        if old_root and new_root and old_root != new_root:
            mod_path = _rebase_path(mod_path, old_root, new_root)
        try:
            file_count = int(mod.get("file_count", 0) or 0)
            function_count = int(mod.get("function_count", 0) or 0)
            class_count = int(mod.get("class_count", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"snapshot module counts invalid: {exc}") from exc
        modules.append(
            OntologyModule(
                name=str(mod.get("name", "")),
                path=mod_path,
                file_count=file_count,
                function_count=function_count,
                class_count=class_count,
            )
        )
    try:
        built_at = float(graph_data.get("built_at", 0.0) or 0.0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"snapshot built_at invalid: {exc}") from exc
    return OntologyGraph(
        nodes=nodes,
        edges=edges,
        modules=modules,
        built_at=built_at,
    )
