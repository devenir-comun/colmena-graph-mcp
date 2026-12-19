"""Code ontology builder — scans a project and builds a dependency graph.
"""

from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import structlog
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, SupportsIndex

from infra.code_intel.ast_parser import (
    ParsedFile,
    find_all_source_files,
    parse_file,
)

log = structlog.get_logger()


@dataclass
class OntologyModule:
    name: str
    path: str
    file_count: int = 0
    function_count: int = 0
    class_count: int = 0


class _TrackedDict(dict):
    """Dictionary that bumps the owning graph revision on mutation."""

    def __init__(self, owner: "OntologyGraph", *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self._owner = owner
        for key, value in dict(*args, **kwargs).items():
            super().__setitem__(key, _wrap_tracked(owner, value))

    def _touch(self) -> None:
        self._owner._bump_version()

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(key, _wrap_tracked(self._owner, value))
        self._touch()

    def __delitem__(self, key: Any) -> None:
        super().__delitem__(key)
        self._touch()

    def clear(self) -> None:
        if self:
            super().clear()
            self._touch()

    def pop(self, key: Any, *args: Any) -> Any:
        if key in self:
            value = super().pop(key)
            self._touch()
            return value
        return super().pop(key, *args)

    def popitem(self) -> tuple[Any, Any]:
        item = super().popitem()
        self._touch()
        return item

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return super().__getitem__(key)

    def update(self, *args: Any, **kwargs: Any) -> None:
        incoming = dict(*args, **kwargs)
        if incoming:
            for key, value in incoming.items():
                super().__setitem__(key, _wrap_tracked(self._owner, value))
            self._touch()


class _TrackedList(list):
    """List that bumps the owning graph revision on mutation."""

    def __init__(self, owner: "OntologyGraph", iterable: Any = ()) -> None:
        super().__init__()
        self._owner = owner
        for item in iterable:
            super().append(_wrap_tracked(owner, item))

    def _touch(self) -> None:
        self._owner._bump_version()

    def append(self, value: Any) -> None:
        super().append(_wrap_tracked(self._owner, value))
        self._touch()

    def extend(self, values: Any) -> None:
        items = [_wrap_tracked(self._owner, value) for value in values]
        if items:
            super().extend(items)
            self._touch()

    def insert(self, index: SupportsIndex, value: Any) -> None:
        super().insert(index, _wrap_tracked(self._owner, value))
        self._touch()

    def __setitem__(self, index: Any, value: Any) -> None:
        if isinstance(index, slice):
            super().__setitem__(
                index, [_wrap_tracked(self._owner, item) for item in value]
            )
        else:
            super().__setitem__(index, _wrap_tracked(self._owner, value))
        self._touch()

    def __delitem__(self, index: Any) -> None:
        super().__delitem__(index)
        self._touch()

    def pop(self, index: SupportsIndex = -1) -> Any:
        value = super().pop(index)
        self._touch()
        return value

    def remove(self, value: Any) -> None:
        super().remove(value)
        self._touch()

    def clear(self) -> None:
        if self:
            super().clear()
            self._touch()

    def reverse(self) -> None:
        super().reverse()
        self._touch()

    def sort(self, *, key: Any = None, reverse: bool = False) -> None:
        super().sort(key=key, reverse=reverse)
        self._touch()


def _wrap_tracked(owner: "OntologyGraph", value: Any) -> Any:
    """Wrap nested containers so in-place edits bump the graph revision."""
    if isinstance(value, dict):
        if isinstance(value, _TrackedDict) and value._owner is owner:
            return value
        return _TrackedDict(owner, value)
    if isinstance(value, list):
        if isinstance(value, _TrackedList) and value._owner is owner:
            return value
        return _TrackedList(owner, value)
    return value


class _TrackedNodes(dict):
    """Node map that wraps node dicts and bumps graph revision on edits."""

    def __init__(self, owner: "OntologyGraph", initial: Any = None) -> None:
        super().__init__()
        self._owner = owner
        if initial:
            self.update(initial)

    def _wrap(self, value: dict) -> _TrackedDict:
        if isinstance(value, _TrackedDict) and value._owner is self._owner:
            return value
        return _TrackedDict(self._owner, value)

    def __setitem__(self, key: Any, value: dict) -> None:
        super().__setitem__(key, self._wrap(value))
        self._owner._bump_version()

    def __delitem__(self, key: Any) -> None:
        super().__delitem__(key)
        self._owner._bump_version()

    def clear(self) -> None:
        if self:
            super().clear()
            self._owner._bump_version()

    def pop(self, key: Any, *args: Any) -> Any:
        if key in self:
            value = super().pop(key)
            self._owner._bump_version()
            return value
        return super().pop(key, *args)

    def popitem(self) -> tuple[Any, Any]:
        item = super().popitem()
        self._owner._bump_version()
        return item

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key not in self:
            self[key] = default if default is not None else {}
        return super().__getitem__(key)

    def update(self, *args: Any, **kwargs: Any) -> None:
        incoming = dict(*args, **kwargs)
        if incoming:
            for key, value in incoming.items():
                super().__setitem__(key, self._wrap(value))
            self._owner._bump_version()


class _TrackedEdges(list):
    """Edge list that wraps edge dicts and bumps graph revision on edits."""

    def __init__(self, owner: "OntologyGraph", initial: Any = None) -> None:
        super().__init__()
        self._owner = owner
        if initial:
            for edge in initial:
                super().append(self._wrap(edge))

    def _wrap(self, value: dict) -> _TrackedDict:
        if isinstance(value, _TrackedDict) and value._owner is self._owner:
            return value
        return _TrackedDict(self._owner, value)

    def append(self, value: dict) -> None:
        super().append(self._wrap(value))
        self._owner._bump_version()

    def extend(self, values: Any) -> None:
        items = [self._wrap(value) for value in values]
        if items:
            super().extend(items)
            self._owner._bump_version()

    def insert(self, index: SupportsIndex, value: dict) -> None:
        super().insert(index, self._wrap(value))
        self._owner._bump_version()

    def __setitem__(self, index: Any, value: Any) -> None:
        if isinstance(index, slice):
            super().__setitem__(index, [self._wrap(item) for item in value])
        else:
            super().__setitem__(index, self._wrap(value))
        self._owner._bump_version()

    def __delitem__(self, index: Any) -> None:
        super().__delitem__(index)
        self._owner._bump_version()

    def pop(self, index: SupportsIndex = -1) -> Any:
        value = super().pop(index)
        self._owner._bump_version()
        return value

    def remove(self, value: dict) -> None:
        super().remove(value)
        self._owner._bump_version()

    def clear(self) -> None:
        if self:
            super().clear()
            self._owner._bump_version()


class OntologyGraph:
    def __init__(
        self,
        nodes: dict[str, dict] | None = None,
        edges: list[dict] | None = None,
        modules: list[OntologyModule] | None = None,
        built_at: float = 0.0,
    ) -> None:
        self._version = 0
        self._nodes = _TrackedNodes(self, nodes)
        self._edges = _TrackedEdges(self, edges)
        self.modules: list[OntologyModule] = list(modules) if modules else []
        self.built_at = built_at

    @property
    def nodes(self) -> dict[str, dict]:
        return self._nodes

    @nodes.setter
    def nodes(self, value: dict[str, dict]) -> None:
        self._nodes = _TrackedNodes(self, value)
        self._bump_version()

    @property
    def edges(self) -> list[dict]:
        return self._edges

    @edges.setter
    def edges(self, value: list[dict]) -> None:
        self._edges = _TrackedEdges(self, value)
        self._bump_version()

    def _bump_version(self) -> None:
        self._version += 1

    @property
    def version(self) -> int:
        """Monotonic mutation counter, safe against same-size in-place edits."""
        return self._version

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def edge_count(self) -> int:
        return len(self.edges)


def _node_id(prefix: str, name: str) -> str:
    raw = f"{prefix}:{name}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def _canonical_rel_path(file_path: str, root_dir: str) -> str:
    """Repo-relative POSIX path used for portable, root-independent IDs."""
    try:
        rel = os.path.relpath(os.path.abspath(file_path), os.path.abspath(root_dir))
    except ValueError:
        rel = file_path
    return rel.replace("\\", "/")


def _symbol_qualname(symbol: Any) -> str:
    return str(getattr(symbol, "qualname", "") or symbol.name)


def _function_node_id(file_path: str, func: Any) -> str:
    return _node_id("function", f"{file_path.replace('\\', '/')}::{_symbol_qualname(func)}")


def _class_node_id(file_path: str, cls: Any) -> str:
    return _node_id("class", f"{file_path.replace('\\', '/')}::{_symbol_qualname(cls)}")


def canonicalize_edges(edges: list[dict]) -> list[dict]:
    """Return unique relations while preserving deterministic first-seen order.

    Calls are a relation set, not a multiset of call sites. The legacy Ladybug
    `call_count` property remains at its default value for compatibility.
    """
    seen: set[tuple[str, str, str]] = set()
    unique: list[dict] = []
    for edge in edges:
        key = (str(edge["from"]), str(edge["to"]), str(edge["type"]))
        if key not in seen:
            seen.add(key)
            unique.append(edge)
    return unique


_MANIFEST_PKG_CACHE: dict[str, tuple[str, str | None]] = {}


def _manifest_package_name(manifest: Path) -> str | None:
    """Package/module name declared by a Cargo.toml, package.json or go.mod."""
    key = os.path.normcase(os.path.abspath(str(manifest)))
    stamp = _cache_stamp(manifest)
    hit = _MANIFEST_PKG_CACHE.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    name: str | None = None
    try:
        # utf-8-sig: manifests written on Windows often carry a BOM,
        # which tomllib/json reject.
        text = manifest.read_text(encoding="utf-8-sig", errors="replace")
        if manifest.name == "go.mod":
            match = re.search(r"^\s*module\s+(\S+)", text, re.MULTILINE)
            if match:
                name = match.group(1).strip()
        elif manifest.suffix.lower() == ".toml":
            import tomllib

            data = tomllib.loads(text)
            pkg = data.get("package") if isinstance(data, dict) else None
            if isinstance(pkg, dict) and isinstance(pkg.get("name"), str) and pkg["name"].strip():
                name = pkg["name"].strip()
        elif manifest.suffix.lower() == ".json":
            data = json.loads(text)
            if isinstance(data, dict) and isinstance(data.get("name"), str) and data["name"].strip():
                name = data["name"].strip()
    except Exception:
        name = None
    _MANIFEST_PKG_CACHE[key] = (stamp, name)
    return name


def _nearest_manifest_module(file_path: str, root_dir: str, manifest_name: str) -> str | None:
    abs_dir = Path(os.path.abspath(os.path.dirname(file_path)))
    abs_root = Path(os.path.abspath(root_dir))
    for _ in range(64):
        cand = abs_dir / manifest_name
        if cand.is_file():
            named = _manifest_package_name(cand)
            if named:
                return named
        if abs_dir == abs_root:
            break
        parent = abs_dir.parent
        if parent == abs_dir:
            break
        abs_dir = parent
    return None


def _module_from_path(file_path: str, root_dir: str) -> str:
    # Manifest-driven modules: Rust crates, Go modules and JS/TS packages
    # keep their declared identity instead of collapsing to the first
    # path component (e.g. every crate under crates/quant-harness/*).
    ext = Path(file_path).suffix.lower()
    manifest = {".rs": "Cargo.toml", ".go": "go.mod"}.get(ext)
    if manifest:
        named = _nearest_manifest_module(file_path, root_dir, manifest)
        if named:
            return named
    elif ext in {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}:
        named = _nearest_manifest_module(file_path, root_dir, "package.json")
        if named:
            return named
    rel = os.path.relpath(file_path, root_dir)
    parts = rel.replace("\\", "/").split("/")
    if len(parts) >= 3 and parts[0] in {"crates", "packages", "apps", "services", "libs"}:
        return f"{parts[0]}/{parts[1]}"
    if len(parts) >= 2:
        return parts[0]
    return "__root__"


def _walk_and_parse(
    root_dir: str, exclude_dirs: set | None, max_files: int,
) -> tuple[list[str], dict[str, ParsedFile], dict[str, list[str]], dict[str, dict[str, list[str]]]]:
    files = find_all_source_files(root_dir, exclude_dirs)
    if max_files > 0:
        files = files[:max_files]
    parsed: dict[str, ParsedFile] = {}
    fn_lookup: dict[str, list[str]] = defaultdict(list)
    file_fn_lookup: dict[str, dict[str, list[str]]] = {}
    for f in files:
        node_path = _canonical_rel_path(f, root_dir)
        result = parse_file(f)
        parsed[node_path] = result
        local_map: dict[str, list[str]] = defaultdict(list)
        for func in result.functions:
            fid = _function_node_id(node_path, func)
            fn_lookup[func.name].append(fid)
            local_map[func.name].append(fid)
        file_fn_lookup[node_path] = dict(local_map)
    return files, parsed, fn_lookup, file_fn_lookup


def _register_file_node(graph: OntologyGraph, file_path: str, root_dir: str,
                         result: ParsedFile, mod_name: str) -> str:
    node_path = file_path.replace("\\", "/")
    short_path = os.path.relpath(file_path, root_dir).replace("\\", "/")
    nid = _node_id("file", _canonical_rel_path(file_path, root_dir))
    graph.nodes[nid] = {
        "type": "file", "name": short_path, "path": node_path,
        "language": result.language, "loc": result.loc,
        "docstring": result.docstring[:200] if result.docstring else "",
        "module": mod_name,
    }
    return nid


def _register_function_nodes(graph: OntologyGraph, file_key: str, short_path: str,
                               mod_name: str, func: Any, fn_lookup: dict[str, list[str]]) -> str:
    fid = _function_node_id(file_key, func)
    graph.nodes[fid] = {
        "type": "function", "name": func.name, "qualname": _symbol_qualname(func), "file": short_path,
        "line_start": func.line_start, "line_end": func.line_end,
        "complexity": func.complexity,
        "docstring": func.docstring[:200] if func.docstring else "",
        "decorators": func.decorators, "module": mod_name,
        "exported": bool(getattr(func, "exported", False)),
    }
    return fid


def _register_class_nodes(graph: OntologyGraph, file_key: str, short_path: str,
                           mod_name: str, cls: Any) -> str:
    cid = _class_node_id(file_key, cls)
    graph.nodes[cid] = {
        "type": "class", "name": cls.name, "qualname": _symbol_qualname(cls), "file": short_path,
        "line_start": cls.line_start, "line_end": cls.line_end,
        "bases": cls.bases, "methods": cls.methods, "module": mod_name,
        "exported": bool(getattr(cls, "exported", False)),
    }
    return cid


def _build_module_objects(graph: OntologyGraph, module_files: dict[str, list[str]],
                           root_dir: str) -> None:
    for mod_name, mod_files in module_files.items():
        om = OntologyModule(
            name=mod_name,
            path=os.path.join(root_dir, mod_name).replace("\\", "/"),
            file_count=len(mod_files),
        )
        total_fns = sum(
            1 for n in graph.nodes.values()
            if n.get("type") == "function" and n.get("module", "") == mod_name
        )
        total_cls = sum(
            1 for n in graph.nodes.values()
            if n.get("type") == "class" and n.get("module", "") == mod_name
        )
        om.function_count = total_fns
        om.class_count = total_cls
        graph.modules.append(om)


def _module_file_index_from_paths(files: dict[str, str]) -> dict[str, str]:
    """Map dotted Python module names (including src/-layout roots) to file node IDs."""
    mod_to_fid: dict[str, str] = {}

    def _index_rel(rel_path: str, nid: str) -> None:
        no_ext = rel_path[:-3]
        dotted = no_ext.replace("/", ".")
        mod_to_fid.setdefault(dotted, nid)
        if rel_path.endswith("/__init__.py"):
            pkg = rel_path[: -len("/__init__.py")].replace("/", ".")
            mod_to_fid.setdefault(pkg, nid)

    for nid, raw_rel in sorted(files.items(), key=lambda item: (item[1], item[0])):
        rel = raw_rel.replace("\\", "/")
        if not rel.endswith(".py"):
            continue
        _index_rel(rel, nid)
        if rel.startswith("src/"):
            _index_rel(rel[len("src/"):], nid)
        elif "/src/" in rel:
            _index_rel(rel.split("/src/", 1)[1], nid)
    return mod_to_fid


def _build_module_file_index(graph: OntologyGraph) -> dict[str, str]:
    return _module_file_index_from_paths({
        nid: str(node.get("name", ""))
        for nid, node in graph.nodes.items()
        if node.get("type") == "file"
    })


_TS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_CPP_EXTENSIONS = {
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".cu", ".cuh",
}
_DOTTED_IMPORT_EXTENSIONS = {
    ".java": (".java",),
    ".kt": (".kt", ".kts"),
    ".kts": (".kt", ".kts"),
    ".cs": (".cs",),
}


def _resolve_dotted_imports(
    src_id: str, deps: list[tuple[str, list[str], bool]],
    by_rel: dict[str, str], extensions: tuple[str, ...],
) -> list[str]:
    targets: set[str] = set()
    files = [
        (rel, fid) for rel, fid in sorted(by_rel.items())
        if any(rel.endswith(ext) for ext in extensions)
    ]
    for dep_mod, _names, _is_rel in deps:
        mod = dep_mod.strip().strip('"').strip("'")
        if not mod:
            continue
        wildcard = mod.endswith(".*")
        if wildcard:
            mod = mod[:-2]
        segs = [part for part in mod.split(".") if part and part != "*"]
        if not segs:
            continue
        # Exact class/file match, dropping trailing member segments (e.g. static imports).
        matched = False
        if not wildcard:
            for cut in range(len(segs), 0, -1):
                path = "/".join(segs[:cut])
                for ext in extensions:
                    full = path + ext
                    for rel, fid in files:
                        if fid != src_id and (rel == full or rel.endswith("/" + full)):
                            targets.add(fid)
                            matched = True
                if matched:
                    break
        if matched:
            continue
        # Namespace/package fallback: all source files under matching directory suffix.
        for cut in range(len(segs), 0, -1):
            package = "/".join(segs[:cut])
            found = False
            for rel, fid in files:
                if fid == src_id:
                    continue
                directory = posixpath.dirname(rel)
                if directory == package or directory.endswith("/" + package):
                    targets.add(fid)
                    found = True
            if found:
                break
    return sorted(targets)


_TS_CONFIG_CACHE: dict[str, dict[str, Any]] = {}
# cache key -> [(abspath, stamp)] for the config and its `extends` chain
_TS_CONFIG_DEPS: dict[str, list[tuple[str, str]]] = {}
_GO_MOD_CACHE: dict[str, str] = {}
_CARGO_NAMES_CACHE: dict[str, tuple[str, ...]] = {}


def _cache_stamp(path: Path) -> str:
    """mtime+size stamp so long-lived MCP servers do not serve stale config."""
    try:
        st = path.stat()
        return f"{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        return "missing"


def _strip_jsonc(text: str) -> str:
    out: list[str] = []
    i = 0
    in_string = False
    escaped = False
    while i < len(text):
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < len(text) and text[i + 1] == "/":
            while i < len(text) and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and i + 1 < len(text) and text[i + 1] == "*":
            while i + 1 < len(text) and not (text[i] == "*" and text[i + 1] == "/"):
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            out.append("  ")
            i += 2
            continue
        out.append(ch)
        i += 1
    return re.sub(r",\s*([}\]])", r"\1", "".join(out))


def _norm_join(base: str, tail: str) -> str:
    joined = posixpath.normpath(posixpath.join(base or ".", tail))
    return "" if joined == "." else joined


def _load_ts_config(root_dir: str, config_rel: str, seen: set[str] | None = None) -> dict[str, Any]:
    config_path = Path(root_dir) / config_rel
    key = (
        os.path.normcase(os.path.abspath(str(config_path)))
        + "@" + _cache_stamp(config_path)
    )
    if key in _TS_CONFIG_CACHE:
        cached_deps = _TS_CONFIG_DEPS.get(key, [])
        if all(_cache_stamp(Path(p)) == stamp for p, stamp in cached_deps):
            return _TS_CONFIG_CACHE[key]
        # An `extends` ancestor changed: drop stale entry and reload.
        del _TS_CONFIG_CACHE[key]
        _TS_CONFIG_DEPS.pop(key, None)
    active_seen = seen or set()
    if config_rel in active_seen:
        return {"base_url": None, "paths": {}}
    active_seen.add(config_rel)
    try:
        data = json.loads(_strip_jsonc(config_path.read_text(encoding="utf-8", errors="replace")))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    config_dir = posixpath.dirname(config_rel)
    base: dict[str, Any] = {"base_url": None, "paths": {}}
    deps: list[tuple[str, str]] = [
        (os.path.normcase(os.path.abspath(str(config_path))), _cache_stamp(config_path))
    ]
    extends = data.get("extends")
    extends_list: list[Any] = (
        [extends] if isinstance(extends, str)
        else extends if isinstance(extends, list)
        else []
    )
    for ext_entry in extends_list:
        if not isinstance(ext_entry, str) or not ext_entry.strip():
            continue
        ext_rel = _norm_join(config_dir, ext_entry.strip())
        if not ext_rel.endswith(".json"):
            ext_rel += ".json"
        ext_path = Path(root_dir) / ext_rel
        ext_abs = os.path.normcase(os.path.abspath(str(ext_path)))
        if not ext_path.is_file():
            # Record the missing base so creating it later invalidates us.
            deps.append((ext_abs, "missing"))
            continue
        loaded = _load_ts_config(root_dir, ext_rel, active_seen)
        if loaded.get("base_url") is not None:
            base["base_url"] = loaded["base_url"]
        if isinstance(loaded.get("paths"), dict):
            base["paths"].update(loaded["paths"])
        ext_key = ext_abs + "@" + _cache_stamp(ext_path)
        deps.extend(_TS_CONFIG_DEPS.get(ext_key, [(ext_abs, _cache_stamp(ext_path))]))
    compiler = data.get("compilerOptions")
    compiler = compiler if isinstance(compiler, dict) else {}
    base_url = base.get("base_url")
    if isinstance(compiler.get("baseUrl"), str):
        base_url = _norm_join(config_dir, compiler["baseUrl"])
    paths = dict(base.get("paths", {}))
    if isinstance(compiler.get("paths"), dict):
        base_for_paths = base_url if base_url is not None else config_dir
        for pattern, targets in compiler["paths"].items():
            if not isinstance(targets, list):
                continue
            resolved: list[str] = []
            for target in targets:
                if isinstance(target, str):
                    resolved.append(_norm_join(base_for_paths, target))
            paths[str(pattern)] = resolved
    result = {"base_url": base_url, "paths": paths}
    _TS_CONFIG_CACHE[key] = result
    _TS_CONFIG_DEPS[key] = deps
    return result


def _find_ts_config(root_dir: str, src_rel: str) -> dict[str, Any] | None:
    current = posixpath.dirname(src_rel)
    while True:
        for name in ("tsconfig.json", "jsconfig.json"):
            rel = posixpath.join(current, name) if current else name
            if (Path(root_dir) / rel).is_file():
                return _load_ts_config(root_dir, rel)
        if not current:
            return None
        current = posixpath.dirname(current)


def _ts_candidates(base: str) -> list[str]:
    candidates = [base]
    if base.endswith((".js", ".jsx", ".mjs", ".cjs")):
        stem = base.rsplit(".", 1)[0]
        candidates.extend(stem + ext for ext in (".ts", ".tsx", ".js", ".jsx"))
    candidates.extend(base + ext for ext in _TS_EXTENSIONS)
    candidates.extend(posixpath.join(base, "index" + ext) for ext in _TS_EXTENSIONS)
    return candidates


def _ts_export_values(entry: Any) -> list[str]:
    """Flatten package.json exports/condition maps preferring source-first conditions."""
    values: list[str] = []
    if isinstance(entry, str):
        values.append(entry)
    elif isinstance(entry, list):
        for item in entry:
            values.extend(_ts_export_values(item))
    elif isinstance(entry, dict):
        preferred = (
            "@zod/source", "source", "import", "module", "default", "types", "require",
        )
        seen: set[str] = set()
        for key in preferred:
            if key in entry:
                seen.add(key)
                values.extend(_ts_export_values(entry[key]))
        for key, value in entry.items():
            if key not in seen:
                values.extend(_ts_export_values(value))
    return values


def _ts_substitute_export(entry: Any, rest: str) -> Any:
    if isinstance(entry, str):
        return entry.replace("*", rest)
    if isinstance(entry, list):
        return [_ts_substitute_export(item, rest) for item in entry]
    if isinstance(entry, dict):
        return {
            key: _ts_substitute_export(value, rest)
            for key, value in entry.items()
        }
    return entry


def _ts_match_export(exports: Any, subkey: str) -> Any:
    if isinstance(exports, str):
        return exports if subkey == "." else None
    if not isinstance(exports, dict):
        return None
    has_subpaths = any(str(key).startswith(".") for key in exports)
    if not has_subpaths:
        return exports if subkey == "." else None
    if subkey in exports:
        return exports[subkey]
    for raw_key, value in exports.items():
        key = str(raw_key)
        if "*" not in key:
            continue
        prefix, suffix = key.split("*", 1)
        if (
            subkey.startswith(prefix)
            and subkey.endswith(suffix)
            and len(subkey) >= len(prefix) + len(suffix)
        ):
            rest = subkey[len(prefix): len(subkey) - len(suffix) if suffix else None]
            return _ts_substitute_export(value, rest)
    return None


def _build_ts_package_index(
    file_paths: dict[str, str], root_dir: str | None,
) -> dict[str, list[dict[str, Any]]]:
    """Index local package.json manifests reachable from indexed TS source files."""
    if not root_dir:
        return {}
    candidate_dirs: set[str] = set()
    checked: set[str] = set()
    for raw_rel in file_paths.values():
        rel = str(raw_rel).replace("\\", "/")
        if not rel.endswith(_TS_EXTENSIONS):
            continue
        current = posixpath.dirname(rel)
        while True:
            manifest_rel = posixpath.join(current, "package.json") if current else "package.json"
            if manifest_rel not in checked:
                checked.add(manifest_rel)
                if (Path(root_dir) / manifest_rel).is_file():
                    candidate_dirs.add(current)
            if not current:
                break
            current = posixpath.dirname(current)
    packages: dict[str, list[dict[str, Any]]] = {}
    for package_dir in sorted(candidate_dirs):
        manifest_rel = (
            posixpath.join(package_dir, "package.json") if package_dir else "package.json"
        )
        try:
            raw = (Path(root_dir) / manifest_rel).read_text(encoding="utf-8", errors="replace")
            data = json.loads(_strip_jsonc(raw))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        info = {
            "name": name.strip(),
            "root": package_dir,
            "exports": data.get("exports"),
            "source": data.get("source"),
            "module": data.get("module"),
            "main": data.get("main"),
            "types": data.get("types"),
        }
        packages.setdefault(info["name"], []).append(info)
    return packages


def _ts_package_candidates(
    spec: str, src_rel: str, packages: dict[str, list[dict[str, Any]]],
) -> list[str]:
    if not packages or spec.startswith((".", "/", "#")):
        return []
    if spec.startswith("@"):
        parts = spec.split("/")
        if len(parts) < 2:
            return []
        package_name = "/".join(parts[:2])
        subpath = "/".join(parts[2:])
    else:
        package_name, _, subpath = spec.partition("/")
    infos = packages.get(package_name)
    if not infos:
        return []
    containing = [
        info for info in infos
        if not info["root"] or src_rel.startswith(info["root"] + "/")
    ]
    info = max(containing, key=lambda item: len(item["root"])) if containing else infos[0]
    package_root = str(info["root"])
    subkey = "./" + subpath if subpath else "."
    entry = _ts_match_export(info.get("exports"), subkey)
    targets: list[str] = []
    if isinstance(entry, str):
        targets.append(entry)
    elif isinstance(entry, (dict, list)):
        targets.extend(_ts_export_values(entry))
    if not subpath:
        for field in ("source", "module", "main", "types"):
            value = info.get(field)
            if isinstance(value, str):
                targets.append(value)
    candidates: list[str] = []
    for target in targets:
        normalized = posixpath.normpath(posixpath.join(package_root, target))
        candidates.extend(_ts_candidates(normalized))
    if subpath:
        fallback_bases = (
            posixpath.join(package_root, subpath),
            posixpath.join(package_root, "src", subpath),
        )
    else:
        fallback_bases = (
            posixpath.join(package_root, "src", "index"),
            posixpath.join(package_root, "index"),
        )
    for base in fallback_bases:
        candidates.extend(_ts_candidates(base))
    return candidates


def _find_go_module(root_dir: str, src_rel: str) -> tuple[str, str]:
    current = posixpath.dirname(src_rel)
    while True:
        rel = posixpath.join(current, "go.mod") if current else "go.mod"
        path = Path(root_dir) / rel
        if path.is_file():
            key = os.path.normcase(os.path.abspath(str(path))) + "@" + _cache_stamp(path)
            cached = _GO_MOD_CACHE.get(key)
            if cached is None:
                text = path.read_text(encoding="utf-8", errors="replace")
                match = re.search(r"^\s*module\s+(\S+)", text, re.MULTILINE)
                cached = match.group(1).strip() if match else ""
                _GO_MOD_CACHE[key] = cached
            return current, cached
        if not current:
            return "", ""
        current = posixpath.dirname(current)


def _read_cargo_names(cargo_path: Path) -> tuple[str, ...]:
    key = os.path.normcase(os.path.abspath(str(cargo_path))) + "@" + _cache_stamp(cargo_path)
    if key in _CARGO_NAMES_CACHE:
        return _CARGO_NAMES_CACHE[key]
    names: set[str] = set()
    try:
        text = cargo_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    section = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped.strip("[]").strip()
            continue
        if section in {"package", "lib"}:
            match = re.match(r'^name\s*=\s*["\']([^"\']+)["\']', stripped)
            if match:
                names.add(match.group(1))
    result = tuple(sorted(names))
    _CARGO_NAMES_CACHE[key] = result
    return result


def _rust_crate_dir(rel_path: str) -> str:
    parts = rel_path.replace("\\", "/").split("/")
    if len(parts) >= 2 and parts[0] == "crates":
        return f"{parts[0]}/{parts[1]}"
    if "src" in parts[:-1]:
        idx = parts.index("src")
        return "/".join(parts[:idx])
    return ""


def _resolve_go_imports(
    src_id: str, src_rel: str, deps: list[tuple[str, list[str], bool]],
    by_rel: dict[str, str], root_dir: str | None = None,
) -> list[str]:
    go_dirs: dict[str, list[str]] = {}
    for rel, fid in sorted(by_rel.items()):
        if rel.endswith(".go"):
            go_dirs.setdefault(posixpath.dirname(rel), []).append(fid)
    module_dir, module_path = ("", "")
    if root_dir:
        module_dir, module_path = _find_go_module(root_dir, src_rel)
    targets: set[str] = set()
    for dep_mod, _names, _is_rel in deps:
        spec = dep_mod.strip().strip('"').strip("'")
        if not spec:
            continue
        if spec.startswith("."):
            base = posixpath.normpath(posixpath.join(posixpath.dirname(src_rel), spec))
            for fid in go_dirs.get(base, []):
                if fid != src_id:
                    targets.add(fid)
            continue
        if module_path:
            if spec == module_path:
                for fid in go_dirs.get(module_dir, []):
                    if fid != src_id:
                        targets.add(fid)
                continue
            if spec.startswith(module_path + "/"):
                rest = spec[len(module_path) + 1:]
                target_dir = _norm_join(module_dir, rest)
                if target_dir in go_dirs:
                    for fid in go_dirs[target_dir]:
                        if fid != src_id:
                            targets.add(fid)
                    continue
        segs = [part for part in spec.split("/") if part and part not in {".", ".."}]
        if not segs:
            continue
        for k in range(len(segs), 0, -1):
            suffix = "/".join(segs[-k:])
            matched_dirs = [
                directory for directory in go_dirs
                if directory == suffix or directory.endswith("/" + suffix)
            ]
            if matched_dirs:
                for directory in matched_dirs:
                    for fid in go_dirs[directory]:
                        if fid != src_id:
                            targets.add(fid)
                break
    return sorted(targets)


def _resolve_cpp_includes(
    src_id: str, src_rel: str, deps: list[tuple[str, list[str], bool]],
    by_rel: dict[str, str],
) -> list[str]:
    src_dir = posixpath.dirname(src_rel)
    targets: set[str] = set()
    for dep_mod, _names, is_rel in deps:
        spec = dep_mod.replace("\\", "/").strip()
        if not spec:
            continue
        candidates: list[str] = []
        if not spec.startswith("/"):
            candidates.append(posixpath.normpath(posixpath.join(src_dir, spec)))
        candidates.append(posixpath.normpath(spec))
        found = False
        for candidate in candidates:
            fid = by_rel.get(candidate)
            if fid and fid != src_id:
                targets.add(fid)
                found = True
                break
        if found:
            continue
        if is_rel or "/" in spec:
            suffix = "/" + spec.lstrip("/")
            for rel, fid in sorted(by_rel.items()):
                if rel.endswith(suffix) and fid != src_id:
                    targets.add(fid)
                    break
    return sorted(targets)


def _rust_crate_inner(rel_path: str) -> tuple[str, list[str]]:
    parts = rel_path.replace("\\", "/").split("/")
    crate = ""
    src_idx = next((idx for idx, part in enumerate(parts[:-1]) if part == "src"), None)
    if src_idx is not None:
        if src_idx >= 1 and parts[0] == "crates":
            crate = parts[1]
        inner = parts[src_idx + 1:]
    elif parts and parts[0] == "crates" and len(parts) >= 3:
        crate = parts[1]
        inner = parts[2:]
    else:
        inner = parts
    return crate, inner


def _rust_module_parts(inner: list[str]) -> list[str]:
    if not inner:
        return []
    filename = inner[-1]
    stem = filename[:-3] if filename.endswith(".rs") else filename
    if stem in {"mod", "lib", "main"}:
        return inner[:-1]
    return [*inner[:-1], stem]


def _build_rust_module_index(
    file_paths: dict[str, str], root_dir: str | None = None,
) -> dict[str, str]:
    index: dict[str, str] = {}
    items = sorted(
        (str(rel).replace("\\", "/"), fid) for fid, rel in file_paths.items()
    )
    for rel, fid in items:
        if not rel.endswith(".rs"):
            continue
        crate, inner = _rust_crate_inner(rel)
        mod_parts = _rust_module_parts(inner)
        aliases: set[str] = set()
        if crate:
            aliases.add(crate)
            aliases.add(crate.replace("-", "_"))
        crate_dir = _rust_crate_dir(rel)
        if crate_dir and not crate:
            base_name = posixpath.basename(crate_dir)
            aliases.add(base_name)
            aliases.add(base_name.replace("-", "_"))
        if root_dir:
            cargo_rel = posixpath.join(crate_dir, "Cargo.toml") if crate_dir else "Cargo.toml"
            for name in _read_cargo_names(Path(root_dir) / cargo_rel):
                aliases.add(name)
                aliases.add(name.replace("-", "_"))
        keys: set[str] = set()
        if mod_parts:
            modpath = "::".join(mod_parts)
            keys.add(modpath)
            for alias in aliases:
                keys.add(f"{alias}::{modpath}")
        else:
            for alias in aliases:
                keys.add(alias)
        for key in keys:
            index.setdefault(key, fid)
    return index


def _rust_candidate_keys(
    module: str, names: list[str], src_crate: str, src_module: list[str],
) -> list[str]:
    raw = [part for part in module.split("::") if part]
    if not raw:
        return []
    variants: list[tuple[str, list[str]]] = []
    if raw[0] == "crate":
        variants.append((src_crate, raw[1:]))
        variants.append(("", raw[1:]))
    elif raw[0] == "self":
        variants.append((src_crate, src_module + raw[1:]))
        variants.append(("", src_module + raw[1:]))
    elif raw[0] == "super":
        base = list(src_module)
        rest = list(raw)
        while rest and rest[0] == "super":
            if base:
                base.pop()
            rest = rest[1:]
        variants.append((src_crate, base + rest))
        variants.append(("", base + rest))
    else:
        variants.append((raw[0], raw[1:]))
        variants.append((src_crate, raw))
        variants.append(("", raw))

    keys: list[str] = []
    for crate, tail in variants:
        options = [tail]
        if not names and tail:
            options.append(tail[:-1])
        for parts in options:
            path = "::".join(parts)
            if crate and path:
                keys.append(f"{crate}::{path}")
                keys.append(f"{crate.replace('-', '_')}::{path}")
            elif crate:
                keys.append(crate)
                keys.append(crate.replace("-", "_"))
            elif path:
                keys.append(path)
    return keys


def _resolve_ts_imports(
    src_id: str, src_rel: str, deps: list[tuple[str, list[str], bool]],
    by_rel: dict[str, str], root_dir: str | None = None,
    ts_packages: dict[str, list[dict[str, Any]]] | None = None,
) -> list[str]:
    targets: set[str] = set()
    src_dir = posixpath.dirname(src_rel)
    config = _find_ts_config(root_dir, src_rel) if root_dir else None
    if ts_packages is None and root_dir:
        ts_packages = _build_ts_package_index(
            {fid: rel for rel, fid in by_rel.items()}, root_dir
        )
    packages = ts_packages or {}
    for dep_mod, _names, _is_rel in deps:
        spec = dep_mod.strip()
        if not spec:
            continue
        candidates: list[str] = []
        if spec.startswith("."):
            base = posixpath.normpath(posixpath.join(src_dir, spec))
            candidates = _ts_candidates(base)
        else:
            if config:
                for pattern, mapped_targets in config.get("paths", {}).items():
                    if "*" in pattern:
                        prefix, suffix = pattern.split("*", 1)
                        if spec.startswith(prefix) and spec.endswith(suffix):
                            rest = spec[len(prefix): len(spec) - len(suffix) if suffix else None]
                            for mapped in mapped_targets:
                                candidates.extend(_ts_candidates(mapped.replace("*", rest)))
                    elif spec == pattern:
                        for mapped in mapped_targets:
                            candidates.extend(_ts_candidates(mapped))
                base_url = config.get("base_url")
                if base_url is not None:
                    candidates.extend(_ts_candidates(_norm_join(base_url, spec)))
            candidates.extend(_ts_package_candidates(spec, src_rel, packages))
        for candidate in candidates:
            target = by_rel.get(candidate)
            if target and target != src_id:
                targets.add(target)
                break
    return sorted(targets)


def _resolve_rust_imports(
    src_id: str, src_rel: str, deps: list[tuple[str, list[str], bool]],
    file_paths: dict[str, str], root_dir: str | None = None,
    index: dict[str, str] | None = None,
) -> list[str]:
    if index is None:
        index = _build_rust_module_index(file_paths, root_dir=root_dir)
    src_crate, src_inner = _rust_crate_inner(src_rel)
    src_module = _rust_module_parts(src_inner)
    targets: set[str] = set()
    for dep_mod, names, _is_rel in deps:
        for key in _rust_candidate_keys(dep_mod, names, src_crate, src_module):
            target = index.get(key)
            if target and target != src_id:
                targets.add(target)
                break
    return sorted(targets)


def _resolve_file_dependencies(
    src_id: str,
    src_rel: str,
    deps: list[tuple[str, list[str], bool]],
    mod_to_fid: dict[str, str],
    project_modules: set[str],
    file_paths: dict[str, str] | None = None,
    root_dir: str | None = None,
    rust_index: dict[str, str] | None = None,
    ts_packages: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[list[str], list[str]]:
    """Resolve fine-grained file imports and coarse internal-module dependencies."""
    import_targets: set[str] = set()
    module_targets: set[str] = set()
    src_rel = src_rel.replace("\\", "/")
    ext = "." + src_rel.rsplit(".", 1)[-1].lower() if "." in src_rel else ""
    if file_paths is not None and ext in _TS_EXTENSIONS:
        by_rel = {
            str(rel).replace("\\", "/"): fid for fid, rel in file_paths.items()
        }
        import_targets.update(_resolve_ts_imports(
            src_id, src_rel, deps, by_rel, root_dir=root_dir,
            ts_packages=ts_packages,
        ))
        return sorted(import_targets), []
    if file_paths is not None and ext == ".rs":
        import_targets.update(_resolve_rust_imports(
            src_id, src_rel, deps, file_paths, root_dir=root_dir, index=rust_index
        ))
        return sorted(import_targets), []
    if file_paths is not None and ext == ".go":
        by_rel = {
            str(rel).replace("\\", "/"): fid for fid, rel in file_paths.items()
        }
        import_targets.update(_resolve_go_imports(
            src_id, src_rel, deps, by_rel, root_dir=root_dir
        ))
        return sorted(import_targets), []
    if file_paths is not None and ext in _CPP_EXTENSIONS:
        by_rel = {
            str(rel).replace("\\", "/"): fid for fid, rel in file_paths.items()
        }
        import_targets.update(_resolve_cpp_includes(src_id, src_rel, deps, by_rel))
        return sorted(import_targets), []
    if file_paths is not None and ext in _DOTTED_IMPORT_EXTENSIONS:
        by_rel = {
            str(rel).replace("\\", "/"): fid for fid, rel in file_paths.items()
        }
        import_targets.update(_resolve_dotted_imports(
            src_id, deps, by_rel, _DOTTED_IMPORT_EXTENSIONS[ext]
        ))
        return sorted(import_targets), []
    src_pkg = src_rel.rsplit("/", 1)[0].replace("/", ".") if "/" in src_rel else ""

    for dep_mod, dep_names, is_rel in deps:
        dep_nice = dep_mod.split(".")[0] if "." in dep_mod else dep_mod
        if dep_nice in project_modules:
            module_targets.add(dep_nice)

        candidates: list[str] = []
        if is_rel and src_pkg:
            base = f"{src_pkg}.{dep_mod}" if dep_mod else src_pkg
            candidates.append(base)
            candidates.extend(f"{base}.{nm}" for nm in dep_names if nm and nm != "*")
        elif dep_mod:
            candidates.append(dep_mod)
            candidates.extend(f"{dep_mod}.{nm}" for nm in dep_names if nm and nm != "*")

        for candidate in candidates:
            target_fid = mod_to_fid.get(candidate)
            if target_fid and target_fid != src_id:
                import_targets.add(target_fid)

    return sorted(import_targets), sorted(module_targets)


def _register_dependency_edges(
    graph: OntologyGraph,
    imports_map: dict[str, list[tuple[str, list[str], bool]]],
    root_dir: str | None = None,
) -> None:
    file_paths = {
        nid: str(node.get("name", ""))
        for nid, node in graph.nodes.items()
        if node.get("type") == "file"
    }
    mod_to_fid = _module_file_index_from_paths(file_paths)
    project_modules = {module.name for module in graph.modules}
    rust_index = (
        _build_rust_module_index(file_paths, root_dir=root_dir)
        if any(str(rel).endswith(".rs") for rel in file_paths.values())
        else None
    )
    ts_packages = (
        _build_ts_package_index(file_paths, root_dir)
        if root_dir and any(
            str(rel).endswith(_TS_EXTENSIONS) for rel in file_paths.values()
        )
        else {}
    )

    for file_path, deps in imports_map.items():
        f_id = _node_id("file", file_path)
        if f_id not in graph.nodes:
            continue
        src_rel = str(graph.nodes[f_id].get("name", "")).replace("\\", "/")
        import_targets, module_targets = _resolve_file_dependencies(
            f_id, src_rel, deps, mod_to_fid, project_modules,
            file_paths=file_paths, root_dir=root_dir, rust_index=rust_index,
            ts_packages=ts_packages,
        )
        for target_fid in import_targets:
            graph.edges.append({"from": f_id, "to": target_fid, "type": "imports_file"})
        for dep_nice in module_targets:
            dep_id = _node_id("module", dep_nice)
            if dep_id not in graph.nodes:
                graph.nodes[dep_id] = {"type": "module", "name": dep_nice}
            graph.edges.append({"from": f_id, "to": dep_id, "type": "depends_on"})


def _resolve_call_target(
    call_name: str,
    caller_file_key: str,
    mod_name: str,
    fid: str,
    file_fn_lookup: dict[str, dict[str, list[str]]],
    fn_lookup: dict[str, list[str]],
    nodes: dict[str, dict],
    allowed_ids: set[str] | None = None,
) -> str | None:
    """Resolve calls deterministically, preferring lexical/local and same-module candidates.

    ``self.X`` / ``cls.X`` / ``this.X`` call tokens prefer methods defined
    on the caller's own class before falling back to bare-name resolution.

    ``allowed_ids`` (E1b scoped binding maps, `COLMENA_SCOPED_RESOLUTION`):
    when given, the global candidate pool is restricted to functions bound
    by the caller file's imports (direct imports plus barrel re-export
    expansion). Ambiguous bare names with no in-scope candidate resolve to
    None instead of binding to an unrelated same-named function; a
    repo-unique bare name still resolves.
    """
    def ordered(candidates: list[str]) -> list[str]:
        return list(dict.fromkeys(candidates))

    def norm_qual(qualname: str) -> str:
        return qualname.replace("::", ".")

    def class_of(qualname: str) -> str:
        norm = norm_qual(qualname)
        return norm.rsplit(".", 1)[0] if "." in norm else ""

    def class_matches(candidate_class: str, want: str) -> bool:
        return (
            candidate_class == want
            or candidate_class.startswith(want + ".")
            or want.startswith(candidate_class + ".")
        )

    receiver = None
    target_name = call_name
    if "." in call_name:
        head, rest = call_name.split(".", 1)
        if head and rest and all(ch.isalnum() or ch in "_$" for ch in head):
            receiver = head
            target_name = rest

    local = [cid for cid in file_fn_lookup.get(caller_file_key, {}).get(target_name, []) if cid != fid]
    candidates = [cid for cid in fn_lookup.get(target_name, []) if cid != fid]
    if allowed_ids is not None:
        scoped = [cid for cid in candidates if cid in allowed_ids]
        if scoped:
            candidates = scoped
        elif len(candidates) != 1 or receiver:
            # Ambiguous name with no in-scope candidate: refuse to bind
            # to an arbitrary same-named function elsewhere (ghost edge).
            # A repo-unique bare name survives as the sole candidate;
            # receiver calls (obj.m()) get no unique fallback.
            candidates = []

    if receiver:
        caller_norm = norm_qual(str(nodes.get(fid, {}).get("qualname", "")))
        class_nodes = {
            norm_qual(str(n.get("qualname", ""))): n
            for n in nodes.values()
            if n.get("type") == "class" and n.get("qualname")
        }
        caller_class = ""
        for cq in class_nodes:
            if caller_norm == cq or caller_norm.startswith(cq + "."):
                if len(cq) > len(caller_class):
                    caller_class = cq
        if not caller_class and "." in caller_norm:
            # No class node (e.g. synthetic graphs): first segment is the
            # outermost class for `Alpha.caller.inner` nested functions.
            caller_class = caller_norm.split(".", 1)[0]

        def _base_names(cls_name: str) -> list[str]:
            node = class_nodes.get(cls_name)
            if node is None:
                node = next(
                    (n for q, n in class_nodes.items() if q.rsplit(".", 1)[-1] == cls_name),
                    None,
                )
            out: list[str] = []
            for base in (node or {}).get("bases", []) or []:
                simple = norm_qual(str(base)).split(".")[-1].split("[")[0].strip()
                if simple and simple not in out:
                    out.append(simple)
            return out

        def _class_hierarchy(cls_name: str) -> list[str]:
            out: list[str] = []
            queue = [cls_name] if cls_name else []
            seen: set[str] = set()
            while queue:
                cur = queue.pop(0)
                if not cur or cur in seen:
                    continue
                seen.add(cur)
                out.append(cur)
                queue.extend(_base_names(cur))
            return out

        strict_receiver = receiver in {"self", "cls", "this", "super", "base"}
        if receiver in {"self", "cls", "this"}:
            want_classes = _class_hierarchy(caller_class)
        elif receiver in {"super", "base"}:
            want_classes = []
            if caller_class:
                for base in _base_names(caller_class):
                    want_classes.extend(_class_hierarchy(base))
        else:
            # Explicit receiver: Beta.target(), obj.m() (unknown type ->
            # no class match, falls back to bare-name resolution below).
            want_classes = [receiver]

        for want in want_classes:
            for pool in (local, candidates):
                # Exact class wins over nested-class prefix matches.
                exact = [
                    cid for cid in pool
                    if class_of(str(nodes.get(cid, {}).get("qualname", ""))) == want
                ]
                if exact:
                    return ordered(exact)[0]
                matches = [
                    cid for cid in pool
                    if class_matches(class_of(str(nodes.get(cid, {}).get("qualname", ""))), want)
                    or (
                        receiver in {"super", "base"}
                        and class_of(str(nodes.get(cid, {}).get("qualname", ""))).rsplit(".", 1)[-1] == want
                    )
                    or (
                        receiver not in {"self", "cls", "this"}
                        and class_of(str(nodes.get(cid, {}).get("qualname", ""))).rsplit(".", 1)[-1]
                        == want.rsplit(".", 1)[-1]
                    )
                ]
                if matches:
                    return ordered(matches)[0]
        if strict_receiver and want_classes:
            # Receiver-aware calls must resolve within the caller's hierarchy;
            # never fall back to an unrelated same-named method elsewhere.
            return None

    if local:
        # Preserve the legacy "last lexical definition wins" local behavior.
        return ordered(local)[-1]

    if not candidates:
        return None
    same_module = [cid for cid in candidates if nodes.get(cid, {}).get("module") == mod_name]
    return ordered(same_module or candidates)[0]


def build_ontology(
    root_dir: str,
    exclude_dirs: set | None = None,
    max_files: int = 0,
) -> OntologyGraph:
    """Scan a project directory and build full code ontology."""
    t0 = time.time()
    graph = OntologyGraph(built_at=t0)
    files, parsed, fn_lookup, file_fn_lookup = _walk_and_parse(root_dir, exclude_dirs, max_files)

    module_files: dict[str, list[str]] = defaultdict(list)
    imports_map: dict[str, list[tuple[str, list[str], bool]]] = defaultdict(list)
    pending_calls: list[tuple[str, str, str, list[str]]] = []
    pending_refs: list[tuple[str, str, str, list[str]]] = []

    for file_path in files:
        mod_name = _module_from_path(file_path, root_dir)
        module_files[mod_name].append(file_path)
        node_path = _canonical_rel_path(file_path, root_dir)
        result = parsed[node_path]
        short_path = os.path.relpath(file_path, root_dir).replace("\\", "/")
        nid = _register_file_node(graph, file_path, root_dir, result, mod_name)
        mod_id = _node_id("module", mod_name)
        if mod_id not in graph.nodes:
            graph.nodes[mod_id] = {"type": "module", "name": mod_name}
        graph.edges.append({"from": nid, "to": mod_id, "type": "belongs_to_module"})

        for func in result.functions:
            fid = _register_function_nodes(graph, node_path, short_path, mod_name, func, fn_lookup)
            graph.nodes[fid]["file_id"] = nid
            graph.edges.append({"from": fid, "to": nid, "type": "defined_in"})
            if func.calls:
                pending_calls.append((fid, node_path, mod_name, func.calls))

        for cls in result.classes:
            cid = _register_class_nodes(graph, node_path, short_path, mod_name, cls)
            graph.nodes[cid]["file_id"] = nid
            graph.edges.append({"from": cid, "to": nid, "type": "defined_in"})

        for imp in result.imports:
            imports_map[node_path].append((imp.module, list(imp.names), bool(imp.is_relative)))
        if result.references:
            pending_refs.append((nid, node_path, mod_name, list(result.references)))

    # E1b scoped binding maps (COLMENA_SCOPED_RESOLUTION=1): restrict
    # cross-file candidates to functions in files bound by this file's
    # imports, expanded through re-export barrels up to 3 hops. TS uses
    # the same file-resolution machinery as IMPORTS_FILE edges; Python
    # uses module-path resolution against indexed files. Other languages
    # keep the legacy local/same-module/global policy.
    _scoped_allowed: dict[str, set[str]] = {}
    _scoped_on = os.environ.get("COLMENA_SCOPED_RESOLUTION", "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    _scoped_langs = {"typescript", "javascript", "python"}
    _scoped_keys = {
        fp for fp, res in parsed.items() if res.language in _scoped_langs
    }
    if _scoped_on and _scoped_keys:
        _file_paths = {
            nid: str(node.get("name", ""))
            for nid, node in graph.nodes.items()
            if node.get("type") == "file"
        }
        _mod_to_fid = _module_file_index_from_paths(_file_paths)
        _ts_packages = _build_ts_package_index(_file_paths, root_dir)
        _project_modules = {
            str(node.get("name", ""))
            for node in graph.nodes.values()
            if node.get("type") == "module"
        }
        _fid_to_key = {_node_id("file", k): k for k in file_fn_lookup}
        _targets_cache: dict[str, list[str]] = {}

        def _targets_of(_fp2: str) -> list[str]:
            if _fp2 not in _targets_cache:
                _fid2 = _node_id("file", _fp2)
                _rel2 = str(graph.nodes.get(_fid2, {}).get("name", "")).replace("\\", "/")
                _t2, _m2 = _resolve_file_dependencies(
                    _fid2, _rel2, imports_map.get(_fp2, []), _mod_to_fid,
                    _project_modules, file_paths=_file_paths, root_dir=root_dir,
                    rust_index=None, ts_packages=_ts_packages,
                )
                _targets_cache[_fp2] = _t2
            return _targets_cache[_fp2]

        for _fp in _scoped_keys:
            _f_id = _node_id("file", _fp)
            _seen_files = {_f_id}
            _frontier = [_f_id]
            for _hop in range(3):
                _next: list[str] = []
                for _cur in _frontier:
                    _cur_key = _fid_to_key.get(_cur)
                    if not _cur_key:
                        continue
                    for _t in _targets_of(_cur_key):
                        if _t not in _seen_files:
                            _seen_files.add(_t)
                            _next.append(_t)
                _frontier = _next
                if not _frontier:
                    break
            _allowed: set[str] = set()
            for _tfid in _seen_files:
                _tkey = _fid_to_key.get(_tfid)
                if _tkey:
                    for _ids in file_fn_lookup.get(_tkey, {}).values():
                        _allowed.update(_ids)
            _scoped_allowed[_fp] = _allowed

    for fid, node_path, mod_name, calls in pending_calls:
        for call_name in calls:
            if not call_name or (call_name.startswith("__") and call_name.endswith("__")):
                continue
            target_id = _resolve_call_target(
                call_name, node_path, mod_name, fid, file_fn_lookup, fn_lookup, graph.nodes,
                allowed_ids=_scoped_allowed.get(node_path),
            )
            if target_id and target_id != fid:
                graph.edges.append({"from": fid, "to": target_id, "type": "calls"})

    for file_id, node_path, mod_name, refs in pending_refs:
        ref_ids: set[str] = set()
        for ref_name in refs:
            if not ref_name or (ref_name.startswith("__") and ref_name.endswith("__")):
                continue
            target_id = _resolve_call_target(
                ref_name, node_path, mod_name, file_id, file_fn_lookup, fn_lookup, graph.nodes
            )
            if target_id and target_id != file_id:
                ref_ids.add(target_id)
        if ref_ids:
            graph.nodes[file_id]["referenced_ids"] = sorted(ref_ids)

    _build_module_objects(graph, module_files, root_dir)
    _register_dependency_edges(graph, imports_map, root_dir=root_dir)
    graph.edges = canonicalize_edges(graph.edges)

    dt = time.time() - t0
    log.info("ontology.built", files=len(files), nodes=graph.node_count,
             edges=graph.edge_count, modules=len(graph.modules), seconds=round(dt, 2))
    return graph


def module_dependency_matrix(graph: OntologyGraph) -> dict[str, dict[str, int]]:
    """Build a dependency matrix: modules × modules with edge count."""
    matrix: dict[str, dict[str, int]] = {}
    for edge in graph.edges:
        if edge["type"] != "depends_on":
            continue
        from_type = graph.nodes.get(edge["from"], {}).get("type", "")
        to_type = graph.nodes.get(edge["to"], {}).get("type", "")
        if from_type == "module" or to_type != "module":
            continue
        from_mod = graph.nodes.get(edge["from"], {}).get("module", "__root__")
        to_mod = graph.nodes.get(edge["to"], {}).get("name", "__unknown__")
        if from_mod not in matrix:
            matrix[from_mod] = {}
        matrix[from_mod][to_mod] = matrix[from_mod].get(to_mod, 0) + 1
    return matrix
