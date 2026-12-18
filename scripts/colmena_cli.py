"""Colmena CLI — deterministic local code intelligence.

Usage:
    colmena init [--path P]
    colmena index [--path P]
    colmena build-ontology [--path P]
    colmena search <query> [--path P]
    colmena impact <symbol> [--path P]
    colmena stats [--path P]
    colmena doctor [--path P]
    colmena health
    colmena run-tests [path] [--path P]
    colmena coverage [--threshold N] [--path P]
    colmena coverage-contexts [--path P] [--source DIR] [--out FILE] [--strict-pytest] [--mode fast|safe]
    colmena coverage-drift [--path P] [--json]
    colmena coverage-refresh [--path P] [--mode fast|safe] [--background] [--force]
    colmena profile [--path P] [--profile fastapi|openapi|event-bus] [--persist] [--json]
    colmena memory ingest|lookup|apply|prune|list [--path P] ...
    colmena audit [--path P] [--format md|json]
    colmena serve [--full] [--path P]
    colmena mcp install [--path P] [--full] [--client opencode|claude] [--write]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import structlog

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
class _DynamicStderrLogger:
    def msg(self, message: str) -> None:
        print(message, file=sys.stderr, flush=True)

    log = debug = info = warn = warning = error = exception = critical = fatal = msg


class _DynamicStderrLoggerFactory:
    def __call__(self, *args: object, **kwargs: object) -> _DynamicStderrLogger:
        return _DynamicStderrLogger()


structlog.configure(logger_factory=_DynamicStderrLoggerFactory())

INDEX_META_FILE = "index_meta.json"
INDEX_SCHEMA_VERSION = 2
_WALK_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "build",
    "dist",
    ".colmena",
    "data",
}


def _target_root(path: str | None) -> Path:
    return Path(path or ".").resolve()


def _data_dir(root: Path) -> Path:
    colmena_dir = root / ".colmena"
    return colmena_dir if colmena_dir.is_dir() else root / "data"


def _git_head(root: Path) -> str | None:
    """Return the current git HEAD for ``root`` or None if not a git checkout."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "-c", "core.fsmonitor=false", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:
        return None
    if result.returncode != 0:
        return None
    head = result.stdout.strip()
    return head or None


def _python_source_snapshot(root: Path) -> tuple[float | None, str]:
    """Return (newest mtime, deterministic signature) for indexed source files."""
    latest: float | None = None
    entries: list[str] = []
    try:
        from infra.code_intel.ast_parser import _is_link_or_junction, is_skipped_dir, is_source_file
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                d for d in dirnames
                if not is_skipped_dir(d, _WALK_SKIP_DIRS)
                and not _is_link_or_junction(os.path.join(dirpath, d))
            ]
            for filename in filenames:
                if not is_source_file(filename):
                    continue
                path = os.path.join(dirpath, filename)
                if _is_link_or_junction(path):
                    continue
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                rel = os.path.relpath(path, root).replace("\\", "/")
                entries.append(f"{rel}:{st.st_size}:{st.st_mtime_ns}")
                if latest is None or st.st_mtime > latest:
                    latest = st.st_mtime
    except OSError:
        pass
    signature = hashlib.sha256("\n".join(sorted(entries)).encode("utf-8")).hexdigest()
    return latest, signature


def _latest_python_mtime(root: Path) -> float | None:
    """Return the newest mtime among indexed source files in the target repo."""
    return _python_source_snapshot(root)[0]


def _index_meta_path(root: Path) -> Path:
    return _data_dir(root) / INDEX_META_FILE


def _write_index_meta(root: Path) -> dict:
    """Persist index provenance used by ``colmena doctor`` staleness checks."""
    data_dir = _data_dir(root)
    data_dir.mkdir(parents=True, exist_ok=True)
    latest_mtime, source_signature = _python_source_snapshot(root)
    meta = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "target_repo": str(root),
        "indexed_at": datetime.now(timezone.utc).isoformat(),
        "git_head": _git_head(root),
        "latest_source_mtime": latest_mtime,
        "source_signature": source_signature,
    }
    _index_meta_path(root).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def _read_index_meta(root: Path) -> dict | None:
    path = _index_meta_path(root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def index_status(root: Path) -> dict:
    """Classify the persisted index as fresh, stale, or not_indexed."""
    meta = _read_index_meta(root)
    if meta is None:
        return {"state": "not_indexed", "reasons": ["index metadata not found"], "meta": None}
    reasons: list[str] = []
    if meta.get("schema_version") != INDEX_SCHEMA_VERSION:
        reasons.append("index metadata schema version changed")
    stored_head = meta.get("git_head")
    current_head = _git_head(root)
    if stored_head and current_head and stored_head != current_head:
        reasons.append(f"git HEAD changed ({str(stored_head)[:8]} -> {current_head[:8]})")
    stored_mtime = meta.get("latest_source_mtime")
    current_mtime, current_signature = _python_source_snapshot(root)
    mtime_changed = False
    if (
        stored_mtime is not None
        and current_mtime is not None
        and current_mtime > float(stored_mtime) + 0.001
    ):
        reasons.append("source files modified after indexing")
        mtime_changed = True
    stored_signature = meta.get("source_signature")
    if (
        stored_signature
        and stored_signature != current_signature
        and not mtime_changed
    ):
        reasons.append("source file set/content changed after indexing")
    return {"state": "stale" if reasons else "fresh", "reasons": reasons, "meta": meta}


def _load_graph(root: Path):
    from infra.code_intel import build_ontology
    print(f"Building ontology from {root}...", file=sys.stderr)
    graph = build_ontology(str(root))
    print(
        f"  {graph.node_count} nodes, {graph.edge_count} edges, {len(graph.modules)} modules",
        file=sys.stderr,
    )
    return graph


def cmd_init(args) -> int:
    root = _target_root(args.path)
    colmena_dir = root / ".colmena"
    colmena_dir.mkdir(parents=True, exist_ok=True)
    config_path = colmena_dir / "config.json"
    config = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "target_repo": str(root),
    }
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(f"Initialized Colmena workspace at {config_path}")
    return 0


