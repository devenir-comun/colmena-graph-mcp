"""Optional local semantic search over graph symbols (`[semantic]` extra).

The base install never imports `fastembed`; callers get a clear install hint
until the extra is installed. Embeddings are cached locally in gzip JSON and
ranked with cosine similarity; hybrid mode fuses lexical and semantic ranks
with reciprocal rank fusion (RRF).
"""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import math
import os
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
INSTALL_HINT = 'pip install "colmena-graph-mcp[semantic]"'
CACHE_SCHEMA = "colmena.semantic.embeddings.v1"
_EMBED_TYPES = {"function", "class", "file"}


class SemanticSearchUnavailable(RuntimeError):
    """Raised when the optional semantic dependencies/model cannot be used."""


def default_model_name() -> str:
    return os.environ.get("COLMENA_SEMANTIC_MODEL", "").strip() or DEFAULT_MODEL


def default_model_cache_dir() -> str:
    explicit = os.environ.get("COLMENA_SEMANTIC_MODEL_DIR", "").strip()
    if explicit:
        return explicit
    base = (
        os.environ.get("XDG_CACHE_HOME")
        or os.environ.get("LOCALAPPDATA")
        or os.path.join(os.path.expanduser("~"), ".cache")
    )
    return os.path.join(base, "colmena", "semantic", "models")


def semantic_backend_available() -> bool:
    """True when the optional fastembed package is importable."""
    try:
        return importlib.util.find_spec("fastembed") is not None
    except (ImportError, ValueError):
        return False


def _load_fastembed(
    model_name: str, model_cache_dir: str | None = None,
) -> tuple[Callable[[list[str]], list[list[float]]], Callable[[str], list[float]]]:
    try:
        from fastembed import TextEmbedding
    except Exception as exc:  # pragma: no cover - depends on optional extra
        raise SemanticSearchUnavailable(
            f"semantic search requires the [semantic] extra ({INSTALL_HINT}): {exc}"
        ) from exc
    kwargs: dict[str, Any] = {"model_name": model_name}
    if model_cache_dir:
        kwargs["cache_dir"] = str(model_cache_dir)
    try:
        model = TextEmbedding(**kwargs)
    except Exception as exc:
        raise SemanticSearchUnavailable(
            f"could not load embedding model '{model_name}': {exc}"
        ) from exc

    def embed_documents(texts: list[str]) -> list[list[float]]:
        passage = getattr(model, "passage_embed", None) or getattr(model, "embed")
        return [[float(x) for x in vec] for vec in passage(list(texts))]

    def embed_query(text: str) -> list[float]:
        method = getattr(model, "query_embed", None) or getattr(model, "embed")
        vectors = method([text])
        return [float(x) for x in next(iter(vectors))]

    return embed_documents, embed_query


def _documents(graph: Any) -> list[tuple[str, str, dict[str, Any]]]:
    documents: list[tuple[str, str, dict[str, Any]]] = []
    for nid in sorted(graph.nodes):
        node = graph.nodes.get(nid)
        if not isinstance(node, dict):
            continue
        node_type = str(node.get("type", ""))
        name = str(node.get("name", "") or "")
        if node_type not in _EMBED_TYPES or not name:
            continue
        file_name = str(node.get("file") or node.get("name") or "").replace("\\", "/")
        doc = str(node.get("docstring", "") or "")
        module = str(node.get("module", "") or "")
        qualname = str(node.get("qualname", "") or "")
        parts = [name]
        if qualname and qualname != name:
            parts.append(qualname)
        parts.append(f"{node_type} in {file_name}")
        if module:
            parts.append(f"module {module}")
        if doc:
            parts.append(doc[:600])
        text = " | ".join(part for part in parts if part)
        entry = {
            "id": str(nid),
            "name": name,
            "type": node_type,
            "file": file_name,
            "module": module,
            "docstring": doc[:150],
            "loc": node.get("loc"),
        }
        documents.append((str(nid), text, entry))
    return documents


def _cache_path(cache_dir: str | Path, model_name: str) -> Path:
    digest = hashlib.sha1(model_name.encode("utf-8")).hexdigest()[:12]
    return Path(cache_dir) / "semantic" / f"embeddings-{digest}.json.gz"


