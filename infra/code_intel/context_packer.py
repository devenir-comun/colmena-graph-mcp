"""Token-budgeted context packer: full seed file + AST signatures/docstrings for Top-K blast radius."""
from __future__ import annotations

import ast
import os
from pathlib import Path

from infra.code_intel.impact_analyzer import rank_file_impact
from infra.code_intel.ontology_builder import OntologyGraph


def _estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4) if text else 0


def _signature_snippet(lines: list[str], start_line: int, max_lines: int = 8) -> list[str]:
    if start_line < 1 or start_line > len(lines):
        return []
    out: list[str] = []
    for line in lines[start_line - 1:start_line - 1 + max_lines]:
        stripped = line.rstrip()
        out.append(stripped)
        if "{" in stripped or ";" in stripped or "=>" in stripped:
            break
        if "=" in stripped and ":" not in stripped:
            break
    return out


def _extract_generic_skeleton(source: str, file_path: str) -> str:
    """Signature/type skeleton for non-Python languages via the multi-language parser."""
    from infra.code_intel.ast_parser import parse_file

    lines = source.splitlines()
    try:
        parsed = parse_file(file_path)
    except Exception:
        return "\n".join(lines[:20])
    if not parsed.functions and not parsed.classes:
        return "\n".join(lines[:20])

    out: list[str] = []
    import_lines: list[str] = []
    for imp in parsed.imports[:20]:
        if 1 <= imp.line <= len(lines):
            import_lines.append(lines[imp.line - 1].rstrip())
    if import_lines:
        out.extend(import_lines)

    symbols: list[tuple[int, str, str, str]] = []
    for cls in parsed.classes:
        symbols.append((cls.line_start, "class", cls.docstring, cls.name))
    for fn in parsed.functions:
        symbols.append((fn.line_start, "function", fn.docstring, fn.name))
    symbols.sort(key=lambda item: (item[0], item[1], item[3]))

    emitted: set[int] = set()
    for line_no, kind, doc, _name in symbols:
        if line_no in emitted:
            continue
        emitted.add(line_no)
        if doc:
            first_doc = doc.strip().splitlines()[0][:120]
            if first_doc:
                out.append(f"// {first_doc}")
        out.extend(_signature_snippet(lines, line_no))
    return "\n".join(out)