def cmd_index(args) -> int:
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    try:
        from scripts.initialize_and_index import main as initialize_and_index
        db_path = str(_data_dir(root) / "core.lbug")
        initialize_and_index(db_path=db_path, root_dir=str(root))
        meta = _write_index_meta(root)
        print(f"Index metadata saved at {_index_meta_path(root)} (git_head={meta['git_head']})")
        return 0
    except ModuleNotFoundError as exc:
        if exc.name not in {"real_ladybug", "ladybug"}:
            raise
        # Lightweight install: build the in-memory graph and persist a portable
        # graph snapshot so MCP servers can load it without rebuilding.
        graph = _load_graph(root)
        snapshot_note = ""
        try:
            from infra.code_intel.snapshot import export_snapshot, source_fingerprint, write_snapshot

            snapshot_path = _data_dir(root) / "graph.snapshot.json.gz"
            write_snapshot(
                export_snapshot(
                    graph,
                    repo_dir=root,
                    git_head=_git_head(root),
                    source_signature=source_fingerprint(root),
                ),
                snapshot_path,
            )
            snapshot_note = f" + snapshot {snapshot_path.name}"
        except Exception as exc:
            print(f"Warning: could not write graph snapshot: {exc}", file=sys.stderr)
        meta = _write_index_meta(root)
        print(
            "Storage extra not installed; built in-memory graph only "
            f"({graph.node_count} nodes){snapshot_note}; metadata saved at {_index_meta_path(root)} "
            f"(git_head={meta['git_head']}). Install with: pip install -e \".[storage]\""
        )
        return 0


def cmd_build_ontology(args) -> int:
    graph = _load_graph(_target_root(args.path))
    print(f"Ontology built: {graph.node_count} nodes, {graph.edge_count} edges.")
    return 0


def cmd_search(args) -> int:
    from infra.code_intel import search_symbols
    root = _target_root(args.path)
    graph = _load_graph(root)
    mode = getattr(args, "mode", "lexical")
    if mode == "lexical":
        results = search_symbols(graph, args.query, limit=args.limit)
    else:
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
                "cache_dir": _data_dir(root) / "semantic",
                "model_cache_dir": default_model_cache_dir(),
            }
            if mode == "semantic":
                results = semantic_search_symbols(graph, args.query, limit=args.limit, **kwargs)
            else:
                results = hybrid_search_symbols(graph, args.query, limit=args.limit, **kwargs)
        except SemanticSearchUnavailable as exc:
            print(f"{exc}\nInstall the extra: {INSTALL_HINT}", file=sys.stderr)
            return 1
    print(json.dumps(results, indent=2, default=str))
    return 0


def cmd_impact(args) -> int:
    from infra.code_intel import analyze_impact
    graph = _load_graph(_target_root(args.path))
    impact = analyze_impact(graph, args.symbol)
    print(json.dumps(impact.to_dict(), indent=2, default=str))
    return 0


def cmd_stats(args) -> int:
    graph = _load_graph(_target_root(args.path))
    modules = sorted(graph.modules, key=lambda x: x.file_count, reverse=True)
    print(f"Total nodes: {graph.node_count}")
    print(f"Total edges: {graph.edge_count}")
    print(f"Modules: {len(graph.modules)}")
    for m in modules:
        print(f"  {m.name}: {m.file_count} files, {m.function_count} fn, {m.class_count} cls")
    return 0


