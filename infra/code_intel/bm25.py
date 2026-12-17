"""Lightweight deterministic BM25 index over ontology symbols for non-AST backfill.

Pure stdlib ($0 embeddings): tokens come from file paths, symbol names/qualnames,
docstrings, class bases/methods, and module names. It is only used as a
conditioned fallback when fused AST+co-change returns fewer than K candidates
on large repositories (>300 files).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_STOPWORDS = frozenset({
    "a", "an", "and", "or", "the", "to", "of", "in", "on", "for", "with", "from",
    "is", "are", "be", "by", "as", "at", "it", "this", "that", "self", "cls",
    "def", "class", "return", "import", "true", "false", "none", "null",
    "public", "private", "static", "void", "fn", "let", "const", "var", "func",
})


def tokenize(text: str) -> list[str]:
    """Split snake_case/camelCase identifiers and prose into normalized tokens."""
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text or ""):
        for snake_part in raw.split("_"):
            if not snake_part:
                continue
            for piece in _CAMEL_SPLIT_RE.split(snake_part):
                low = piece.lower()
                if len(low) >= 2 and low not in _STOPWORDS and not low.isdigit():
                    tokens.append(low)
    return tokens


class BM25Index:
    """In-memory BM25 index over one document per ontology file node."""

    def __init__(
        self,
        doc_tokens: dict[str, list[str]],
        k1: float = 1.2,
        b: float = 0.75,
    ) -> None:
        self.k1 = k1
        self.b = b
        self._counts: dict[str, Counter[str]] = {
            file: Counter(tokens) for file, tokens in doc_tokens.items()
        }
        self._lengths: dict[str, int] = {
            file: sum(counter.values()) for file, counter in self._counts.items()
        }
        self._n_docs = len(self._counts)
        total_len = sum(self._lengths.values())
        self._avgdl = (total_len / self._n_docs) if self._n_docs else 0.0
        df: Counter[str] = Counter()
        for counter in self._counts.values():
            df.update(counter.keys())
        self._idf: dict[str, float] = {
            term: math.log(1.0 + (self._n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    @property
    def files(self) -> list[str]:
        return sorted(self._counts)

    def tokens_for(self, file_name: str) -> list[str]:
        """Return the indexed tokens for a file (used to query with the seed)."""
        return list(self._counts.get(file_name, Counter()).elements())

    def search(
        self,
        query_tokens: list[str] | str,
        limit: int = 5,
        exclude: set[str] | None = None,
    ) -> list[tuple[str, float]]:
        if isinstance(query_tokens, str):
            tokens = tokenize(query_tokens)
        else:
            tokens = list(query_tokens)
        if not tokens or self._n_docs == 0 or limit <= 0:
            return []
        query_counts = Counter(tokens)
        excluded = exclude or set()
        scored: list[tuple[str, float]] = []
        for file_name, counts in self._counts.items():
            if file_name in excluded:
                continue
            doc_len = self._lengths[file_name]
            if doc_len <= 0:
                continue
            score = 0.0
            for term, qf in query_counts.items():
                tf = counts.get(term, 0)
                if tf == 0:
                    continue
                idf = self._idf.get(term, 0.0)
                denom = tf + self.k1 * (1.0 - self.b + self.b * doc_len / max(self._avgdl, 1e-9))
                score += idf * (tf * (self.k1 + 1.0) / denom) * (1.0 + math.log(qf))
            if score > 0.0:
                scored.append((file_name, score))
        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored[:limit]


def build_bm25_index(graph: Any) -> BM25Index:
    """Build a BM25 index from ontology graph metadata (no source file reads)."""
    by_file: dict[str, list[str]] = {}
    for node in graph.nodes.values():
        if node.get("type") == "file":
            name = str(node.get("name", "")).replace("\\", "/")
            if not name:
                continue
            parts = [
                name,
                str(node.get("docstring", "") or ""),
                str(node.get("module", "") or ""),
            ]
            by_file[name] = tokenize(" ".join(parts))

    for node in graph.nodes.values():
        ntype = node.get("type")
        if ntype not in {"function", "class"}:
            continue
        file_name = str(node.get("file", "")).replace("\\", "/")
        if not file_name or file_name not in by_file:
            continue
        parts = [
            str(node.get("name", "") or ""),
            str(node.get("qualname", "") or ""),
            str(node.get("docstring", "") or ""),
        ]
        bases = node.get("bases")
        if isinstance(bases, list):
            parts.extend(str(base) for base in bases)
        methods = node.get("methods")
        if isinstance(methods, list):
            parts.extend(str(method) for method in methods)
        by_file[file_name].extend(tokenize(" ".join(parts)))

    return BM25Index(by_file)


def get_bm25_index(graph: Any) -> BM25Index:
    """Return a cached BM25 index, invalidating on graph mutation version/counts."""
    version = getattr(graph, "version", None)
    key = (
        ("version", int(version))
        if version is not None
        else (
            "counts",
            int(getattr(graph, "node_count", len(graph.nodes))),
            int(getattr(graph, "edge_count", len(graph.edges))),
        )
    )
    cached = getattr(graph, "_bm25_cache", None)
    if (
        isinstance(cached, tuple)
        and len(cached) == 2
        and cached[0] == key
        and isinstance(cached[1], BM25Index)
    ):
        return cached[1]
    index = build_bm25_index(graph)
    try:
        setattr(graph, "_bm25_cache", (key, index))
    except Exception:
        pass
    return index
