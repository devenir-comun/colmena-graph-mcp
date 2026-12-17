"""Minimum regression test selector backed by TEST_COVERS signals in the code graph.

Confidence tiers:
- changed_test (1.00): the changed file itself is a test file.
- observed_line (0.99): test was observed executing a changed line.
- observed_coverage (0.98): test was observed executing the changed file.
- direct_import (0.95): test file directly imports the changed file (1-hop IMPORTS_FILE).
- transitive_import (0.75): test file transitively imports the changed file (2-hop IMPORTS_FILE).
- call_graph (0.70): test function calls a symbol defined in the changed file (FUNCTION_CALLS).
- convention (0.40): test filename matches the changed file's stem.

When the observed-coverage map is stale (``observed_coverage_is_fresh``
is False), observed_* confidences are capped at 0.60 and static
analysis still runs for that file: a map generated before later commits
may point at the wrong tests after lines move.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path

from infra.code_intel.impact_analyzer import analyze_file_impact, analyze_impact
from infra.code_intel.ontology_builder import OntologyGraph

_CONFIDENCE_BY_REASON = {
    "changed_test": 1.0,
    "observed_line": 0.99,
    "observed_coverage": 0.98,
    "observed_symbol": 0.97,
    "direct_import": 0.95,
    "transitive_import": 0.75,
    "call_graph": 0.70,
    "convention": 0.40,
}

# Stale observed-coverage maps must not outrank static evidence.
_STALE_OBSERVED_CONFIDENCE_CAP = 0.60


def _quote_windows_arg(arg: str) -> str:
    quoted = subprocess.list2cmdline([arg])
    if any(ch in arg for ch in "&|<>^()") and not (
        len(quoted) >= 2 and quoted[0] == '"' and quoted[-1] == '"'
    ):
        quoted = '"' + quoted.replace('"', '\\"') + '"'
    return quoted


def _quote_argv(argv: list[str]) -> str:
    """Quote an argv list for the host shell (cmd.exe-safe on Windows)."""
    if os.name == "nt":
        return " ".join(_quote_windows_arg(arg) for arg in argv)
    return shlex.join(argv)


def format_pytest_command(test_files: list[str]) -> str:
    """Build a copy-pasteable pytest command for the host platform.

    POSIX uses ``shlex`` quoting; Windows uses ``list2cmdline`` rules plus
    conservative double-quoting for cmd.exe metacharacters (``& | < > ^ ( )``)
    since POSIX single quotes are literal in cmd.exe.
    """
    files = [str(f) for f in test_files]
    if not files:
        return "pytest tests/"
    return _quote_argv(["pytest", *files])


_RUST_EXTS = {".rs"}
_GO_EXTS = {".go"}
_TS_EXTS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}


def _dominant_ext(files: list[str]) -> str:
    counts: dict[str, int] = {}
    for f in files:
        ext = Path(f.replace("\\", "/")).suffix.lower()
        counts[ext] = counts.get(ext, 0) + 1
    if not counts:
        return ""
    return max(counts, key=lambda e: counts[e])


def build_test_command(
    test_files: list[str],
    file_modules: dict[str, str] | None = None,
    fallback_files: list[str] | None = None,
) -> str:
    """Build a runnable test command for the selected tests' ecosystem.

    The dominant test-file extension picks the runner: Rust via
    ``cargo test -p <crate> --test <stem>`` (crate from the graph module,
    populated manifest-aware), Go via ``go test ./<dir>/...``, TS/JS via
    vitest, everything else via pytest. Platform quoting is preserved.
    """
    files = [str(f).replace("\\", "/") for f in test_files]
    modules = file_modules or {}
    if not files:
        ext = _dominant_ext([str(f) for f in (fallback_files or [])])
        if ext in _RUST_EXTS:
            return "cargo test"
        if ext in _GO_EXTS:
            return "go test ./..."
        if ext in _TS_EXTS:
            return "npx vitest run"
        return "pytest tests/"

    ext = _dominant_ext(files)
    if ext in _RUST_EXTS:
        by_crate: dict[str | None, list[str]] = {}
        for f in files:
            by_crate.setdefault(modules.get(f) or None, []).append(f)
        parts: list[str] = []
        for crate in sorted(by_crate, key=lambda c: c or ""):
            argv = ["cargo", "test"]
            if crate:
                argv += ["-p", crate]
            for f in by_crate[crate]:
                argv += ["--test", Path(f).stem]
            parts.append(_quote_argv(argv))
        return " && ".join(parts)
    if ext in _GO_EXTS:
        dirs = sorted({str(Path(f).parent).replace("\\", "/") for f in files})
        parts = []
        for d in dirs:
            pkg = "./..." if d in ("", ".") else f"./{d}/..."
            parts.append(_quote_argv(["go", "test", pkg]))
        return " && ".join(parts)
    if ext in _TS_EXTS:
        return _quote_argv(["npx", "vitest", "run", *files])
    return format_pytest_command(files)
>>>>>>> 64392e3 (feat(tests): runner-aware test commands and graph-real recommended tests)

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def normalize_test_context_file(path: str) -> str | None:
    """Normalize a coverage context path to repo-relative ``tests/.../test_*.py``.

    Coverage versions differ on whether context paths are relative
    (``tests/test_x.py``), absolute, or relative to a drive/user root; keep the
    suffix starting at ``tests/`` when present.
    """
    norm = (path or "").strip().replace("\\", "/")
    if not norm:
        return None
    if not norm.startswith("tests/"):
        idx = norm.rfind("/tests/")
        if idx != -1:
            norm = norm[idx + 1:]
    return norm if _is_test_file(norm) else None


def load_line_coverage_from_json(cov_json_path: str) -> dict[str, dict[int, list[str]]]:
    """Parse coverage contexts into {source_file: {line_no: [test_files]}}.

    Supports both Colmena's compact interned format (v2) and raw legacy
    ``coverage json --show-contexts`` output.
    """
    p = Path(cov_json_path)
    if not p.is_file():
        return {}
    data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    mapping: dict[str, dict[int, set[str]]] = {}
    if (
        isinstance(data, dict)
        and data.get("kind") == "colmena.test_line_coverage"
    ):
        tests = data.get("tests", [])
        if not isinstance(tests, list):
            return {}
        for src_file, info in data.get("files", {}).items():
            if not isinstance(info, dict):
                continue
            norm_src = src_file.replace("\\", "/")
            for entry in info.get("lines", []):
                try:
                    line_no = int(entry[0])
                    ids = entry[1]
                except (TypeError, ValueError, IndexError):
                    continue
                line_tests = {
                    tests[idx] for idx in ids
                    if isinstance(idx, int) and 0 <= idx < len(tests)
                }
                if line_tests:
                    mapping.setdefault(norm_src, {})[line_no] = line_tests
        return {
            src: {ln: sorted(tfs) for ln, tfs in lines.items()}
            for src, lines in mapping.items()
        }

    for src_file, info in data.get("files", {}).items():
        norm_src = src_file.replace("\\", "/")
        contexts = info.get("contexts", {})
        for line_str, ctx_list in contexts.items():
            try:
                line_no = int(line_str)
            except ValueError:
                continue
            for ctx in ctx_list:
                if "::" in ctx:
                    tf = normalize_test_context_file(ctx.split("::", 1)[0])
                    if tf:
                        mapping.setdefault(norm_src, {}).setdefault(line_no, set()).add(tf)
    return {
        src: {ln: sorted(tfs) for ln, tfs in lines.items()}
        for src, lines in mapping.items()
    }


def observed_coverage_from_line_coverage(
    line_coverage: dict[str, dict[int, list[str]]],
) -> dict[str, list[str]]:
    """Flatten line-level contexts without re-reading the coverage artifact."""
    return {
        src: sorted({tf for tfs in lines.values() for tf in tfs})
        for src, lines in line_coverage.items()
        if lines
    }


def load_observed_coverage_from_json(cov_json_path: str) -> dict[str, list[str]]:
    """Parse coverage.py JSON (with --cov-context=test) into {source_file: [test_files]}."""
    return observed_coverage_from_line_coverage(load_line_coverage_from_json(cov_json_path))


def parse_git_diff_changed_lines(diff_text: str) -> dict[str, set[int]]:
    """Parse `git diff -U0` output into {norm_file_path: {changed_line_numbers}}."""
    changed: dict[str, set[int]] = {}
    current_file: str | None = None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target == "/dev/null":
                current_file = None
                continue
            if target.startswith("b/"):
                target = target[2:]
            current_file = target.replace("\\", "/")
        elif current_file and line.startswith("@@ "):
            m = _HUNK_RE.match(line)
            if not m:
                continue
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) is not None else 1
            if count == 0:
                if start > 0:
                    changed.setdefault(current_file, set()).add(start)
            else:
                changed.setdefault(current_file, set()).update(range(start, start + count))
    return changed


def _is_test_file(path: str) -> bool:
    """Recognize test files across Python, TypeScript/JavaScript, Go and Rust."""
    norm = path.replace("\\", "/")
    parts = norm.split("/")
    name = parts[-1].lower()
    if not name or name.startswith("."):
        return False
    if name.endswith(("_test.py", "_test.go", "_test.rs", "_test.ts", "_test.tsx", "_test.js", "_test.jsx")):
        return True
    if name.startswith("test_") and name.endswith(".py"):
        return True
    if name.endswith((
        ".test.ts", ".test.tsx", ".test.js", ".test.jsx",
        ".test.mjs", ".test.cjs", ".spec.ts", ".spec.tsx",
        ".spec.js", ".spec.jsx", ".spec.mjs", ".spec.cjs",
    )):
        return True
    if any(part.lower() in {"tests", "__tests__", "test", "spec", "specs"} for part in parts[:-1]):
        return True
    return False


def _enclosing_function_ranges(
    graph: OntologyGraph,
    norm_file: str,
    changed_lines: set[int],
) -> list[tuple[int, int]]:
    """Return smallest enclosing function/method line ranges for changed lines."""
    function_ranges = []
    for node in graph.nodes.values():
        if node.get("type") != "function":
            continue
        node_file = str(node.get("file", "")).replace("\\", "/")
        if node_file != norm_file:
            continue
        start = int(node.get("line_start", 0) or 0)
        end = int(node.get("line_end", 0) or 0)
        if start > 0 and end >= start:
            function_ranges.append((start, end))

    selected: set[tuple[int, int]] = set()
    for line in changed_lines:
        containing = [rng for rng in function_ranges if rng[0] <= line <= rng[1]]
        if containing:
            selected.add(min(containing, key=lambda rng: (rng[1] - rng[0], rng[0])))
    return sorted(selected)


def select_tests_for_changes(
    graph: OntologyGraph,
    changed_files: list[str],
    max_depth: int = 2,
    observed_coverage: dict[str, list[str]] | None = None,
    changed_lines: dict[str, set[int]] | None = None,
    line_coverage: dict[str, dict[int, list[str]]] | None = None,
    granularity: str = "hunk",
    observed_coverage_is_fresh: bool = True,
) -> dict:
    """Select the minimal ranked set of test files covering `changed_files`.

    ``granularity`` applies when ``changed_lines`` + ``line_coverage`` are provided:
    ``hunk`` selects tests covering the exact changed lines; ``enclosing_symbol``
    selects tests covering any line of the enclosing function/method.

    When fresh file-level ``observed_coverage`` exists for a changed file, static
    ``transitive_import`` expansion is skipped (dynamic evidence is the better signal);
    static mode without fresh coverage keeps transitive imports for safety.
    """
    all_test_files = sorted(
        str(n.get("name", ""))
        for n in graph.nodes.values()
        if n.get("type") == "file" and _is_test_file(str(n.get("name", "")))
    )
    test_set = set(all_test_files)

    # test_file -> {"confidence": float, "reasons": set[str]}
    scores: dict[str, dict] = {}

    def _add(test_file: str, reason: str) -> None:
        if test_file not in test_set:
            return
        conf = _CONFIDENCE_BY_REASON[reason]
        if not observed_coverage_is_fresh and reason.startswith("observed_"):
            conf = min(conf, _STALE_OBSERVED_CONFIDENCE_CAP)
        entry = scores.setdefault(test_file, {"confidence": 0.0, "reasons": set()})
        if conf > entry["confidence"]:
            entry["confidence"] = conf
        entry["reasons"].add(reason)

    for raw_file in changed_files:
        norm = raw_file.replace("\\", "/")
        if _is_test_file(norm):
            _add(norm, "changed_test")
            continue

        # 0a. Line-level observed coverage: exact hunk or enclosing function/method
        if changed_lines and line_coverage and norm in line_coverage:
            lines_for_file = changed_lines.get(norm)
            if lines_for_file:
                line_map = line_coverage[norm]
                if granularity == "enclosing_symbol":
                    symbol_hits: set[str] = set()
                    for start, end in _enclosing_function_ranges(graph, norm, lines_for_file):
                        for ln, tfs in line_map.items():
                            if start <= ln <= end:
                                symbol_hits.update(tfs)
                    if symbol_hits:
                        for tf in sorted(symbol_hits):
                            _add(tf.replace("\\", "/"), "observed_symbol")
                        if observed_coverage_is_fresh:
                            continue
                line_hits = sorted({tf for ln in lines_for_file for tf in line_map.get(ln, [])})
                if line_hits:
                    for tf in line_hits:
                        _add(tf.replace("\\", "/"), "observed_line")
                    if observed_coverage_is_fresh:
                        continue

        # 0b. File-level observed test coverage (highest confidence after direct test edit)
        observed_for_file = list(observed_coverage.get(norm, [])) if observed_coverage else []
        for tf in observed_for_file:
            _add(tf.replace("\\", "/"), "observed_coverage")

        # 1. File-level IMPORTS_FILE (1-hop & 2-hop). Keep transitive expansion in
        # static fallback; skip it only when fresh observed coverage mapped this file.
        file_imp = analyze_file_impact(graph, norm, max_depth=max_depth)
        for tf in file_imp["l1_direct_files"]:
            _add(tf, "direct_import")
        if max_depth >= 2 and not (observed_for_file and observed_coverage_is_fresh):
            for tf in file_imp["l2_transitive_files"]:
                _add(tf, "transitive_import")

        # 2. Function call graph (test functions calling symbols in changed file)
        from infra.code_intel.impact_analyzer import file_function_names

        fn_names = file_function_names(graph, norm)
        for fn in fn_names[:25]:
            if not fn or fn.startswith("_"):
                continue
            imp = analyze_impact(graph, fn, max_depth=1)
            for caller in imp.direct_callers:
                cfile = str(caller.get("file", ""))
                if _is_test_file(cfile):
                    _add(cfile, "call_graph")

        # 3. Naming convention fallback
        stem = Path(norm).stem
        if stem and stem != "__init__" and len(stem) >= 3:
            for tf in all_test_files:
                if stem in Path(tf).stem:
                    _add(tf, "convention")

    ranked = sorted(
        (
            {
                "test_file": tf,
                "confidence": round(meta["confidence"], 2),
                "reasons": sorted(meta["reasons"]),
            }
            for tf, meta in scores.items()
        ),
        key=lambda x: (-x["confidence"], x["test_file"]),
    )

    total = len(all_test_files)
    selected_count = len(ranked)
    reduction_pct = round((1.0 - (selected_count / total)) * 100.0, 1) if total > 0 and selected_count > 0 else 0.0
    fallback = selected_count == 0
    file_modules = {
        str(n.get("name", "")).replace("\\", "/"): str(n.get("module", ""))
        for n in graph.nodes.values()
        if n.get("type") == "file"
    }
    pytest_cmd = build_test_command(
        [item["test_file"] for item in ranked],
        file_modules=file_modules,
        fallback_files=[str(f) for f in changed_files],
    ) if not fallback else build_test_command([], fallback_files=[str(f) for f in changed_files])

    return {
        "changed_files": [f.replace("\\", "/") for f in changed_files],
        "selected_count": selected_count,
        "total_test_files": total,
        "reduction_pct": reduction_pct,
        "fallback_full_suite": fallback,
        "pytest_command": pytest_cmd,
        "selected_tests": ranked,
    }