def cmd_doctor(args) -> int:
    root = _target_root(args.path)
    print("Colmena Doctor")
    print("=" * 40)
    ok = True
    py = sys.version_info
    py_ok = (py.major, py.minor) >= (3, 12)
    ok = ok and py_ok
    print(f"  [{'OK' if py_ok else 'FAIL'}] Python {py.major}.{py.minor}.{py.micro} (>=3.12)")
    root_ok = root.is_dir()
    ok = ok and root_ok
    print(f"  [{'OK' if root_ok else 'FAIL'}] Target repo: {root}")
    data_dir = _data_dir(root)
    print(f"  [OK] Data dir: {data_dir} ({'exists' if data_dir.exists() else 'will be created on index'})")
    try:
        import app.mcp_runtime  # noqa: F401
        print("  [OK] MCP stdio runtime importable")
    except Exception as exc:
        ok = False
        print(f"  [FAIL] MCP runtime import failed: {exc}")
    try:
        import infra.code_intel  # noqa: F401
        print("  [OK] core code intelligence importable")
    except Exception as exc:
        ok = False
        print(f"  [FAIL] infra.code_intel import failed: {exc}")
    for module, label in (("real_ladybug", "storage (LadybugDB)"),):
        try:
            __import__(module)
            print(f"  [OK] {label} optional dep installed")
        except Exception:
            print(f"  [WARN] {label} not installed (optional)")
    status = index_status(root)
    if status["state"] == "fresh":
        print("  [OK] Index: FRESH")
    elif status["state"] == "stale":
        print(f"  [WARN] Index: STALE - {'; '.join(status['reasons'])}")
        print("         Run 'colmena index --path <repo>' to refresh")
    else:
        print("  [WARN] Index: NOT INDEXED - run 'colmena index --path <repo>'")
    if root_ok:
        try:
            from infra.code_intel.ast_parser import find_all_source_files
            source_files = len(find_all_source_files(str(root)))
            print(f"  [OK] {source_files} source files discovered (Python, TS/JS, Go, Rust, C/C++, Java, Kotlin, C#)")
        except Exception as exc:
            ok = False
            print(f"  [FAIL] file scan failed: {exc}")
    return 0 if ok else 1


def cmd_health(args) -> int:
    print("Colmena Health Check")
    print("=" * 40)
    ok = True
    checks = (
        ("app.mcp_runtime", "MCP stdio runtime importable"),
        ("infra.code_intel", "code intelligence importable"),
        ("core.cypher_guard", "Cypher guard importable"),
        ("infra.memory.verifiable_store", "verifiable memory store importable"),
    )
    for module, label in checks:
        try:
            __import__(module)
            print(f"  [OK] {label}")
        except Exception as exc:
            ok = False
            print(f"  [FAIL] {label}: {exc}")
    target = _target_root(getattr(args, "path", "."))
    if target.is_dir():
        print(f"  [OK] Target repo: {target}")
    else:
        ok = False
        print(f"  [FAIL] Target repo missing: {target}")
    print("  System: in-memory core requires no external services")
    return 0 if ok else 1


def cmd_run_tests(args) -> int:
    from infra.engineering.test_runner import TestRunner
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    result = asyncio.run(
        TestRunner(str(root)).run_and_report([args.test_path] if args.test_path else None)
    )
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("status") == "passed" else 1


def cmd_coverage(args) -> int:
    from infra.engineering.coverage_analyzer import CoverageAnalyzer
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    report = asyncio.run(
        CoverageAnalyzer(root_dir=str(root), threshold=args.threshold).analyze()
    )
    print(f"Total coverage: {report.total_coverage:.1f}%")
    print(f"Files analyzed: {len(report.files)}")
    if report.low_coverage_files:
        print(f"Low coverage files (<{args.threshold}%):")
        for f in sorted(report.low_coverage_files, key=lambda x: x.coverage_pct):
            print(f"  {f.file_path}: {f.coverage_pct}% ({f.missed}/{f.statements} missed)")
    return 0 if report.files and report.total_coverage >= args.threshold else 1


def cmd_coverage_contexts(args) -> int:
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    from scripts.generate_coverage_contexts import generate_coverage_contexts

    out = args.out or str(_data_dir(root) / "coverage_contexts.json")
    try:
        manifest = generate_coverage_contexts(
            repo_dir=str(root),
            out_path=out,
            initialize=not args.no_initialize,
            extra_pytest_args=args.pytest_arg,
            source_dirs=args.source,
            strict_pytest=args.strict_pytest,
            mode=args.mode,
        )
    except Exception as exc:
        print(f"Coverage-contexts generation failed: {exc}", file=sys.stderr)
        return 1
    coverage_path = manifest["coverage_json"]["path"]
    print(f"Coverage contexts written: {coverage_path}")
    print(f"Source roots: {', '.join(manifest['generation']['source_dirs']) or '(none)'}")
    return 0


