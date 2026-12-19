"""Colmena MCP server for deterministic local code intelligence.

No LLM, no orchestrator, no external services required for the core tools.
Default profile exposes a curated toolset for agent reliability; pass
``--full`` (or set ``COLMENA_MCP_FULL=1``) to expose the complete toolset.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Annotated, Any

import structlog
from pydantic import Field

from app.mcp_runtime import MCPServer
from infra.code_intel.response_budget import render_json as _render_json

CompactFlag = Annotated[
    bool,
    Field(description="Compact JSON without whitespace (default false)."),
]
MaxTokensBudget = Annotated[
    int,
    Field(
        description=(
            "Output token budget (ceil chars/4; 0=off, clamped 50-50000); "
            "trims items/strings instead of cutting JSON."
        )
    ),
]

structlog.configure(
    logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
    cache_logger_on_first_use=True,
)
log = structlog.get_logger()

try:
    from importlib.metadata import version as _dist_version

    __version__ = _dist_version("colmena-graph-mcp")
except Exception:  # source checkout without installed metadata
    __version__ = "0.4.0"

_PROJECT_ROOT = os.path.abspath(os.environ.get("COLMENA_TARGET_REPO") or os.getcwd())

_FULL_MODE = (
    os.environ.get("COLMENA_MCP_FULL", "").strip().lower() in {"1", "true", "yes", "on"}
    or "--full" in sys.argv
)
_CURATED_TOOLS = {
    "impact_analysis",
    "impact_analysis_batch",
    "pack_context",
    "pr_risk_report",
    "select_tests",
    "explain_symbol",
    "verify_claim",
    "search_code",
    "read_file",
    "get_code_stats",
    "get_system_health",
    "find_coverage_blindspots",
    "find_hidden_coupling",
    "trace_route",
}
# E3b minimal profile: the six tools the agentic experiment varies as an
# arm. Selection accuracy vs surface size is the question; product default
# stays curated until E3b gate G3b decides.
_MINIMAL_MODE = (
    os.environ.get("COLMENA_MCP_PROFILE", "").strip().lower() == "minimal"
)
_MINIMAL_TOOLS = {
    "search_code",
    "explain_symbol",
    "impact_analysis",
    "pack_context",
    "select_tests",
    "verify_claim",
}


def _is_link_or_junction(path: str) -> bool:
    """True for symlinks and Windows junctions (``islink`` misses junctions)."""
    if os.path.islink(path):
        return True
    try:
        return Path(path).is_junction()
    except (OSError, RuntimeError):
        return False


def _data_dir() -> str:
    colmena_dir = os.path.join(_PROJECT_ROOT, ".colmena")
    if os.path.isdir(colmena_dir):
        return colmena_dir
    return os.path.join(_PROJECT_ROOT, "data")


def _safe_path(path: str) -> str | None:
    """Resolve a path (relative to the target repo) and contain it inside the repo.

    ``realpath`` + normcase also blocks symlink escapes and Windows case aliases.
    """
    candidate = path if os.path.isabs(path) else os.path.join(_PROJECT_ROOT, path)
    abs_path = os.path.realpath(os.path.abspath(candidate))
    root = os.path.realpath(_PROJECT_ROOT)
    try:
        if (
            os.path.commonpath([os.path.normcase(abs_path), os.path.normcase(root)])
            == os.path.normcase(root)
        ):
            return abs_path
    except ValueError:
        pass
    return None


mcp = MCPServer("Colmena-Graph-MCP", version=__version__)


_TOOL_TITLES = {
    "impact_analysis": "Impact Analysis",
    "impact_analysis_batch": "Impact Analysis (Batch)",
    "pack_context": "Pack Context",
    "pr_risk_report": "PR Risk Report",
    "select_tests": "Select Tests",
    "explain_symbol": "Explain Symbol",
    "verify_claim": "Verify Claim",
    "search_code": "Search Code",
    "read_file": "Read File",
    "get_code_stats": "Get Code Stats",
    "get_system_health": "Get System Health",
    "find_coverage_blindspots": "Find Coverage Blindspots",
    "find_hidden_coupling": "Find Hidden Coupling",
    "find_circular_dependencies": "Find Circular Dependencies",
    "query_code_graph": "Query Code Graph",
    "find_hot_functions": "Find Hot Functions",
    "find_high_coupling_modules": "Find High-Coupling Modules",
    "get_dependency_chain": "Get Dependency Chain",
    "trace_route": "Trace Route",
}
_TOOL_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


def _tool(fn):
    """Register a tool only when it belongs to the active MCP profile."""
    if _FULL_MODE:
        allowed = True
    elif _MINIMAL_MODE:
        allowed = fn.__name__ in _MINIMAL_TOOLS
    else:
        allowed = fn.__name__ in _CURATED_TOOLS
    if allowed:
        return mcp.tool(
            title=_TOOL_TITLES.get(fn.__name__),
            annotations=_TOOL_ANNOTATIONS,
        )(fn)
    return fn


# ── Lazy inits ───────────────────────────────────────────────────────────────

_LADYBUG = None
_LADYBUG_PATH = None
_LADYBUG_ERROR: str | None = None


def _get_ladybug(path: str | None = None) -> Any:
    global _LADYBUG, _LADYBUG_PATH, _LADYBUG_ERROR
    if path is None:
        try:
            from infra.ladybug.blue_green import resolve_active_db
        except ImportError as exc:
            _LADYBUG_ERROR = f"resolve_active_db import failed: {exc}"
            return None
        resolved = resolve_active_db(_data_dir())
    else:
        resolved = path if os.path.isabs(path) else os.path.join(_PROJECT_ROOT, path)
    safe_db = _safe_path(resolved)
    if not safe_db:
        _LADYBUG_ERROR = "database path outside project root"
        return None
    resolved = safe_db
    if _LADYBUG is None or _LADYBUG_PATH != resolved:
        if _LADYBUG is not None:
            try:
                _LADYBUG.close()
            except Exception:
                pass
            _LADYBUG = None
        try:
            from real_ladybug import Connection, Database
            _LADYBUG = Database(resolved, read_only=True)
            _LADYBUG_PATH = resolved
        except Exception as exc:
            _LADYBUG_ERROR = f"{type(exc).__name__}: {exc}"
            return None
    try:
        from real_ladybug import Connection
        _LADYBUG_ERROR = None
        return Connection(_LADYBUG)
    except Exception as exc:
        _LADYBUG_ERROR = f"{type(exc).__name__}: {exc}"
        return None


def _normalize_rel_path(path: str) -> str:
    """Normalize a path to a repo-relative posix path when it lies under the target root."""
    norm = path.replace("\\", "/").strip()
    if os.path.isabs(path):
        try:
            norm = os.path.relpath(os.path.realpath(path), os.path.realpath(_PROJECT_ROOT)).replace("\\", "/")
        except ValueError:
            pass
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _indexed_file_paths(graph: Any) -> set[str]:
    """Return repo-relative paths for all file nodes in the ontology graph."""
    indexed: set[str] = set()
    root_norm = _PROJECT_ROOT.replace("\\", "/").rstrip("/")
    for node in graph.nodes.values():
        if node.get("type") != "file":
            continue
        name = str(node.get("name", "")).replace("\\", "/")
        if not name:
            raw_path = str(node.get("path", "")).replace("\\", "/")
            if raw_path.startswith(root_norm + "/"):
                name = raw_path[len(root_norm) + 1:]
            else:
                name = raw_path
        if name:
            indexed.add(name)
    return indexed


_ONTOLOGY_CACHE = None
_ONTOLOGY_TS = 0.0
_ONTOLOGY_TTL = 300.0
_ONTOLOGY_FINGERPRINT: str | None = None
_ONTOLOGY_FP_TS = 0.0
_ONTOLOGY_ERROR: str | None = None
_ONTOLOGY_SOURCE: str | None = None
_ONTOLOGY_LOCK = threading.RLock()
_SERVER_STARTED_AT = time.time()
_SERVER_COMMIT: str | None = None
_SERVER_COMMIT_LOADED = False
_SOURCE_SCAN_SKIP = {
    ".git", ".venv", "venv", "node_modules", "__pycache__",
    "build", "dist", ".colmena", "data",
}


def _skipped_source_dir(name: str, extra: set[str] | None = None) -> bool:
    from infra.code_intel.ast_parser import is_skipped_dir
    return is_skipped_dir(name, extra)


def _source_fingerprint() -> str:
    """Cheap stat-based fingerprint of supported source files in the target repo."""
    from infra.code_intel.ast_parser import is_source_file
    digest = hashlib.sha256()
    try:
        for dirpath, dirnames, filenames in os.walk(_PROJECT_ROOT):
            dirnames[:] = [
                d for d in dirnames
                if not _skipped_source_dir(d, _SOURCE_SCAN_SKIP)
                and not _is_link_or_junction(os.path.join(dirpath, d))
            ]
            for filename in sorted(filenames):
                if not is_source_file(filename):
                    continue
                path = os.path.join(dirpath, filename)
                if _is_link_or_junction(path):
                    continue
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                rel = os.path.relpath(path, _PROJECT_ROOT).replace("\\", "/")
                digest.update(f"{rel}:{st.st_size}:{st.st_mtime_ns}\n".encode("utf-8"))
    except OSError:
        pass
    return digest.hexdigest()


_COCHANGE_CACHE: dict[tuple[str, str, str, int, int], dict[str, dict[str, dict]]] = {}
_ROUTE_PROFILE_CACHE: tuple[Any, str, dict[str, Any]] | None = None


def _get_cochange_matrix(
    max_commits: int = 120, min_count: int = 2,
) -> dict[str, dict[str, dict]]:
    """Cache git co-change per repo/HEAD/source-fingerprint to avoid per-tool git walks."""
    head = _git_head(_PROJECT_ROOT) or ""
    now = time.time()
    if _ONTOLOGY_FINGERPRINT is not None and (now - _ONTOLOGY_FP_TS) < 1.0:
        fingerprint = _ONTOLOGY_FINGERPRINT
    else:
        fingerprint = _source_fingerprint()
    key = (_PROJECT_ROOT, head, fingerprint, max_commits, min_count)
    cached = _COCHANGE_CACHE.get(key)
    if cached is not None:
        return cached
    from infra.code_intel.cochange import mine_git_cochanges

    matrix = mine_git_cochanges(
        repo_dir=_PROJECT_ROOT, max_commits=max_commits, min_count=min_count
    )
    if len(_COCHANGE_CACHE) >= 8:
        _COCHANGE_CACHE.clear()
    _COCHANGE_CACHE[key] = matrix
    return matrix


def _load_fresh_snapshot_graph() -> Any | None:
    """Load a prebuilt graph snapshot when it matches the current source tree."""
    from infra.code_intel.snapshot import (
        graph_from_snapshot,
        read_snapshot,
        source_fingerprint,
    )

    env_path = os.environ.get("COLMENA_GRAPH_SNAPSHOT", "").strip()
    if env_path:
        path = env_path if os.path.isabs(env_path) else os.path.join(_PROJECT_ROOT, env_path)
    else:
        candidate = os.path.join(_data_dir(), "graph.snapshot.json.gz")
        safe = _safe_path(candidate)
        if not safe:
            return None
        path = safe
    if not os.path.isfile(path):
        return None
    try:
        snapshot = read_snapshot(path)
    except ValueError:
        return None
    source = snapshot.get("source") if isinstance(snapshot.get("source"), dict) else {}
    trust = os.environ.get("COLMENA_SNAPSHOT_TRUST", "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    if not trust and source.get("source_signature") != source_fingerprint(_PROJECT_ROOT):
        log.info("snapshot.stale_ignored", path=path)
        return None
    try:
        return graph_from_snapshot(snapshot, target_root=_PROJECT_ROOT)
    except ValueError:
        # A structurally invalid (e.g. poisoned/truncated) snapshot must
        # degrade to a rebuild, never crash graph loading.
        log.info("snapshot.invalid_ignored", path=path)
        return None


def _get_ontology(force: bool = False) -> Any:
    global _ONTOLOGY_CACHE, _ONTOLOGY_TS, _ONTOLOGY_FINGERPRINT, _ONTOLOGY_FP_TS
    global _ONTOLOGY_ERROR, _ONTOLOGY_SOURCE
    now = time.time()
    with _ONTOLOGY_LOCK:
        if _ONTOLOGY_CACHE is not None and not force:
            ttl_expired = (now - _ONTOLOGY_TS) > _ONTOLOGY_TTL
            fingerprint_changed = False
            if not ttl_expired and (now - _ONTOLOGY_FP_TS) > 1.0:
                current_fp = _source_fingerprint()
                _ONTOLOGY_FP_TS = now
                if current_fp != _ONTOLOGY_FINGERPRINT:
                    fingerprint_changed = True
                else:
                    _ONTOLOGY_FINGERPRINT = current_fp
            if not ttl_expired and not fingerprint_changed:
                return _ONTOLOGY_CACHE
        try:
            snapshot_graph = _load_fresh_snapshot_graph()
            if snapshot_graph is not None:
                _ONTOLOGY_CACHE = snapshot_graph
                _ONTOLOGY_TS = time.time()
                _ONTOLOGY_FP_TS = _ONTOLOGY_TS
                _ONTOLOGY_FINGERPRINT = _source_fingerprint()
                _ONTOLOGY_ERROR = None
                _ONTOLOGY_SOURCE = "snapshot"
                return _ONTOLOGY_CACHE
            from infra.code_intel import build_ontology
            graph = build_ontology(_PROJECT_ROOT)
            _ONTOLOGY_CACHE = graph
            _ONTOLOGY_TS = time.time()
            _ONTOLOGY_FP_TS = _ONTOLOGY_TS
            _ONTOLOGY_FINGERPRINT = _source_fingerprint()
            _ONTOLOGY_ERROR = None
            _ONTOLOGY_SOURCE = "built"
            return _ONTOLOGY_CACHE
        except Exception as exc:
            _ONTOLOGY_ERROR = f"{type(exc).__name__}: {exc}"
            log.warning(
                "ontology.build_failed", repo_root=_PROJECT_ROOT, error=_ONTOLOGY_ERROR
            )
            return None


def _server_commit() -> str | None:
    global _SERVER_COMMIT, _SERVER_COMMIT_LOADED
    if not _SERVER_COMMIT_LOADED:
        _SERVER_COMMIT_LOADED = True
        try:
            import subprocess
            package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            res = subprocess.run(
                ["git", "-C", package_root, "-c", "core.fsmonitor=false", "rev-parse", "--short", "HEAD"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=2,
            )
            if res.returncode == 0 and res.stdout.strip():
                _SERVER_COMMIT = res.stdout.strip()
        except Exception:
            pass
    return _SERVER_COMMIT


def _git_head(root: str) -> str | None:
    git_dir = os.path.join(root, ".git")
    if os.path.isdir(git_dir):
        try:
            with open(os.path.join(git_dir, "HEAD"), "r", encoding="utf-8") as fh:
                head = fh.read().strip()
            if re.match(r"^[0-9a-fA-F]{40}$", head):
                return head
            if head.startswith("ref: "):
                ref = head[5:].strip()
                ref_path = os.path.join(git_dir, *ref.split("/"))
                if os.path.isfile(ref_path):
                    with open(ref_path, "r", encoding="utf-8") as fh:
                        value = fh.read().strip()
                    if re.match(r"^[0-9a-fA-F]{40}$", value):
                        return value
                packed = os.path.join(git_dir, "packed-refs")
                if os.path.isfile(packed):
                    with open(packed, "r", encoding="utf-8", errors="replace") as fh:
                        for line in fh:
                            line = line.strip()
                            if line.startswith(("#", "^")) or not line:
                                continue
                            parts = line.split()
                            if len(parts) >= 2 and parts[1] == ref:
                                return parts[0]
        except OSError:
            pass
    import subprocess

    try:
        res = subprocess.run(
            ["git", "-C", root, "rev-parse", "HEAD"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    head = res.stdout.strip()
    return head or None


def _source_tree_sha256(root: str) -> str:
    """Byte hash of Python sources (matches coverage_contexts manifest)."""
    excluded = {
        ".git", ".venv", "venv", "__pycache__",
        ".pytest_cache", ".mypy_cache", ".ruff_cache",
    }
    digest = hashlib.sha256()
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(
                name for name in dirnames
                if not _skipped_source_dir(name, excluded)
                and not _is_link_or_junction(os.path.join(dirpath, name))
            )
            for filename in sorted(filenames):
                if not filename.endswith(".py"):
                    continue
                path = os.path.join(dirpath, filename)
                if _is_link_or_junction(path):
                    continue
                rel = os.path.relpath(path, root).replace("\\", "/")
                digest.update(rel.encode("utf-8"))
                digest.update(b"\0")
                try:
                    with open(path, "rb") as fh:
                        digest.update(fh.read())
                except OSError:
                    continue
                digest.update(b"\0")
    except OSError:
        pass
    return digest.hexdigest()


def _coverage_status(cov_path: str) -> dict[str, Any]:
    """Report whether coverage_contexts.json exists and matches its manifest."""
    if not os.path.isfile(cov_path):
        return {
            "used": False,
            "state": "missing",
            "hint": "run `colmena coverage-contexts --path <repo>` to enable dynamic test selection",
        }
    info: dict[str, Any] = {"used": True, "state": "unknown"}
    manifest_path = os.path.splitext(cov_path)[0] + ".manifest.json"
    if not os.path.isfile(manifest_path):
        info["reason"] = "coverage manifest missing"
        return info
    try:
        manifest = json.loads(open(manifest_path, "r", encoding="utf-8").read())
    except (OSError, ValueError):
        info["reason"] = "coverage manifest unreadable"
        return info
    if not isinstance(manifest, dict):
        info["reason"] = "coverage manifest invalid"
        return info
    cov_meta = manifest.get("coverage_json")
    expected_bytes = cov_meta.get("bytes") if isinstance(cov_meta, dict) else None
    try:
        actual_bytes = os.path.getsize(cov_path)
    except OSError:
        actual_bytes = None
    if (
        isinstance(expected_bytes, int)
        and actual_bytes is not None
        and actual_bytes != expected_bytes
    ):
        info.update(
            state="stale",
            reason=f"coverage file size changed ({actual_bytes} != {expected_bytes})",
        )
        return info
    expected_tree = manifest.get("source_tree_sha256")
    if isinstance(expected_tree, str) and expected_tree:
        if _source_tree_sha256(_PROJECT_ROOT) != expected_tree:
            info.update(
                state="stale",
                reason="source tree changed since coverage generation",
            )
            return info
    generation = manifest.get("generation")
    gen_dict = generation if isinstance(generation, dict) else {}
    exit_code = gen_dict.get("pytest_exit_code")
    mode = gen_dict.get("mode")
    partial = bool(gen_dict.get("partial")) or (
        isinstance(exit_code, int) and exit_code != 0
    ) or mode == "fast"
    info["partial"] = partial
    if mode is not None:
        info["mode"] = mode
    if exit_code is not None:
        info["pytest_exit_code"] = exit_code
    if isinstance(gen_dict.get("selected_tests"), list):
        info["selected_tests_count"] = len(gen_dict["selected_tests"])
    git_meta = manifest.get("git")
    stored_head = git_meta.get("head") if isinstance(git_meta, dict) else None
    current_head = _git_head(_PROJECT_ROOT)
    if stored_head and current_head and stored_head != current_head:
        info.update(
            state="stale",
            reason=f"git HEAD changed ({str(stored_head)[:8]} -> {current_head[:8]})",
        )
    elif stored_head and current_head:
        if isinstance(expected_tree, str) and expected_tree:
            info["state"] = "fresh"
        else:
            # Legacy manifest without a tree hash cannot rule out
            # uncommitted changes at the same HEAD: fail closed.
            info.update(
                state="partial",
                partial=True,
                reason="legacy coverage manifest without source_tree_sha256; "
                "uncommitted changes cannot be verified",
            )
    else:
        info["reason"] = "git HEAD unavailable to verify coverage freshness"
    if partial and info["state"] == "fresh":
        info["state"] = "partial"
        if isinstance(exit_code, int) and exit_code != 0:
            info["reason"] = (
                f"target pytest exited with {exit_code}; "
                "coverage may be incomplete for failing tests"
            )
        elif mode == "fast":
            info["reason"] = "fast-mode coverage uses a targeted test subset"
        else:
            info["reason"] = "coverage manifest marks generation as partial"
    return info


def _maybe_auto_refresh_coverage(cov_path: str) -> dict[str, Any] | None:
    flag = os.environ.get("COLMENA_AUTO_COVERAGE_REFRESH", "").strip().lower()
    if flag not in {"1", "true", "yes", "on"}:
        return None
    try:
        from infra.code_intel.coverage_drift import maybe_schedule_coverage_refresh
        return maybe_schedule_coverage_refresh(
            _PROJECT_ROOT, cov_path=cov_path, mode="fast", background=True
        )
    except Exception as exc:
        return {
            "triggered": False,
            "reason": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }


# ── Tools ────────────────────────────────────────────────────────────────────

# ── Code intelligence ────────────────────────────────────────────────────────

def _load_route_profiles(graph: Any) -> tuple[dict[str, Any], str]:
    """Load cached profiles.json endpoints or extract FastAPI/OpenAPI profiles on demand."""
    global _ROUTE_PROFILE_CACHE
    from infra.code_intel.boundary_profiles import extract_profile_data, load_profile_artifact

    artifact = load_profile_artifact(os.path.join(_data_dir(), "profiles.json"))
    if isinstance(artifact, dict) and isinstance(artifact.get("boundaries"), list):
        if any(
            isinstance(item, dict) and item.get("kind") == "endpoint"
            for item in artifact["boundaries"]
        ):
            return artifact, "artifact"
    if (
        _ROUTE_PROFILE_CACHE is not None
        and _ROUTE_PROFILE_CACHE[0] is graph
        and _ROUTE_PROFILE_CACHE[1] == _PROJECT_ROOT
    ):
        return _ROUTE_PROFILE_CACHE[2], "computed"
    data = extract_profile_data(graph, _PROJECT_ROOT, ["fastapi", "openapi"])
    _ROUTE_PROFILE_CACHE = (graph, _PROJECT_ROOT, data)
    return data, "computed"


@_tool
async def search_code(
    query: Annotated[str, Field(description="Symbol name, partial name, docstring keyword, or natural query to search for.")],
    limit: Annotated[int, Field(description="Maximum number of ranked hits to return (1-100; default 10).")] = 10,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
    mode: Annotated[str, Field(description="Search mode: 'lexical' (default), 'semantic' (local embeddings via [semantic] extra), or 'hybrid' (RRF lexical+semantic).")] = "lexical",
) -> str:
    """Search the indexed code graph for functions, classes and files by name, qualified name or docstring.

    Returns a JSON array of ranked hits with name, type, file, line/module and docstring preview. If nothing matches, returns token-overlap and fuzzy suggestions annotated `suggested: true`. Optional `mode='semantic'`/`'hybrid'` uses local embeddings when the [semantic] extra is installed. Use this to locate symbols or files; use read_file to inspect contents or explain_symbol for callers/callees. Read-only; requires an indexed repository.
    """
    graph = _get_ontology()
    if not graph:
        return _render_json({"error": "ontology not built"}, compact=compact, max_tokens=max_tokens)
    try:
        safe_limit = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        safe_limit = 10
    search_mode = (mode or "lexical").strip().lower()
    if search_mode not in {"lexical", "semantic", "hybrid"}:
        return _render_json(
            {"error": "mode must be lexical, semantic or hybrid"},
            compact=compact,
            max_tokens=max_tokens,
        )
    if search_mode == "lexical":
        from infra.code_intel import search_symbols
        results = search_symbols(graph, query, safe_limit)
        return _render_json(results, compact=compact, max_tokens=max_tokens)
    from infra.code_intel.semantic_search import (
        INSTALL_HINT,
        SemanticSearchUnavailable,
        default_model_cache_dir,
        default_model_name,
        hybrid_search_symbols,
        semantic_search_symbols,
    )
    try:
        kwargs = {
            "model_name": default_model_name(),
            "cache_dir": os.path.join(_data_dir(), "semantic"),
            "model_cache_dir": default_model_cache_dir(),
        }
        if search_mode == "semantic":
            results = semantic_search_symbols(
                graph,
                query,
                safe_limit,
                model_name=kwargs["model_name"],
                cache_dir=kwargs["cache_dir"],
                model_cache_dir=kwargs["model_cache_dir"],
            )
        else:
            results = hybrid_search_symbols(
                graph,
                query,
                safe_limit,
                model_name=kwargs["model_name"],
                cache_dir=kwargs["cache_dir"],
                model_cache_dir=kwargs["model_cache_dir"],
            )
    except SemanticSearchUnavailable as exc:
        return _render_json(
            {"error": str(exc), "mode": search_mode, "install": INSTALL_HINT},
            compact=compact,
            max_tokens=max_tokens,
        )
    except Exception as exc:
        return _render_json(
            {"error": f"semantic search failed: {type(exc).__name__}: {exc}", "mode": search_mode},
            compact=compact,
            max_tokens=max_tokens,
        )
    return _render_json(results, compact=compact, max_tokens=max_tokens)


@_tool
async def explain_symbol(
    symbol: Annotated[str, Field(description="Exact or qualified symbol name to explain (e.g. Context or Alpha.run).")],
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Explain one indexed symbol: definition location, direct callers and callees, affected modules and ADR references.

    Returns a JSON object for a quick 360-degree summary of a function or class. Use after search_code when you need context around one symbol; use impact_analysis for deeper tiered blast radius. Read-only; returns an error object if the symbol is not indexed.
    """
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built"})
    from infra.code_intel import explain_symbol as _explain
    return _render_json(_explain(graph, symbol), compact=compact, max_tokens=max_tokens)