def _extract_skeleton(source: str, file_path: str = "") -> str:
    """Return compact module skeleton (imports + class/function signatures + docstrings)."""
    suffix = Path(file_path).suffix.lower() if file_path else ".py"
    if suffix != ".py":
        return _extract_generic_skeleton(source, file_path)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "\n".join(source.splitlines()[:20])

    lines = source.splitlines()
    out: list[str] = []

    def _header_and_doc(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, indent: str = "") -> None:
        start = node.lineno - 1
        end = node.body[0].lineno - 1 if node.body else node.lineno
        header_lines = lines[start:max(start + 1, end)]
        for hl in header_lines:
            out.append(hl)
        if node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                doc = first.value.value.strip().splitlines()[0]
                out.append(f'{indent}    """{doc}"""')

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            seg = ast.get_source_segment(source, node)
            if seg:
                out.append(seg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _header_and_doc(node)
        elif isinstance(node, ast.ClassDef):
            _header_and_doc(node)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    _header_and_doc(item, indent="    ")

    return "\n".join(out)


def pack_context(
    graph: OntologyGraph,
    seed_file: str,
    root_dir: str = ".",
    cochange_matrix: dict[str, dict[str, dict]] | None = None,
    token_budget: int = 3000,
    top_k: int = 8,
    seed_token_budget: int | None = None,
    min_neighbor_relative_score: float = 0.12,
) -> dict:
    """Pack a seed file plus AST skeletons of top-K impacted neighbors within `token_budget`.

    By default the seed is capped at half of `token_budget` so a large seed cannot
    starve the neighbor skeletons. Pass `seed_token_budget` to override this.
    Neighbors scoring below `min_neighbor_relative_score * top_neighbor_score` are
    treated as low-signal fill and skipped (set to 0 to disable the guard).
    """
    if token_budget < 1:
        raise ValueError("token_budget must be >= 1")
    if seed_token_budget is not None and seed_token_budget < 1:
        raise ValueError("seed_token_budget must be >= 1")
    if not 0.0 <= min_neighbor_relative_score <= 1.0:
        raise ValueError("min_neighbor_relative_score must be between 0 and 1")
    effective_seed_budget = min(seed_token_budget or token_budget // 2, token_budget)
    norm_seed = seed_file.replace("\\", "/")
    root = Path(root_dir)
    root_resolved = root.resolve()
    seed_path = (root / norm_seed).resolve()
    try:
        seed_path.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError("seed_file must stay inside the project root") from exc
    seed_text = seed_path.read_text(encoding="utf-8", errors="replace") if seed_path.is_file() else ""

    seed_header = f"### SEED: {norm_seed}\n```python\n"
    seed_footer = "\n```\n"
    seed_block = f"{seed_header}{seed_text.rstrip()}{seed_footer}"
    seed_tokens = _estimate_tokens(seed_block)
    seed_truncated = False
    if seed_tokens > effective_seed_budget:
        max_chars = max(80, effective_seed_budget * 4 - len(seed_header) - len(seed_footer) - 8)
        skeleton = _extract_skeleton(seed_text, str(seed_path))
        if skeleton and len(skeleton) <= max_chars:
            body = skeleton
        else:
            body = seed_text[:max_chars]
        seed_block = f"{seed_header}{body.rstrip()}{seed_footer}"
        seed_tokens = _estimate_tokens(seed_block)
        seed_truncated = True

    blocks = [seed_block]
    used_tokens = seed_tokens

    ranked = rank_file_impact(graph, norm_seed, cochange_matrix=cochange_matrix, top_k=top_k)
    included: list[dict] = []
    skipped = 0
    filtered_by_score = 0
    top_score = max((float(item.get("score", 0.0) or 0.0) for item in ranked), default=0.0)
    score_floor = (
        top_score * min_neighbor_relative_score
        if top_score > 0.0 and min_neighbor_relative_score > 0.0
        else 0.0
    )

    # E5b allocator (default since gate G5b passed): seed + direct imports
    # first, then neighbours greedily by referenced-symbol density per
    # token. COLMENA_PACKER=legacy restores the score-ordered loop below.
    if os.environ.get("COLMENA_PACKER", "").strip().lower() != "legacy":
        seed_id = next(
            (
                nid for nid, n in graph.nodes.items()
                if n.get("type") == "file" and str(n.get("name", "")).replace("\\", "/") == norm_seed
            ),
            None,
        )
        name_by_id = {
            nid: str(n.get("name", "")).replace("\\", "/")
            for nid, n in graph.nodes.items() if n.get("type") == "file"
        }
        direct_imports = sorted(
            name_by_id[str(e.get("to"))]
            for e in graph.edges
            if isinstance(e, dict) and e.get("type") == "imports_file"
            and str(e.get("from")) == seed_id and str(e.get("to")) in name_by_id
        )
        scores = {
            str(i["file"]).replace("\\", "/"): float(i.get("score", 0.0) or 0.0)
            for i in ranked
        }
        syms_by_file: dict[str, set[str]] = {}
        for n in graph.nodes.values():
            if n.get("type") in {"function", "class"} and n.get("file") and n.get("name"):
                syms_by_file.setdefault(
                    str(n["file"]).replace("\\", "/"), set()
                ).add(str(n["name"]))
        seed_symbols = {
            s for s in syms_by_file.get(norm_seed, set()) if len(s) > 2
        }

        def _alloc_block(rel: str) -> tuple[str, int] | None:
            fpath = root / rel
            try:
                fpath.resolve().relative_to(root_resolved)
            except ValueError:
                return None
            if not fpath.is_file():
                return None
            skel = _extract_skeleton(
                fpath.read_text(encoding="utf-8", errors="replace"), str(fpath)
            )
            if not skel.strip():
                return None
            block = f"\n### NEIGHBOR ({scores.get(rel, 0.0):.3f}): {rel}\n```python\n{skel}\n```\n"
            return block, _estimate_tokens(block)

        candidate_order: list[str] = []
        for rel in direct_imports:
            if rel != norm_seed and rel not in candidate_order:
                candidate_order.append(rel)
        for item in ranked:
            rel = str(item["file"]).replace("\\", "/")
            if rel != norm_seed and rel not in candidate_order:
                candidate_order.append(rel)

        remaining = list(candidate_order)
        while True:
            best_rel, best_block, best_gain, best_tokens = None, "", 0.0, 0
            for rel in remaining:
                if score_floor > 0.0 and scores.get(rel, 0.0) and scores[rel] < score_floor and rel not in direct_imports:
                    continue
                got = _alloc_block(rel)
                if got is None:
                    continue
                block, btok = got
                if used_tokens + btok > token_budget:
                    continue
                hits = sum(1 for s in seed_symbols if s in block) if seed_symbols else 0
                gain = hits / max(1, btok)
                if gain > best_gain:
                    best_rel, best_block, best_gain, best_tokens = rel, block, gain, btok
            if best_rel is None:
                # No symbol-density gain anywhere: fill remaining budget in
                # ranked order (legacy behaviour) so low-overlap neighbours
                # are not silently dropped.
                for rel in remaining:
                    if score_floor > 0.0 and scores.get(rel, 0.0) and scores[rel] < score_floor and rel not in direct_imports:
                        filtered_by_score += 1
                        continue
                    got = _alloc_block(rel)
                    if got is None:
                        continue
                    block, btok = got
                    if used_tokens + btok > token_budget:
                        continue
                    blocks.append(block)
                    used_tokens += btok
                    included.append({"file": rel, "score": scores.get(rel, 0.0), "tokens": btok})
                    remaining.remove(rel)
                    break
                else:
                    break
                continue
            if score_floor > 0.0 and scores.get(best_rel, 0.0) and scores[best_rel] < score_floor and best_rel not in direct_imports:
                filtered_by_score += 1
            blocks.append(best_block)
            used_tokens += best_tokens
            included.append({"file": best_rel, "score": scores.get(best_rel, 0.0), "tokens": best_tokens})
            remaining.remove(best_rel)
        skipped = len(remaining)
    else:
        for item in ranked:
            rel = str(item["file"]).replace("\\", "/")
            if score_floor > 0.0 and float(item.get("score", 0.0) or 0.0) < score_floor:
                filtered_by_score += 1
                skipped += 1
                continue
            fpath = root / rel
            try:
                fpath.resolve().relative_to(root_resolved)
            except ValueError:
                skipped += 1
                continue
            if not fpath.is_file():
                skipped += 1
                continue
            skel = _extract_skeleton(
                fpath.read_text(encoding="utf-8", errors="replace"), str(fpath)
            )
            if not skel.strip():
                skipped += 1
                continue
            block = f"\n### NEIGHBOR ({item.get('score', 0.0):.3f}): {rel}\n```python\n{skel}\n```\n"
            btok = _estimate_tokens(block)
            if used_tokens + btok > token_budget:
                skipped += 1
                continue
            blocks.append(block)
            used_tokens += btok
            included.append({"file": rel, "score": item.get("score", 0.0), "tokens": btok})

    neighbor_tokens = sum(int(item.get("tokens", 0) or 0) for item in included)
    return {
        "seed_file": norm_seed,
        "token_budget": token_budget,
        "seed_token_budget": effective_seed_budget,
        "seed_truncated": seed_truncated,
        "tokens_used": used_tokens,
        "neighbor_tokens": neighbor_tokens,
        "neighbor_token_share": round(neighbor_tokens / used_tokens, 4) if used_tokens else 0.0,
        "neighbors_included": included,
        "neighbors_skipped": skipped,
        "neighbors_filtered_by_score": filtered_by_score,
        "score_guard_ratio": min_neighbor_relative_score,
        "packed_markdown": "".join(blocks),
    }