def _format_audit_markdown(report: dict) -> str:
    summary = report.get("summary", {})
    lines = [
        "# Colmena Architecture Audit",
        f"Repo: {report.get('repo_root', '')}",
        f"Coverage file: {report.get('coverage_file', '')} "
        f"({report.get('coverage_file_state', 'unknown')})",
        "",
        "## Summary",
        f"- Source files: {summary.get('total_source_files', 0)}",
        f"- Blindspots: {summary.get('blindspot_count', 0)}",
        f"- Hidden temporal coupling: {summary.get('hidden_coupling_count', 0)}",
        f"- Dead files: {summary.get('dead_file_count', 0)}",
        f"- Dead symbols: {summary.get('dead_symbol_count', 0)}",
        f"- Coverage known: {summary.get('coverage_known')}",
        f"- Churn known: {summary.get('churn_known')}",
        "",
        f"## Blindspots ({summary.get('blindspot_count', 0)})",
    ]
    blindspots = report.get("blindspots", [])
    if blindspots:
        lines.extend(["| File | Importers | Churn | Risk |", "|---|---:|---:|---:|"])
        for item in blindspots:
            lines.append(
                f"| {item['file']} | {item['importers']} | {item['churn']} | {item['risk_score']} |"
            )
    else:
        lines.append("(none)")

    lines.extend(["", f"## Hidden coupling ({summary.get('hidden_coupling_count', 0)})"])
    hidden = report.get("hidden_couplings", [])
    if hidden:
        lines.extend(["| File A | File B | Co-change | Weight |", "|---|---|---:|---:|"])
        for item in hidden:
            lines.append(
                f"| {item['file_a']} | {item['file_b']} | "
                f"{item['cochange_count']} | {item['max_weight']} |"
            )
    else:
        lines.append("(none)")

    lines.extend(["", f"## Dead code symbols ({summary.get('dead_symbol_count', 0)})"])
    dead = report.get("dead_code_symbols", [])
    if dead:
        lines.extend(["| Symbol | File | Line | Confidence |", "|---|---|---:|---|"])
        for item in dead:
            lines.append(
                f"| {item['qualname']} | {item['file']} | {item['line']} | {item['confidence']} |"
            )
        if report.get("dead_symbols_truncated"):
            lines.append("")
            lines.append("_Truncated by --max-symbols._")
    else:
        lines.append("(none)")
    return "\n".join(lines)


def _memory_store_path(root: Path) -> Path:
    return _data_dir(root) / "memory" / "rules.json"


def cmd_memory(args) -> int:
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    command = getattr(args, "memory_command", None)
    if not command:
        print("usage: colmena memory {ingest,lookup,apply,prune,list} ...", file=sys.stderr)
        return 1
    try:
        from infra.memory.verifiable_store import VerifiableRuleStore

        store = VerifiableRuleStore(_memory_store_path(root))
        if command == "ingest":
            payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("input JSON must be an object")
            rule = store.ingest_signal(
                payload.get("rule_text", ""),
                payload.get("failure", {}),
                scope=payload.get("scope", "") or "",
                rule_id=payload.get("rule_id"),
            )
            print(json.dumps(rule.model_dump(mode="json"), indent=2, default=str))
            return 0
        if command == "lookup":
            rules = store.lookup(
                scope=args.scope,
                files=args.file or None,
                signatures=args.signature or None,
                limit=args.limit,
                token_budget=args.token_budget,
                record_injection=not args.no_inject,
            )
            print(json.dumps(
                {"rules": [rule.model_dump(mode="json") for rule in rules]},
                indent=2, default=str,
            ))
            return 0
        if command == "apply":
            rules = store.record_application(args.rule_id)
            print(json.dumps(
                {"applied": [rule.model_dump(mode="json") for rule in rules]},
                indent=2, default=str,
            ))
            return 0
        if command == "prune":
            result = store.prune(
                min_injections_unapplied=args.min_injections,
                max_rules=args.max_rules,
            )
            print(json.dumps(result, indent=2, default=str))
            return 0
        if command == "list":
            print(json.dumps(
                {
                    "stats": store.stats(),
                    "rules": [rule.model_dump(mode="json") for rule in store.list_rules()],
                },
                indent=2, default=str,
            ))
            return 0
    except Exception as exc:
        print(f"memory {command} failed: {exc}", file=sys.stderr)
        return 1
    return 1


def cmd_snapshot_create(args) -> int:
    from infra.code_intel.snapshot import export_snapshot, source_fingerprint, write_snapshot

    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    graph = _load_graph(root)
    out = Path(args.out).expanduser() if args.out else _data_dir(root) / "graph.snapshot.json.gz"
    if not out.is_absolute():
        out = (Path.cwd() / out).resolve()
    snapshot = export_snapshot(
        graph,
        repo_dir=root,
        git_head=_git_head(root),
        source_signature=source_fingerprint(root),
    )
    written = write_snapshot(snapshot, out)
    payload = {
        "created": True,
        "path": str(written),
        "stats": snapshot["stats"],
        "source": snapshot["source"],
    }
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        stats = snapshot["stats"]
        print(
            f"Snapshot written: {written} "
            f"({stats['nodes']} nodes, {stats['edges']} edges, {stats['files']} files)"
        )
    return 0