def _read_cache(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict) or data.get("schema") != CACHE_SCHEMA:
            return {}
        entries = data.get("entries")
        return entries if isinstance(entries, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_cache(path: Path, entries: dict[str, dict[str, Any]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"schema": CACHE_SCHEMA, "entries": entries},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        with gzip.open(tmp, "wb", compresslevel=6) as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except OSError:
        pass


def _vectors_for(
    ids: list[str],
    texts: list[str],
    embed_documents: Callable[[list[str]], Iterable[Iterable[float]]],
    cache_dir: str | Path | None,
    model_name: str,
) -> list[list[float]]:
    cache_path = _cache_path(cache_dir, model_name) if cache_dir else None
    cached = _read_cache(cache_path) if cache_path else {}
    hashes = {nid: hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] for nid, text in zip(ids, texts)}
    vectors: dict[str, list[float]] = {}
    missing_ids: list[str] = []
    missing_texts: list[str] = []
    for nid, text in zip(ids, texts):
        entry = cached.get(nid)
        if (
            isinstance(entry, dict)
            and entry.get("hash") == hashes[nid]
            and isinstance(entry.get("vector"), list)
        ):
            vectors[nid] = [float(x) for x in entry["vector"]]
        else:
            missing_ids.append(nid)
            missing_texts.append(text)
    if missing_texts:
        embedded = list(embed_documents(missing_texts))
        if len(embedded) != len(missing_ids):
            raise SemanticSearchUnavailable("embedding backend returned wrong vector count")
        for nid, vector in zip(missing_ids, embedded):
            vectors[nid] = [round(float(x), 6) for x in vector]
        if cache_path:
            new_entries = {
                nid: {"hash": hashes[nid], "vector": vectors[nid]}
                for nid in ids
            }
            _write_cache(cache_path, new_entries)
    return [vectors[nid] for nid in ids]


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


def semantic_search_symbols(
    graph: Any,
    query: str,
    limit: int = 10,
    *,
    embed_documents: Callable[[list[str]], Iterable[Iterable[float]]] | None = None,
    embed_query: Callable[[str], Iterable[float]] | None = None,
    model_name: str | None = None,
    cache_dir: str | Path | None = None,
    model_cache_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Rank symbol/class/file nodes by cosine similarity to ``query``."""
    text_query = (query or "").strip()
    if not text_query or limit <= 0:
        return []
    model = model_name or default_model_name()
    if embed_documents is None or embed_query is None:
        default_docs, default_query = _load_fastembed(
            model,
            str(model_cache_dir) if model_cache_dir is not None else default_model_cache_dir(),
        )
        embed_documents = embed_documents or default_docs
        embed_query = embed_query or default_query
    documents = _documents(graph)
    if not documents:
        return []
    ids = [item[0] for item in documents]
    texts = [item[1] for item in documents]
    entries = [item[2] for item in documents]
    vectors = _vectors_for(ids, texts, embed_documents, cache_dir, model)
    query_vector = [float(x) for x in embed_query(text_query)]
    scored: list[tuple[float, str, str, dict[str, Any]]] = []
    for entry, vector in zip(entries, vectors):
        score = _cosine(query_vector, vector)
        if score <= 0.0:
            continue
        item = dict(entry)
        item["score"] = round(score, 4)
        item["semantic"] = True
        scored.append((-score, str(item.get("name", "")), str(item.get("file", "")), item))
    scored.sort(key=lambda value: value[:3])
    return [item[3] for item in scored[: max(1, min(int(limit), 100))]]


def hybrid_search_symbols(
    graph: Any,
    query: str,
    limit: int = 10,
    *,
    embed_documents: Callable[[list[str]], Iterable[Iterable[float]]] | None = None,
    embed_query: Callable[[str], Iterable[float]] | None = None,
    model_name: str | None = None,
    cache_dir: str | Path | None = None,
    model_cache_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Fuse lexical search and semantic search with reciprocal rank fusion."""
    from infra.code_intel import search_symbols

    safe_limit = max(1, min(int(limit), 100))
    candidate_limit = max(safe_limit * 3, 20)
    lexical = search_symbols(graph, query, limit=candidate_limit)
    semantic = semantic_search_symbols(
        graph,
        query,
        limit=candidate_limit,
        embed_documents=embed_documents,
        embed_query=embed_query,
        model_name=model_name,
        cache_dir=cache_dir,
        model_cache_dir=model_cache_dir,
    )
    if not lexical and not semantic:
        return []
    fused: dict[str, dict[str, Any]] = {}
    scores: dict[str, float] = {}
    lexical_rank: dict[str, int] = {}
    semantic_rank: dict[str, int] = {}
    for rank, item in enumerate(lexical, start=1):
        nid = str(item.get("id"))
        entry = dict(item)
        weight = 0.5 if entry.get("suggested") else 1.0
        scores[nid] = scores.get(nid, 0.0) + weight / (60.0 + rank)
        lexical_rank[nid] = rank
        fused[nid] = entry
    for rank, item in enumerate(semantic, start=1):
        nid = str(item.get("id"))
        scores[nid] = scores.get(nid, 0.0) + 1.0 / (60.0 + rank)
        semantic_rank[nid] = rank
        if nid in fused:
            fused[nid]["score"] = item.get("score")
            fused[nid]["semantic"] = True
        else:
            fused[nid] = dict(item)
    ranked = sorted(
        fused.items(),
        key=lambda pair: (
            -scores[pair[0]],
            lexical_rank.get(pair[0], 10_000),
            semantic_rank.get(pair[0], 10_000),
            str(pair[1].get("name", "")),
        ),
    )
    results: list[dict[str, Any]] = []
    for nid, item in ranked[:safe_limit]:
        item["rrf_score"] = round(scores[nid], 6)
        if nid in lexical_rank:
            item["lexical_rank"] = lexical_rank[nid]
        if nid in semantic_rank:
            item["semantic_rank"] = semantic_rank[nid]
        results.append(item)
    return results