@_tool
async def trace_route(
    route: Annotated[str, Field(description="HTTP route such as 'GET /users/{id}' or a path like '/users/123'.")],
    method: Annotated[str | None, Field(description="Optional HTTP method filter when route is a bare path.")] = None,
    max_depth: Annotated[int, Field(description="Maximum downstream call hops from the handler (clamped 0-6; default 2).")] = 2,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Trace an HTTP route from boundary profiles to its handler, callers and downstream call chain.

    Matches FastAPI/OpenAPI endpoint boundaries (extracting profiles on demand if colmena profile was not run), resolves the handler function in the indexed graph, lists file/frontend callers from profile links, and follows call edges downstream up to max_depth. Returns boundary, handler, callers, downstream_calls and suggestions when not found. Read-only.
    """
    graph = _get_ontology()
    if not graph:
        return _render_json({"error": "ontology not built"}, compact=compact, max_tokens=max_tokens)
    from infra.code_intel.route_tracer import trace_http_route
    try:
        profile_data, source = _load_route_profiles(graph)
        result = trace_http_route(
            graph,
            _PROJECT_ROOT,
            route,
            method=method,
            max_depth=max_depth,
            profile_data=profile_data,
            profile_source=source,
        )
    except ValueError as exc:
        result = {"error": str(exc)}
    return _render_json(result, compact=compact, max_tokens=max_tokens)


@_tool
async def impact_analysis(
    symbol: Annotated[str, Field(description="Symbol name to analyze; choose a precise name from search_code first.")],
    max_depth: Annotated[int, Field(description="Maximum hops for transitive callers (clamped 2-6; default 3).")] = 3,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Compute a tiered blast radius for one symbol: L1 direct callers/callees, L2 transitive callers, L3 hot/fragile nodes, affected modules, risk level and recommended real test files.

    Use before changing or deleting a function or class. Call edges are static heuristic candidates (name based, not a type-resolved oracle), so treat callers as candidates. Returns compact JSON with l1_direct, l2_transitive, l3_hot_fragile and recommended_tests. Read-only.
    """
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built"})
    from infra.code_intel import analyze_impact
    return _render_json(analyze_impact(graph, symbol, max_depth=max_depth).to_compact_dict(), compact=compact, max_tokens=max_tokens)


@_tool
async def impact_analysis_batch(
    symbols: Annotated[list[str], Field(description="List of symbol names to analyze in one call.")],
    max_depth: Annotated[int, Field(description="Maximum hops for transitive callers per symbol (clamped 2-6; default 3).")] = 3,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Compute tiered blast-radius summaries for several symbols in one call.

    Use for multi-symbol refactors or PRs instead of calling impact_analysis repeatedly; semantics and the heuristic call-graph caveat are identical. Returns JSON keyed by symbol with L1/L2/L3 data and recommended tests. Read-only.
    """
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built"})
    from infra.code_intel.impact_analyzer import analyze_impact_batch
    return _render_json(analyze_impact_batch(graph, symbols, max_depth=max_depth), compact=compact, max_tokens=max_tokens)


@_tool
async def select_tests(
    changed_files: Annotated[list[str], Field(description="Repo-relative changed file paths, e.g. ['src/app.py'].")],
    max_depth: Annotated[int, Field(description="Maximum graph hops from changed files to tests (clamped 1-6; default 2).")] = 2,
    changed_lines: Annotated[dict[str, list[int]] | None, Field(description="Optional map of repo-relative path to changed 1-based line numbers for hunk-level precision.")] = None,
    use_git_diff: Annotated[bool, Field(description="When true and changed_lines is empty, parse the current git diff for changed_files.")] = False,
    granularity: Annotated[str, Field(description="'hunk' (default, exact changed lines) or 'enclosing_symbol' (any line in the enclosing function/method).")] = "hunk",
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Select a minimal ranked set of existing regression tests covering changed files or lines.

    Combines static imports, call graph, naming conventions and fresh dynamic coverage contexts; returns selected tests with reasons/confidence, suite reduction, a runner-aware command (pytest, cargo grouped by crate, go test or vitest), fallback flag, coverage freshness and missing/unindexed diagnostics. Use before running tests for a change. It never invents test files and fails closed on stale graphs. Read-only.
    """
    if granularity not in {"hunk", "enclosing_symbol"}:
        return json.dumps({"error": "granularity must be hunk or enclosing_symbol"})
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built"})
    from infra.code_intel.test_selector import (
        build_test_command,
        load_line_coverage_from_json,
        observed_coverage_from_line_coverage,
        parse_git_diff_changed_lines,
        select_tests_for_changes,
    )
    cov_path = os.path.join(_data_dir(), "coverage_contexts.json")
    coverage_info = _coverage_status(cov_path)
    if coverage_info.get("state") in {"missing", "stale"}:
        refresh = _maybe_auto_refresh_coverage(cov_path)
        if refresh is not None:
            coverage_info["auto_refresh"] = refresh
    line_cov = load_line_coverage_from_json(cov_path)
    obs_cov = observed_coverage_from_line_coverage(line_cov) if line_cov else None
    norm_changed = [_normalize_rel_path(f) for f in changed_files]
    parsed_lines: dict[str, set[int]] | None = (
        {_normalize_rel_path(k): set(v) for k, v in changed_lines.items()}
        if changed_lines
        else None
    )
    if use_git_diff and not parsed_lines:
        import subprocess
        try:
            diff_res = subprocess.run(
                [
                    "git", "-C", _PROJECT_ROOT, "-c", "core.fsmonitor=false", "diff",
                    "--no-ext-diff", "--no-textconv", "-U0", "HEAD", "--", *norm_changed,
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            diff_res = None
        if diff_res is not None and diff_res.returncode == 0 and diff_res.stdout:
            parsed_lines = parse_git_diff_changed_lines(diff_res.stdout)
    selected = select_tests_for_changes(
        graph,
        norm_changed,
        max_depth=max_depth,
        observed_coverage=obs_cov,
        changed_lines=parsed_lines,
        line_coverage=line_cov or None,
        granularity=granularity,
        observed_coverage_is_fresh=(coverage_info.get("state") == "fresh"),
    )
    # Fail closed on stale graphs: never recommend test files that do not exist on disk.
    existing_tests: list[dict[str, Any]] = []
    missing_tests: list[str] = []
    for item in selected.get("selected_tests", []):
        tf = _normalize_rel_path(str(item.get("test_file", "")))
        safe = _safe_path(tf)
        if safe and os.path.isfile(safe):
            item["test_file"] = tf
            existing_tests.append(item)
        else:
            missing_tests.append(tf)
    if missing_tests:
        selected["selected_tests"] = existing_tests
        selected["selected_count"] = len(existing_tests)
        total = int(selected.get("total_test_files", 0) or 0)
        selected["reduction_pct"] = (
            round((1.0 - (len(existing_tests) / total)) * 100.0, 1)
            if total > 0 and existing_tests
            else 0.0
        )
        selected["fallback_full_suite"] = len(existing_tests) == 0
        _file_modules = {
            str(n.get("name", "")).replace("\\", "/"): str(n.get("module", ""))
            for n in graph.nodes.values()
            if n.get("type") == "file"
        }
        selected["pytest_command"] = build_test_command(
            [item["test_file"] for item in existing_tests],
            file_modules=_file_modules,
            fallback_files=[str(f) for f in norm_changed],
        )
        selected["missing_test_files"] = missing_tests
    indexed = _indexed_file_paths(graph)
    unindexed = [f for f in norm_changed if f not in indexed]
    selected["unindexed_changed_files"] = unindexed
    selected["index_complete"] = not unindexed
    selected["selection_mode"] = "dynamic" if (line_cov or obs_cov) else "static"
    selected["granularity"] = granularity
    selected["coverage"] = coverage_info
    selected["repo_root"] = _PROJECT_ROOT
    return _render_json(selected, compact=compact, max_tokens=max_tokens)


@_tool
async def verify_claim(
    claim_type: Annotated[str, Field(description="Claim type: no_callers, unused_symbol, has_callers, has_transitive_callers, no_transitive_callers, no_importers, symbol_exists, no_core_violation, or profile-backed endpoint_*/channel_*/schema_*.")],
    target: Annotated[str, Field(description="Symbol name, repo-relative file path, or profile target the claim refers to.")],
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Audit a claim against the deterministic indexed graph and return CONFIRMED or REFUTED with evidence.

    Supported claim types: no_callers, unused_symbol, has_callers, has_transitive_callers, no_transitive_callers, no_importers, symbol_exists, no_core_violation, plus profile-backed endpoint_*, channel_* and schema_* claims. Use to check caller/importer/liveness assertions; this tests internal consistency with the indexed graph, not independent semantic truth, and depends on parsed call/import edges. Read-only.
    """
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built"})
    from infra.code_intel.boundary_profiles import load_profile_artifact
    from infra.code_intel.claim_verifier import verify_claim as _verify

    profile_data = load_profile_artifact(os.path.join(_data_dir(), "profiles.json"))
    return _render_json(
        _verify(graph, claim_type, target, profile_data=profile_data),
        compact=compact,
        max_tokens=max_tokens,
    )


@_tool
async def find_coverage_blindspots(
    min_importers: Annotated[int, Field(description="Minimum number of importing files for a file to be flagged (default 2).")] = 2,
    min_churn: Annotated[int, Field(description="Minimum git churn count in the last 100 commits (default 2).")] = 2,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Find high-fan-in or high-churn files lacking in-process observed coverage, plus dead-code candidates.

    Uses the indexed graph, recent git churn and optional dynamic coverage contexts; returns a JSON report with blindspots and dead-code candidates. Use to prioritize test coverage work; dead-code findings are conservative and are not proof under reflection or dynamic dispatch. Read-only.
    """
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built"})
    from collections import Counter
    import subprocess
    from infra.code_intel.graph_diagnostics import find_coverage_blindspots as _find_blindspots
    from infra.code_intel.test_selector import load_observed_coverage_from_json

    cov_path = os.path.join(_data_dir(), "coverage_contexts.json")
    obs_cov = load_observed_coverage_from_json(cov_path)
    churn: Counter[str] = Counter()
    try:
        res = subprocess.run(
            ["git", "-C", _PROJECT_ROOT, "-c", "core.fsmonitor=false", "log", "-n100", "--name-only", "--pretty=format:"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        res = None
    if res is not None and res.returncode == 0:
        for ln in res.stdout.splitlines():
            p = ln.strip().replace("\\", "/")
            if p.endswith(".py"):
                churn[p] += 1
    return _render_json(
        _find_blindspots(graph, observed_coverage=obs_cov, file_churn=dict(churn), min_importers=min_importers, min_churn=min_churn),
        compact=compact,
        max_tokens=max_tokens,
    )


@_tool
async def find_hidden_coupling(
    min_count: Annotated[int, Field(description="Minimum co-change count for a file pair (default 2).")] = 2,
    min_weight: Annotated[float, Field(description="Minimum normalized co-change weight (0-1; default 0.25).")] = 0.25,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Detect file pairs that co-change frequently in git history but have no AST/import edge between them.

    Scans the last 120 commits and returns ranked pairs with co-change count/weight and confidence for architectural review. Co-change is correlation, not proof of a dependency. Use during architecture audits or PR-risk deep dives. Read-only.
    """
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built"})
    from infra.code_intel.graph_diagnostics import find_hidden_coupling as _find_hidden

    cochange = _get_cochange_matrix(max_commits=120, min_count=min_count)
    return _render_json(
        _find_hidden(graph, cochange, min_count=min_count, min_weight=min_weight),
        compact=compact,
        max_tokens=max_tokens,
    )


@_tool
async def pack_context(
    seed_file: Annotated[str, Field(description="Repo-relative path of the seed file to pack context for; it must be indexed.")],
    token_budget: Annotated[int, Field(description="Total token budget for seed plus neighbors (clamped 1-50000; default 3000).")] = 3000,
    top_k: Annotated[int, Field(description="Maximum ranked impacted neighbors to include (clamped 1-50; default 8).")] = 8,
    seed_token_budget: Annotated[int, Field(description="Optional token cap for the seed file itself; 0 uses half of token_budget.")] = 0,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Build a token-budgeted context pack for one indexed file: seed content plus signatures/docstrings of top-K graph-impacted neighbors.

    Low-signal neighbors below 0.12 of the top candidate score are filtered by default. Use before reading many files manually; returns text plus token accounting (tokens_used, neighbor_tokens, neighbor_token_share, neighbors_filtered_by_score). Discovery aid, not a change oracle; seed_file must stay inside the repository. Read-only.
    """
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built", "repo_root": _PROJECT_ROOT})
    safe_seed = _safe_path(seed_file)
    if not safe_seed:
        return json.dumps({
            "error": "seed_file must stay inside the project root",
            "code": "seed_outside_root",
            "seed_file": seed_file,
            "repo_root": _PROJECT_ROOT,
        }, indent=2)
    rel_seed = _normalize_rel_path(safe_seed)
    indexed = _indexed_file_paths(graph)
    if not os.path.isfile(safe_seed) or rel_seed not in indexed:
        return json.dumps({
            "error": f"seed_not_indexed: {rel_seed} is not an indexed file in {_PROJECT_ROOT}",
            "code": "seed_not_indexed",
            "seed_file": rel_seed,
            "repo_root": _PROJECT_ROOT,
            "indexed_file_count": len(indexed),
        }, indent=2)
    from infra.code_intel.context_packer import pack_context as _pack

    try:
        safe_budget = max(1, min(int(token_budget), 50_000))
        safe_seed_budget = max(0, min(int(seed_token_budget), 50_000))
        safe_top_k = max(1, min(int(top_k), 50))
    except (TypeError, ValueError):
        return json.dumps({"error": "token_budget/top_k must be integers"})
    cochange = _get_cochange_matrix(max_commits=120, min_count=2)
    try:
        packed = _pack(
            graph,
            rel_seed,
            root_dir=_PROJECT_ROOT,
            cochange_matrix=cochange,
            token_budget=safe_budget,
            top_k=safe_top_k,
            seed_token_budget=safe_seed_budget if safe_seed_budget > 0 else None,
        )
    except (ValueError, OSError) as exc:
        return json.dumps({"error": str(exc)[:200], "repo_root": _PROJECT_ROOT})
    packed["repo_root"] = _PROJECT_ROOT
    return _render_json(packed, compact=compact, max_tokens=max_tokens)


@_tool
async def pr_risk_report(
    changed_files: Annotated[list[str], Field(description="Repo-relative changed file paths to assess for PR risk.")],
    use_git_diff: Annotated[bool, Field(description="When true, parse the current git diff for changed files instead of only names.")] = False,
    top_k: Annotated[int, Field(description="Number of impacted files/tests to rank (default 8).")] = 8,
    granularity: Annotated[str, Field(description="'hunk' (default) or 'enclosing_symbol' for line-level test selection.")] = "hunk",
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Generate a PR risk gate report for changed files: hub fan-in, blast radius, required tests and co-change candidates.

    Returns risk_level/risk_score/risk_factors, impacted_files, probable_cochanges (weight >= 0.6), suggested_cochanges (weight >= 0.25 with confidence), required_tests, test reduction and explicit coverage freshness/unindexed-file diagnostics. Use before opening or merging a PR; risk is heuristic and callers are candidates. Read-only.
    """
    if granularity not in {"hunk", "enclosing_symbol"}:
        return json.dumps({"error": "granularity must be hunk or enclosing_symbol"})
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built"})
    import subprocess
    from infra.code_intel.pr_risk import build_pr_risk_report
    from infra.code_intel.test_selector import (
        load_line_coverage_from_json,
        observed_coverage_from_line_coverage,
        parse_git_diff_changed_lines,
    )

    cov_path = os.path.join(_data_dir(), "coverage_contexts.json")
    coverage_info = _coverage_status(cov_path)
    if coverage_info.get("state") in {"missing", "stale"}:
        refresh = _maybe_auto_refresh_coverage(cov_path)
        if refresh is not None:
            coverage_info["auto_refresh"] = refresh
    line_cov = load_line_coverage_from_json(cov_path)
    obs_cov = observed_coverage_from_line_coverage(line_cov) if line_cov else None
    norm_changed = [_normalize_rel_path(f) for f in changed_files]
    indexed = _indexed_file_paths(graph)
    missing_files = [f for f in norm_changed if f not in indexed]
    cochange = _get_cochange_matrix(max_commits=120, min_count=2)
    parsed_lines = None
    if use_git_diff:
        try:
            diff_res = subprocess.run(
                [
                    "git", "-C", _PROJECT_ROOT, "-c", "core.fsmonitor=false", "diff",
                    "--no-ext-diff", "--no-textconv", "-U0", "HEAD", "--", *norm_changed,
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            diff_res = None
        if diff_res is not None and diff_res.returncode == 0 and diff_res.stdout:
            parsed_lines = parse_git_diff_changed_lines(diff_res.stdout)
    report_data = build_pr_risk_report(
        graph,
        norm_changed,
        cochange_matrix=cochange,
        observed_coverage=obs_cov,
        changed_lines=parsed_lines,
        line_coverage=line_cov or None,
        top_k=top_k,
        granularity=granularity,
        observed_coverage_is_fresh=(coverage_info.get("state") == "fresh"),
    )
    reasons: list[str] = []
    if not norm_changed:
        reasons.append("no changed files provided")
    if missing_files:
        reasons.append(
            "changed files not present in the current ontology index: " + ", ".join(missing_files)
        )
    if coverage_info.get("state") != "fresh":
        reasons.append(
            f"coverage.state={coverage_info.get('state')}; required tests rely on static graph evidence"
        )
    if missing_files or not norm_changed:
        report_data["risk_level"] = "UNKNOWN"
    report_data["risk_status"] = "incomplete" if reasons else "complete"
    report_data["risk_reasons"] = reasons
    report_data["missing_files"] = missing_files
    report_data["index_complete"] = not missing_files
    report_data["repo_root"] = _PROJECT_ROOT
    report_data["granularity"] = granularity
    report_data["coverage"] = coverage_info
    return _render_json(report_data, compact=compact, max_tokens=max_tokens)


@_tool
async def get_code_stats(
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Return deterministic codebase statistics from the indexed ontology.

    Reports module, file, function and class totals plus per-module counts. Module identity is manifest-aware for Rust (Cargo.toml package.name), Go (go.mod module path) and TS/JS (nearest package.json name); Python keeps path-based modules. Use to orient yourself in a repository or verify indexing coverage. Read-only; takes no parameters.
    """
    graph = _get_ontology()
    if not graph:
        return json.dumps({"error": "ontology not built", "repo_root": _PROJECT_ROOT})
    modules = [{"name": m.name, "files": m.file_count,
                "functions": m.function_count, "classes": m.class_count}
               for m in sorted(graph.modules, key=lambda x: x.file_count, reverse=True)]
    return _render_json({"repo_root": _PROJECT_ROOT,
                       "total_files": sum(m.file_count for m in graph.modules),
                       "total_nodes": graph.node_count, "total_edges": graph.edge_count,
                       "modules": modules}, compact=compact, max_tokens=max_tokens)


@_tool
async def find_circular_dependencies(
    max_depth: Annotated[int, Field(description="Maximum cycle length to search (clamped 2-6; default 4).")] = 4,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Find circular function call chains of length 2..max_depth in the indexed call graph.

    Requires the optional [storage] LadybugDB index; returns a bounded JSON list of cycles with functions/modules. Use for architecture audits; call edges are static heuristic candidates. Read-only.
    """
    conn = _get_ladybug()
    if not conn:
        return json.dumps({"error": "LadybugDB not available"})
    depth = max(2, min(int(max_depth), 6))
    hop_upper = depth - 1
    try:
        r = conn.execute(
            f"MATCH (a:CodeFunction)-[:FUNCTION_CALLS*1..{hop_upper}]->(b:CodeFunction)-[:FUNCTION_CALLS]->(a)"
            " WHERE a.id < b.id"
            " RETURN DISTINCT a.name, a.module, b.name, b.module LIMIT 30"
        )
        rows = r.get_all() if hasattr(r, 'get_all') else []
        return _render_json({"circular_count": len(rows),
            "cycles": [{"fn_a": str(r[0]), "mod_a": str(r[1]), "fn_b": str(r[2]), "mod_b": str(r[3])} for r in rows]},
            compact=compact, max_tokens=max_tokens)
    except Exception as e:
        return json.dumps({"error": str(e)[:200]})
    finally:
        conn.close()


# GG GRAPH (5) GGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGG

def _mask_cypher_for_limit_scan(query: str) -> str:
    """Mask string literals, identifiers and comments preserving length/positions."""
    out = list(query)
    i = 0
    n = len(query)
    while i < n:
        ch = query[i]
        if ch in {"'", '"', "`"}:
            quote = ch
            out[i] = " "
            i += 1
            while i < n:
                if quote != "`" and query[i] == "\\" and i + 1 < n:
                    out[i] = out[i + 1] = " "
                    i += 2
                    continue
                if query[i] == quote:
                    out[i] = " "
                    i += 1
                    if quote != "`" and i < n and query[i] == quote:
                        out[i] = " "
                        i += 1
                        continue
                    break
                if query[i] != "\n":
                    out[i] = " "
                i += 1
            continue
        if query.startswith("//", i) or query.startswith("--", i):
            while i < n and query[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if query.startswith("/*", i):
            while i < n:
                if query.startswith("*/", i):
                    out[i] = out[i + 1] = " "
                    i += 2
                    break
                if query[i] != "\n":
                    out[i] = " "
                i += 1
            continue
        i += 1
    return "".join(out)


@_tool
async def query_code_graph(
    cypher: Annotated[str, Field(description="Read-only Cypher query against the LadybugDB code graph schema; write/DDL/COPY/EXPORT and multi-statement queries are rejected.")],
    limit: Annotated[int, Field(description="Maximum rows/materialization bound (clamped 1-500; default 50); an existing numeric LIMIT is clamped.")] = 50,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Run a read-only Cypher query against the optional LadybugDB code graph.

    Requires --full and [storage]. The guard rejects write/DDL/COPY/EXPORT/multi-statement queries; LIMIT is injected/clamped to bound materialization and rows are returned as JSON data. Use for advanced custom graph queries; prefer dedicated tools for common tasks. Read-only.
    """
    from core.cypher_guard import validate_readonly_cypher
    err = validate_readonly_cypher(cypher)
    if err:
        return json.dumps({"error": err})
    conn = _get_ladybug()
    if not conn:
        return json.dumps({"error": "LadybugDB not available"})
    try:
        safe_limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        safe_limit = 50
    try:
        # Bound materialization in the engine, not just the output slice:
        # clamp every numeric LIMIT and inject one when the validated query
        # has none, ignoring LIMIT tokens inside strings/comments/backticks.
        raw = cypher.strip()
        if raw.endswith(";"):
            raw = raw[:-1].rstrip()
        masked = _mask_cypher_for_limit_scan(raw)
        limit_tokens = list(re.finditer(r"\bLIMIT\b", masked, re.IGNORECASE))
        numeric_limits = list(re.finditer(r"\bLIMIT\s+(\d+)\b", masked, re.IGNORECASE))
        if len(numeric_limits) < len(limit_tokens):
            return json.dumps({"error": "LIMIT must be an integer literal"})
        if numeric_limits:
            parts: list[str] = []
            last = 0
            for match in numeric_limits:
                start, end = match.span(1)
                parts.append(raw[last:start])
                parts.append(str(min(int(match.group(1)), safe_limit)))
                last = end
            parts.append(raw[last:])
            exec_cypher = "".join(parts)
        else:
            # Newline protects against a trailing // line comment swallowing LIMIT.
            exec_cypher = f"{raw}\nLIMIT {safe_limit}"
        r = conn.execute(exec_cypher)
        rows = r.get_all() if hasattr(r, 'get_all') else []
        clean = [[str(c) if not isinstance(c, (int, float, bool)) else c for c in row] for row in rows[:safe_limit]]
        return _render_json({"data": clean}, compact=compact, max_tokens=max_tokens)
    except Exception as e:
        return json.dumps({"error": str(e)[:300]})
    finally:
        conn.close()


@_tool
async def find_hot_functions(
    threshold: Annotated[int, Field(description="Minimum cyclomatic complexity to report (default 10).")] = 10,
    limit: Annotated[int, Field(description="Maximum functions to return (clamped 1-500; default 20).")] = 20,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Find indexed functions whose cyclomatic complexity exceeds threshold, ordered by complexity descending.

    Requires the optional [storage] LadybugDB index and returns name/module/complexity rows. Use to spot refactoring hotspots; complexity is not a coverage or risk score. Read-only.
    """
    conn = _get_ladybug()
    if not conn:
        return json.dumps({"error": "LadybugDB not available"})
    try:
        safe_limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        safe_limit = 20
    try:
        r = conn.execute("MATCH (f:CodeFunction) WHERE f.complexity > $threshold"
                         " RETURN f.name, f.module, f.complexity ORDER BY f.complexity DESC LIMIT $limit",
                         {"threshold": threshold, "limit": safe_limit})
        rows = r.get_all() if hasattr(r, 'get_all') else []
        return _render_json([{"name": str(r[0]), "module": str(r[1]), "complexity": r[2]} for r in rows], compact=compact, max_tokens=max_tokens)
    except Exception as e:
        return json.dumps({"error": str(e)[:200]})
    finally:
        conn.close()


@_tool
async def find_high_coupling_modules(
    min_files: Annotated[int, Field(description="Minimum number of dependent files for a module to be reported (default 5).")] = 5,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """List indexed code modules with at least min_files files depending on them, ordered by dependent-file count.

    Requires the optional [storage] LadybugDB index. Module identity follows repository manifests for Rust/Go/TS-JS. Use to find highly coupled modules for architecture review. Read-only.
    """
    conn = _get_ladybug()
    if not conn:
        return json.dumps({"error": "LadybugDB not available"})
    try:
        r = conn.execute("MATCH (f:CodeFile)-[:DEPENDS_ON]->(m:CodeModule)"
                         " WITH m, count(f) AS files WHERE files >= $min_files"
                         " RETURN m.name, files ORDER BY files DESC",
                         {"min_files": min_files})
        rows = r.get_all() if hasattr(r, 'get_all') else []
        return _render_json([{"module": str(r[0]), "dependent_files": r[1]} for r in rows], compact=compact, max_tokens=max_tokens)
    except Exception as e:
        return json.dumps({"error": str(e)[:200]})
    finally:
        conn.close()


@_tool
async def get_dependency_chain(
    symbol: Annotated[str, Field(description="Symbol name substring to trace in direct caller/callee edges.")],
    direction: Annotated[str, Field(description="'upstream' (callers) or 'downstream' (callees); default upstream.")] = "upstream",
    limit: Annotated[int, Field(description="Maximum rows to return (clamped 1-200; default 20).")] = 20,
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Trace direct caller->callee function edges involving symbol, upstream (callers) or downstream (callees).

    Requires the optional [storage] LadybugDB index; returns from/to/module triples as JSON. Use as a lightweight chain locator; call resolution is heuristic and only direct edges are shown. Read-only.
    """
    conn = _get_ladybug()
    if not conn:
        return json.dumps({"error": "LadybugDB not available"})
    safe_limit = max(1, min(int(limit), 200))
    try:
        if direction == "upstream":
            q = (
                "MATCH (f:CodeFunction)-[:FUNCTION_CALLS]->(t:CodeFunction) "
                f"WHERE t.name CONTAINS $symbol RETURN f.name, t.name, f.module LIMIT {safe_limit}"
            )
        else:
            q = (
                "MATCH (f:CodeFunction)-[:FUNCTION_CALLS]->(t:CodeFunction) "
                f"WHERE f.name CONTAINS $symbol RETURN f.name, t.name, t.module LIMIT {safe_limit}"
            )
        r = conn.execute(q, {"symbol": symbol})
        rows = r.get_all() if hasattr(r, 'get_all') else []
        return _render_json(
            [{"from": str(row[0]), "to": str(row[1]), "module": str(row[2])} for row in rows],
            compact=compact,
            max_tokens=max_tokens,
        )
    except Exception as e:
        return json.dumps({"error": str(e)[:200]})
    finally:
        conn.close()


# GG SYSTEM (3) GGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGG

@_tool
async def get_system_health(
    compact: CompactFlag = False,
    max_tokens: MaxTokensBudget = 0,
) -> str:
    """Report server and repository health: Python version, server pid/commit, target repo/data dir, ontology counts, LadybugDB availability and optional dependency/coverage status.

    Use first to verify that indexing, storage and optional extras are healthy before trusting other tool results. Returns a JSON object with clear availability flags and errors. Read-only; takes no parameters.
    """
    result: dict[str, Any] = {
        "python": sys.version.split()[0] if hasattr(sys, 'version') else "?",
        "repo_root": _PROJECT_ROOT,
        "data_dir": _data_dir(),
        "server_pid": os.getpid(),
        "server_started_at": time.strftime(
            "%Y-%m-%dT%H:%M:%S%z", time.localtime(_SERVER_STARTED_AT)
        ),
        "server_commit": _server_commit(),
        "ontology_source": _ONTOLOGY_SOURCE,
    }
    try:
        from infra.ladybug.blue_green import resolve_active_db
        active_db = resolve_active_db(_data_dir())
        result["ladybug_path"] = active_db
        result["ladybug_path_exists"] = os.path.isfile(active_db)
    except Exception as exc:
        result["ladybug_path"] = None
        result["ladybug_path_error"] = f"{type(exc).__name__}: {exc}"
    conn = _get_ladybug()
    if conn:
        try:
            r = conn.execute("MATCH (n) RETURN count(n)")
            n = r.get_all()[0][0] if hasattr(r, 'get_all') else 0
            result["ladybug_nodes"] = n
            conn.close()
        except Exception as exc:
            result["ladybug_nodes"] = "error"
            result["ladybug_error"] = f"{type(exc).__name__}: {exc}"
    else:
        result["ladybug_nodes"] = "unavailable"
        result["ladybug_error"] = _LADYBUG_ERROR or "unknown"
    graph = _get_ontology()
    result["ontology"] = f"{graph.node_count} nodes, {graph.edge_count} edges" if graph else "not built"
    if not graph:
        result["ontology_error"] = _ONTOLOGY_ERROR or "unknown"
    if graph and isinstance(result.get("ladybug_nodes"), int):
        result["ladybug_matches_ontology"] = result["ladybug_nodes"] == graph.node_count
    # Consolidation A2: graph quality + freshness surface so callers can
    # judge trust without trusting headline counts.
    result["graph_quality"] = _graph_quality_summary(graph) if graph else {
        "freshness": "unknown",
        "note": "ontology not built",
    }
    result["coverage"] = _coverage_status(os.path.join(_data_dir(), "coverage_contexts.json"))
    return _render_json(result, compact=compact, max_tokens=max_tokens)


def _graph_quality_summary(graph: Any) -> dict[str, Any]:
    """Counts that make call-graph trust explicit (A2).

    ``resolution`` splits call edges by endpoint node type: both endpoints
    known functions (``resolved``) vs edges touching missing/unknown nodes
    (``unresolved``). Ambiguous leaf names and the stat-fingerprint caveat
    are reported rather than hidden.
    """
    nodes = graph.nodes
    resolved = 0
    unresolved = 0
    for e in graph.edges:
        if not isinstance(e, dict) or e.get("type") != "calls":
            continue
        src = nodes.get(str(e.get("from")))
        dst = nodes.get(str(e.get("to")))
        if (
            isinstance(src, dict) and isinstance(dst, dict)
            and src.get("type") == "function" and dst.get("type") == "function"
        ):
            resolved += 1
        else:
            unresolved += 1
    from collections import Counter

    leaf_counts = Counter(
        str(n.get("name", "")).lower()
        for n in nodes.values()
        if isinstance(n, dict) and n.get("type") == "function" and n.get("name")
    )
    ambiguous = sum(1 for c in leaf_counts.values() if c > 1)
    try:
        fp_now = _source_fingerprint()
        freshness = "fresh" if fp_now == _ONTOLOGY_FINGERPRINT else "stale"
    except Exception:
        freshness = "unknown"
    return {
        "source": _ONTOLOGY_SOURCE or "unknown",
        "freshness": freshness,
        "fingerprint_note": (
            "stat fingerprint (rel:size:mtime_ns); same-size edits within "
            "one mtime tick can go undetected (REVIEW F10)"
        ),
        "calls_total": resolved + unresolved,
        "calls_resolved": resolved,
        "calls_unresolved": unresolved,
        "unresolved_rate": round(unresolved / (resolved + unresolved), 4)
        if (resolved + unresolved) else 0.0,
        "ambiguous_leaf_names": ambiguous,
    }


_READ_MAX_BYTES = 10 * 1024 * 1024
_READ_SECRET_SUFFIXES = (
    ".pem", ".key", ".p12", ".pfx", ".ppk", ".p8", ".jks",
    ".keystore", ".tfstate", ".tfvars",
)
_READ_SECRET_BASENAMES = {
    ".npmrc",
    ".pypirc",
    ".netrc",
    ".git-credentials",
    ".yarnrc.yml",
    ".envrc",
    "credentials",
    "credentials.json",
    "credentials.ini",
    "auth.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "service-account.json",
}
_READ_SECRET_DIRS = {".git", ".ssh", ".aws", ".kube", ".docker", ".gnupg"}
_READ_ENV_TEMPLATE_BASENAMES = {".env.example", ".env.sample", ".env.template"}
_SECRET_SUFFIX_RE = re.compile(
    r"\.(?:pem|key|p12|pfx|ppk|p8|jks|keystore|tfstate|tfvars)(?:\.|$)"
)


def _read_parts_denied(rel: str) -> bool:
    # Normalise each part the way Windows resolves it: strip an NTFS
    # alternate-data-stream suffix ("cert.pem:hidden", "cert.pem:$DATA")
    # and trailing dots/spaces that the Win32 layer drops. Without this,
    # "cert.pem:$DATA" / "auth.json:hidden" / ".npmrc:$DATA" evaded every
    # basename/suffix check below while still opening the denied file's
    # stream. Applied to every part (dirs and basename) for uniformity.
    parts: list[str] = []
    for raw in rel.replace("\\", "/").split("/"):
        if raw in ("", "."):
            continue
        main = raw.split(":", 1)[0].rstrip(" .")
        if main:
            parts.append(main)
    lower = [p.lower() for p in parts]
    if any(p in _READ_SECRET_DIRS for p in lower):
        if not (lower and lower[-1] in _READ_ENV_TEMPLATE_BASENAMES):
            return True
    basename = lower[-1] if lower else ""
    if not basename:
        return False
    if basename in _READ_ENV_TEMPLATE_BASENAMES:
        return False
    if basename.startswith(".env") or basename.endswith(".env") or ".env." in basename:
        return True
    if basename in _READ_SECRET_BASENAMES:
        return True
    if basename.startswith(("credentials", "service-account")):
        return True
    if _SECRET_SUFFIX_RE.search(basename):
        return True
    if basename.startswith(("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")) and not basename.endswith(".pub"):
        return True
    if "secret" in basename:
        return True
    if len(lower) >= 2 and lower[-2] == ".docker" and basename == "config.json":
        return True
    return False


def _read_denied(safe: str, requested: str | None = None) -> bool:
    """Secret policy for read_file: traversal containment is not enough.

    ``COLMENA_ALLOW_SECRET_FILES=1`` opts out (explicit operator choice);
    by default, credentials-shaped files inside the repo are denied. Both the
    resolved path and the lexically requested path are checked so a symlink
    named ``.env`` cannot alias a benign file.
    """
    if os.environ.get("COLMENA_ALLOW_SECRET_FILES", "").strip().lower() in {
        "1", "true", "yes", "on",
    }:
        return False
    root = os.path.realpath(_PROJECT_ROOT)
    candidates = [safe]
    if requested:
        req_abs = requested if os.path.isabs(requested) else os.path.join(root, requested)
        candidates.append(os.path.normpath(req_abs))
    for candidate in candidates:
        try:
            rel = os.path.relpath(candidate, root)
        except ValueError:
            return True
        if rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel):
            return True
        if _read_parts_denied(rel):
            return True
    return False


@_tool
async def read_file(
    path: Annotated[str, Field(description="Repo-relative file path; absolute paths are accepted only if they stay inside the repository.")],
    offset: Annotated[int, Field(description="0-based line offset at which to start reading (>=0; default 0).")] = 0,
    limit: Annotated[int, Field(description="Maximum number of lines to return (clamped 1-500; default 100).")] = 100,
) -> str:
    """Read numbered lines from a file inside the target repository.

    Paths are resolved against the repo root; traversal and symlink escapes are rejected. Secret-shaped files (.env*, .git/**, keys/credentials) are denied by default unless COLMENA_ALLOW_SECRET_FILES=1, and files over 10 MiB are rejected. Returns numbered lines; use search_code first to locate the path. Read-only.
    """
    safe = _safe_path(path)
    if not safe:
        return json.dumps({"error": "path outside project root"})
    if not os.path.exists(safe):
        return json.dumps({"error": "file not found"})
    if not os.path.isfile(safe):
        return json.dumps({"error": "not a file"})
    if _read_denied(safe, path):
        return json.dumps({"error": "path denied by read_file secret policy", "path": safe})
    try:
        size = os.path.getsize(safe)
        if size > _READ_MAX_BYTES:
            return json.dumps({
                "error": "file too large for read_file",
                "path": safe,
                "size_bytes": size,
                "max_bytes": _READ_MAX_BYTES,
            })
        safe_offset = max(0, int(offset))
        safe_limit = max(1, min(int(limit), 500))
        selected: list[str] = []
        total_lines = 0
        with open(safe, 'r', encoding='utf-8', errors='replace') as f:
            for idx, line in enumerate(f):
                total_lines = idx + 1
                if safe_offset <= idx < safe_offset + safe_limit:
                    selected.append(line)
        numbered = "\n".join(
            f"{safe_offset + i + 1:4d} {line.rstrip()}" for i, line in enumerate(selected)
        )
        payload: dict[str, Any] = {"path": safe, "total_lines": total_lines}
        if len(numbered) > 200_000:
            numbered = numbered[:200_000] + "\n... (truncated)"
            payload["truncated"] = True
        payload["content"] = numbered
        return json.dumps(payload, indent=2)
    except Exception as e:
        return json.dumps({"error": str(e)[:200]})


# ── Entry point ──────────────────────────────────────────────────────────────

def main() -> None:
    if any(arg in sys.argv for arg in ("--version", "-V")):
        print(f"colmena-graph-mcp {__version__}")
        return
    if any(arg in sys.argv for arg in ("--help", "-h")):
        print(
            "Usage: colmena-graph-mcp [--full]\n\n"
            "Colmena MCP server (stdio). Clients launch this command; "
            "it waits for MCP messages on stdin.\n"
            "  --full       expose the full 19-tool profile (LadybugDB tools)\n"
            "  --version    print version and exit\n"
            "  --help       print this help and exit"
        )
        return
    if "--full" in sys.argv:
        sys.argv = [arg for arg in sys.argv if arg != "--full"]
    log.info("colmena-graph-mcp.starting", profile="full" if _FULL_MODE else "curated")
    mcp.run()


if __name__ == "__main__":
    main()