def cmd_snapshot_inspect(args) -> int:
    from infra.code_intel.snapshot import read_snapshot, snapshot_metadata

    try:
        meta = snapshot_metadata(read_snapshot(args.file))
    except ValueError as exc:
        print(f"snapshot inspect failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(meta, indent=2, default=str))
    return 0


def cmd_profile(args) -> int:
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    from infra.code_intel.boundary_profiles import (
        PROFILE_NAMES,
        extract_profile_data,
        persist_profile_data,
        write_profile_artifact,
    )

    graph = _load_graph(root)
    profiles = args.profile or list(PROFILE_NAMES)
    data = extract_profile_data(graph, root, profiles)
    artifact_path = _data_dir(root) / "profiles.json"
    write_profile_artifact(artifact_path, data)
    data["artifact_path"] = str(artifact_path)
    if args.persist:
        from infra.ladybug.blue_green import resolve_active_db

        db_path = Path(resolve_active_db(str(_data_dir(root))))
        if not db_path.is_file():
            print(
                f"Profile artifact written to {artifact_path}, but no LadybugDB found at "
                f"{db_path}; run 'colmena index --path {root}' first.",
                file=sys.stderr,
            )
            return 1
        try:
            data["persisted"] = persist_profile_data(db_path, data)
        except Exception as exc:
            print(f"Profile persistence failed: {exc}", file=sys.stderr)
            return 1
    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        stats = data["stats"]
        print(f"Profiles: {', '.join(data['profiles'])}")
        print(f"Boundaries: {stats['boundary_count']}")
        print(f"Links: {stats['link_count']}")
        print(f"Artifact: {artifact_path}")
        if "persisted" in data:
            print(
                f"Persisted: {data['persisted']['boundaries']} boundaries, "
                f"{data['persisted']['links']} links"
            )
        for boundary in data["boundaries"][:15]:
            print(
                f"  [{boundary['profile']}] {boundary['kind']} {boundary['boundary_key']} "
                f"({boundary.get('file', '')})"
            )
    return 0


def cmd_coverage_drift(args) -> int:
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    from infra.code_intel.coverage_drift import compute_coverage_drift

    drift = compute_coverage_drift(
        root,
        cov_path=_data_dir(root) / "coverage_contexts.json",
        min_commits=args.min_commits,
        min_changed_files=args.min_changed_files,
        min_changed_hunks=args.min_changed_hunks,
    )
    if args.json:
        print(json.dumps(drift, indent=2, default=str))
    else:
        print(f"Coverage status: {drift['status']}")
        print(f"Exceeded: {drift['exceeded']}")
        print(
            "Drift: commits_since={commits_since} changed_files={changed_files} "
            "changed_hunks={changed_hunks} source_tree_changed={source_tree_changed}".format(
                **drift
            )
        )
        for reason in drift["reasons"]:
            print(f"  - {reason}")
    return 0


def cmd_coverage_refresh(args) -> int:
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    cov_path = _data_dir(root) / "coverage_contexts.json"
    from infra.code_intel.coverage_drift import (
        compute_coverage_drift,
        maybe_schedule_coverage_refresh,
    )

    if args.background:
        result = maybe_schedule_coverage_refresh(
            root,
            cov_path=cov_path,
            mode=args.mode,
            background=True,
            force=args.force,
            min_commits=args.min_commits,
            min_changed_files=args.min_changed_files,
            min_changed_hunks=args.min_changed_hunks,
        )
        print(json.dumps(result, indent=2, default=str))
        return 0 if result.get("triggered") or result.get("reason") in {
            "drift_below_threshold", "refresh_already_running",
        } else 1

    drift = compute_coverage_drift(
        root,
        cov_path=cov_path,
        min_commits=args.min_commits,
        min_changed_files=args.min_changed_files,
        min_changed_hunks=args.min_changed_hunks,
    )
    if not args.force and not drift["needs_refresh"]:
        print(json.dumps(
            {"refreshed": False, "reason": "drift_below_threshold", "drift": drift},
            indent=2, default=str,
        ))
        return 0
    from scripts.generate_coverage_contexts import generate_coverage_contexts

    try:
        manifest = generate_coverage_contexts(
            repo_dir=str(root),
            out_path=str(cov_path),
            initialize=not args.no_initialize,
            mode=args.mode,
        )
    except Exception as exc:
        print(f"Coverage refresh failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(
        {
            "refreshed": True,
            "mode": args.mode,
            "coverage_json": manifest.get("coverage_json"),
            "generation": {
                key: manifest.get("generation", {}).get(key)
                for key in ("mode", "partial", "pytest_exit_code", "strict_pytest", "selected_tests")
            },
        },
        indent=2, default=str,
    ))
    return 0


def cmd_audit(args) -> int:
    root = _target_root(args.path)
    if not root.is_dir():
        print(f"Target path does not exist: {root}", file=sys.stderr)
        return 1
    from infra.code_intel.cochange import mine_git_churn, mine_git_cochanges
    from infra.code_intel.graph_diagnostics import run_architecture_audit

    graph = _load_graph(root)
    cochange = mine_git_cochanges(
        max_commits=args.max_commits,
        min_count=args.min_cochange_count,
        repo_dir=str(root),
    )
    churn = mine_git_churn(max_commits=args.max_commits, repo_dir=str(root))
    cov_path = _data_dir(root) / "coverage_contexts.json"
    line_cov = None
    obs_cov = None
    coverage_state = "missing"
    if cov_path.is_file():
        from infra.code_intel.test_selector import (
            load_line_coverage_from_json,
            observed_coverage_from_line_coverage,
        )
        line_cov = load_line_coverage_from_json(str(cov_path))
        obs_cov = observed_coverage_from_line_coverage(line_cov)
        coverage_state = "loaded" if line_cov or obs_cov else "empty"
    report = {
        "repo_root": str(root),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "coverage_file": str(cov_path),
        "coverage_file_state": coverage_state,
        **run_architecture_audit(
            graph,
            cochange_matrix=cochange,
            observed_coverage=obs_cov,
            line_coverage=line_cov,
            file_churn=churn,
            min_importers=args.min_importers,
            min_churn=args.min_churn,
            min_cochange_count=args.min_cochange_count,
            min_cochange_weight=args.min_cochange_weight,
            max_symbols=args.max_symbols,
        ),
    }
    if args.format == "json":
        print(json.dumps(report, indent=2, default=str))
    else:
        print(_format_audit_markdown(report))
    return 0


def _mcp_launch() -> tuple[str, list[str]]:
    """Return a stable (command, args) pair for launching the MCP server.

    Under ``uvx`` the interpreter lives in an ephemeral cache archive that
    can be deleted at any time, so emitting ``sys.executable`` there
    produces a config that dies with the cache. Emit ``uvx`` instead.
    In a pip/pipx/``uv tool`` install the ``colmena-graph-mcp`` console entry
    point next to the interpreter is stable. Only a bare source checkout
    falls back to ``python -m app.mcp_server_full`` (``-P`` prevents the
    target repo from shadowing the installed packages via sys.path[0]).
    """
    exe = Path(sys.executable)
    normalized = str(exe).replace("\\", "/").lower()
    # uv cache layouts: Windows %LOCALAPPDATA%/uv/cache/archive-v0/...,
    # Linux ~/.cache/uv/archive-v0/..., custom UV_CACHE_DIR, or the
    # __uv_cache__ placeholder used in tests. The archive-v0 segment is
    # present even when UV_CACHE_DIR points elsewhere.
    parts = [p for p in normalized.split("/") if p]
    is_uv_cache = (
        "__uv_cache__" in normalized
        or "archive-v0" in parts
        or any(
            {a, b} in ({"uv", "cache"}, {"uv", "caches"}, {"uv", ".cache"})
            for a, b in zip(parts, parts[1:])
        )
    )
    if not is_uv_cache and os.environ.get("UV_CACHE_DIR"):
        env_cache = (
            os.path.normcase(os.path.abspath(os.environ["UV_CACHE_DIR"]))
            .replace("\\", "/").lower().rstrip("/")
        )
        if env_cache and normalized.startswith(env_cache + "/"):
            is_uv_cache = True
    if is_uv_cache:
        return "uvx", ["--from", "colmena-graph-mcp", "colmena-graph-mcp"]
    entry = exe.with_name("colmena-graph-mcp.exe" if os.name == "nt" else "colmena-graph-mcp")
    if entry.is_file():
        return str(entry), []
    return str(exe), ["-P", "-m", "app.mcp_server_full"]


def _mcp_config(root: Path, full: bool, client: str = "opencode") -> dict:
    env = {"COLMENA_TARGET_REPO": str(root)}
    if full:
        env["COLMENA_MCP_FULL"] = "1"
    command, args = _mcp_launch()
    if client == "claude":
        return {
            "mcpServers": {
                "colmena": {
                    "command": command,
                    "args": args,
                    "env": env,
                }
            }
        }
    # OpenCode (current schema) reads ``mcp.servers.*`` from
    # ``opencode.json``/``opencode.jsonc`` in the project root. The legacy
    # flat ``mcp.colmena`` shape and ``.colmena/mcp.opencode.json`` were
    # never loaded by OpenCode.
    return {
        "mcp": {
            "servers": {
                "colmena": {
                    "type": "local",
                    "command": [command, *args],
                    "cwd": str(root),
                    "environment": env,
                }
            }
        }
    }


def _strip_jsonc(text: str) -> str:
    """Strip // and /* */ comments from JSONC while respecting strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {'"', "'"}:
            quote = ch
            out.append(ch)
            i += 1
            continue
        if text.startswith("//", i):
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if text.startswith("/*", i):
            i += 2
            while i < n and not text.startswith("*/", i):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _read_json_mapping(path: Path) -> dict:
    if not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8-sig")
    data = json.loads(_strip_jsonc(raw))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def _safe_write_text(path: Path, root: Path, text: str) -> None:
    """Write atomically and refuse symlink/hardlink escapes outside root."""
    root_real = Path(os.path.realpath(str(root)))
    target_real = Path(os.path.realpath(str(path)))
    if not (target_real == root_real or root_real in target_real.parents):
        raise ValueError(f"refusing to write outside project root: {path}")
    parent_real = Path(os.path.realpath(str(path.parent)))
    if not (parent_real == root_real or root_real in parent_real.parents):
        raise ValueError(f"refusing to write outside project root: {path}")
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def cmd_mcp_install(args) -> int:
    root = _target_root(args.path)
    client = getattr(args, "client", "opencode") or "opencode"
    config = _mcp_config(root, args.full, client=client)
    text = json.dumps(config, indent=2)
    print(text)
    if args.write:
        if client == "claude":
            out = root / ".mcp.json"
            try:
                existing = _read_json_mapping(out)
            except (OSError, ValueError) as exc:
                print(f"Cannot update {out}: {exc}", file=sys.stderr)
                return 1
            servers = existing.setdefault("mcpServers", {})
            if not isinstance(servers, dict):
                print(f"Cannot update {out}: mcpServers is not an object", file=sys.stderr)
                return 1
            servers.update(config["mcpServers"])
            try:
                _safe_write_text(out, root, json.dumps(existing, indent=2) + "\n")
            except (OSError, ValueError) as exc:
                print(f"Cannot write {out}: {exc}", file=sys.stderr)
                return 1
        else:
            json_path = root / "opencode.json"
            jsonc_path = root / "opencode.jsonc"
            out = json_path if json_path.exists() or not jsonc_path.exists() else jsonc_path
            try:
                existing = _read_json_mapping(out)
            except (OSError, ValueError) as exc:
                print(f"Cannot update {out}: {exc}", file=sys.stderr)
                return 1
            mcp_cfg = existing.setdefault("mcp", {})
            if not isinstance(mcp_cfg, dict):
                print(f"Cannot update {out}: 'mcp' is not an object", file=sys.stderr)
                return 1
            # Drop the legacy flat V1 entry this tool used to emit; it is
            # superseded by mcp.servers.colmena below.
            mcp_cfg.pop("colmena", None)
            servers = mcp_cfg.setdefault("servers", {})
            if not isinstance(servers, dict):
                print(f"Cannot update {out}: 'mcp.servers' is not an object", file=sys.stderr)
                return 1
            servers.update(config["mcp"]["servers"])
            try:
                _safe_write_text(out, root, json.dumps(existing, indent=2) + "\n")
            except (OSError, ValueError) as exc:
                print(f"Cannot write {out}: {exc}", file=sys.stderr)
                return 1
        print(f"Wrote {out}", file=sys.stderr)
    return 0


def cmd_serve(args) -> int:
    import importlib

    root = _target_root(args.path)
    os.environ["COLMENA_TARGET_REPO"] = str(root)
    if args.full:
        os.environ["COLMENA_MCP_FULL"] = "1"
    else:
        os.environ.pop("COLMENA_MCP_FULL", None)
    if "app.mcp_server_full" in sys.modules:
        mcp_module = importlib.reload(sys.modules["app.mcp_server_full"])
    else:
        import app.mcp_server_full as mcp_module
    mcp_module.main()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Colmena MCP CLI")
    try:
        from importlib.metadata import version as _dist_version

        _cli_version = _dist_version("colmena-graph-mcp")
    except Exception:  # source checkout without installed metadata
        _cli_version = "0.4.0"
    parser.add_argument(
        "--version", action="version", version=f"colmena-graph-mcp {_cli_version}"
    )
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("init", help="Initialize a .colmena workspace")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("index", help="Build and persist the code graph")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("build-ontology", help="Build code ontology in memory")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_build_ontology)

    p = sub.add_parser("search", help="Search symbols")
    p.add_argument("query", help="Search query")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--path", default=".")
    p.add_argument(
        "--mode",
        choices=("lexical", "semantic", "hybrid"),
        default="lexical",
        help="Search mode (semantic/hybrid require the [semantic] extra)",
    )
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("impact", help="Blast radius analysis")
    p.add_argument("symbol", help="Symbol name")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_impact)

    p = sub.add_parser("stats", help="Codebase statistics")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("doctor", help="Check installation and workspace health")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("health", help="Core import and target health check")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_health)

    p = sub.add_parser("run-tests", help="Run test suite")
    p.add_argument("test_path", nargs="?", default="")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_run_tests)

    p = sub.add_parser("coverage", help="Run coverage analysis")
    p.add_argument("--threshold", type=float, default=80.0, help="Coverage threshold %%")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_coverage)

    p = sub.add_parser(
        "coverage-contexts",
        help="Generate per-test line coverage contexts for select_tests",
    )
    p.add_argument("--path", default=".")
    p.add_argument("--out", default=None, help="Output JSON (defaults to <data-dir>/coverage_contexts.json)")
    p.add_argument("--source", action="append", default=None, help="Source root for --cov; repeatable")
    p.add_argument("--no-initialize", action="store_true")
    p.add_argument("--pytest-arg", action="append", default=[], help="Extra pytest argument")
    p.add_argument("--strict-pytest", action="store_true", help="Abort if target pytest exits nonzero")
    p.add_argument(
        "--mode", choices=["fast", "safe"], default="safe",
        help="safe = full suite + strict + atomic; fast = targeted subset, partial allowed",
    )
    p.set_defaults(func=cmd_coverage_contexts)

    p = sub.add_parser("coverage-drift", help="Inspect coverage drift vs manifest")
    p.add_argument("--path", default=".")
    p.add_argument("--json", action="store_true")
    p.add_argument("--min-commits", type=int, default=15)
    p.add_argument("--min-changed-files", type=int, default=20)
    p.add_argument("--min-changed-hunks", type=int, default=60)
    p.set_defaults(func=cmd_coverage_drift)

    p = sub.add_parser(
        "coverage-refresh",
        help="Refresh coverage contexts when drift exceeds thresholds",
    )
    p.add_argument("--path", default=".")
    p.add_argument("--mode", choices=["fast", "safe"], default="fast")
    p.add_argument("--background", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--no-initialize", action="store_true")
    p.add_argument("--min-commits", type=int, default=15)
    p.add_argument("--min-changed-files", type=int, default=20)
    p.add_argument("--min-changed-hunks", type=int, default=60)
    p.set_defaults(func=cmd_coverage_refresh)

    p = sub.add_parser("snapshot", help="Portable graph snapshots (create/inspect)")
    snap = p.add_subparsers(dest="snapshot_command")
    sc = snap.add_parser("create", help="Build and write a portable graph snapshot")
    sc.add_argument("--path", default=".")
    sc.add_argument("--out", default=None, help="Output path (default: <data-dir>/graph.snapshot.json.gz)")
    sc.add_argument("--json", action="store_true")
    sc.set_defaults(func=cmd_snapshot_create)
    si = snap.add_parser("inspect", help="Print snapshot metadata and stats as JSON")
    si.add_argument("file", help="Snapshot file (.json or .json.gz)")
    si.set_defaults(func=cmd_snapshot_inspect)

    p = sub.add_parser(
        "profile",
        help="Extract opt-in cross-language boundary profiles (fastapi/openapi/event-bus)",
    )
    p.add_argument("--path", default=".")
    p.add_argument(
        "--profile", action="append", choices=["fastapi", "openapi", "event-bus"],
        default=None, help="Profile to run; repeatable (default: all)",
    )
    p.add_argument("--persist", action="store_true", help="Also persist to additive LadybugDB tables")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("memory", help="Optional verifiable minimal memory store")
    mem = p.add_subparsers(dest="memory_command")

    p = mem.add_parser("ingest", help="Ingest a rule from a verified failure signal")
    p.add_argument("--path", default=".")
    p.add_argument("--input", required=True, help="JSON file with rule_text + failure")
    p.set_defaults(func=cmd_memory)

    p = mem.add_parser("lookup", help="Lookup rules by scope/file/signature and token budget")
    p.add_argument("--path", default=".")
    p.add_argument("--scope", default=None)
    p.add_argument("--file", action="append", default=None)
    p.add_argument("--signature", action="append", default=None)
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--token-budget", type=int, default=None)
    p.add_argument("--no-inject", action="store_true")
    p.set_defaults(func=cmd_memory)

    p = mem.add_parser("apply", help="Mark injected rule(s) as applied")
    p.add_argument("--path", default=".")
    p.add_argument("--rule-id", action="append", required=True)
    p.set_defaults(func=cmd_memory)

    p = mem.add_parser("prune", help="Prune cost-ineffective rules")
    p.add_argument("--path", default=".")
    p.add_argument("--min-injections", type=int, default=3)
    p.add_argument("--max-rules", type=int, default=None)
    p.set_defaults(func=cmd_memory)

    p = mem.add_parser("list", help="List stored rules and stats")
    p.add_argument("--path", default=".")
    p.set_defaults(func=cmd_memory)

    p = sub.add_parser("audit", help="Architecture audit: blindspots, hidden coupling, dead code")
    p.add_argument("--path", default=".")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--max-commits", type=int, default=120)
    p.add_argument("--min-importers", type=int, default=2)
    p.add_argument("--min-churn", type=int, default=2)
    p.add_argument("--min-cochange-count", type=int, default=2)
    p.add_argument("--min-cochange-weight", type=float, default=0.25)
    p.add_argument("--max-symbols", type=int, default=100)
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("serve", help="Start MCP server")
    p.add_argument("--path", default=".")
    p.add_argument("--full", action="store_true", help="Expose all MCP tools")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("mcp", help="MCP installation helpers")
    mcp_sub = p.add_subparsers(dest="mcp_command")
    pi = mcp_sub.add_parser("install", help="Print or write an MCP client config")
    pi.add_argument("--path", default=".")
    pi.add_argument("--full", action="store_true")
    pi.add_argument("--write", action="store_true")
    pi.add_argument(
        "--client",
        choices=("opencode", "claude"),
        default="opencode",
        help="Client config format (default: opencode)",
    )
    pi.set_defaults(func=cmd_mcp_install)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
