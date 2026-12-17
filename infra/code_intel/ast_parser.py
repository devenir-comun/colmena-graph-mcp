"""Multi-language structural parser and import scanner.

Python uses the built-in ``ast`` module. The other indexed languages
(JS/TS, Rust, Go, C/C++, Java, Kotlin, C#) use regex-based structural
scanners over comment/string-masked source; they are not full AST
parsers. A tree-sitter walker exists in this module but is not wired
into ``parse_file`` dispatch for the indexed languages.
"""

from __future__ import annotations
import ast
import importlib.util
import os
import re
import structlog
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = structlog.get_logger()


@dataclass
class ParsedFunction:
    name: str
    file_path: str
    line_start: int
    line_end: int
    docstring: str = ""
    complexity: float = 0.0
    decorators: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    qualname: str = ""
    exported: bool = False


@dataclass
class ParsedClass:
    name: str
    file_path: str
    line_start: int
    line_end: int
    docstring: str = ""
    bases: list[str] = field(default_factory=list)
    methods: list[str] = field(default_factory=list)
    qualname: str = ""
    exported: bool = False


@dataclass
class ParsedImport:
    module: str
    names: list[str]
    line: int
    is_relative: bool = False
    is_type_checking: bool = False


@dataclass
class ParsedFile:
    path: str
    language: str
    imports: list[ParsedImport] = field(default_factory=list)
    functions: list[ParsedFunction] = field(default_factory=list)
    classes: list[ParsedClass] = field(default_factory=list)
    exports: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    docstring: str = ""
    loc: int = 0
    parse_error: str = ""


# ── Language detection ─────────────────────────────────────────────

_LANG_BY_EXT = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".rs": "rust",
    ".go": "go",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
    ".cu": "cpp",
    ".cuh": "cpp",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".cs": "csharp",
    ".swift": "swift",
    ".sol": "solidity",
    ".rb": "ruby",
    ".php": "php",
}

# Extensions indexed by the default scanner (tree-sitter optional; regex fallback used).
SOURCE_EXTENSIONS = frozenset({
    ".py", ".rs", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".go", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".cu", ".cuh",
    ".java", ".kt", ".kts", ".cs",
})


def is_source_file(file_path: str) -> bool:
    return Path(file_path).suffix.lower() in SOURCE_EXTENSIONS


def detect_language(file_path: str) -> str:
    ext = Path(file_path).suffix.lower()
    return _LANG_BY_EXT.get(ext, "unknown")


# ── Python AST parser (built-in ast) ─────────────────────────

def _extract_import(node: ast.AST, result: ParsedFile) -> None:
    if isinstance(node, ast.Import):
        for alias in node.names:
            result.imports.append(ParsedImport(
                module=alias.name or "", names=[alias.asname] if alias.asname else [],
                line=node.lineno,
            ))
    elif isinstance(node, ast.ImportFrom):
        names = [alias.name or "" for alias in node.names]
        result.imports.append(ParsedImport(
            module=node.module or "", names=names, line=node.lineno,
            is_relative=node.level > 0,
            is_type_checking=bool(getattr(node, "type_comment", None)),
        ))


def _extract_decorator(d: ast.expr) -> str:
    if isinstance(d, ast.Call):
        return _extract_decorator(d.func)
    if isinstance(d, ast.Name):
        return d.id
    if isinstance(d, ast.Attribute) and isinstance(d.value, ast.Name):
        return f"{d.value.id}.{d.attr}"
    return "?"


def _compute_complexity(node: ast.AST) -> int:
    return sum(1 for _ in ast.walk(node)
               if isinstance(_, (ast.If, ast.For, ast.While, ast.Try,
                                 ast.ExceptHandler, ast.BoolOp, ast.comprehension)))


def _extract_function_calls(node: ast.AST) -> list[str]:
    calls = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Name):
                calls.append(child.func.id)
            elif isinstance(child.func, ast.Attribute):
                # Preserve receivers (self/cls/super/ExplicitClass/obj) so
                # resolution can prefer the receiver's class over bare-name
                # matches; unknown receivers fall back to the bare name.
                recv = child.func.value
                recv_name = None
                if isinstance(recv, ast.Name):
                    recv_name = recv.id
                elif (
                    isinstance(recv, ast.Call)
                    and isinstance(recv.func, ast.Name)
                    and recv.func.id == "super"
                ):
                    recv_name = "super"
                if recv_name:
                    calls.append(f"{recv_name}.{child.func.attr}")
                else:
                    calls.append(child.func.attr)
    return sorted(set(calls))


def _extract_functions(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    file_path: str,
    result: ParsedFile,
    qualname: str,
) -> None:
    doc = ast.get_docstring(node) or ""
    result.functions.append(ParsedFunction(
        name=node.name, file_path=file_path,
        line_start=node.lineno, line_end=node.end_lineno or node.lineno,
        docstring=doc, complexity=_compute_complexity(node),
        decorators=[_extract_decorator(d) for d in node.decorator_list],
        calls=_extract_function_calls(node),
        qualname=qualname,
    ))


def _extract_classes(node: ast.ClassDef, file_path: str, result: ParsedFile, qualname: str) -> None:
    bases = []
    for b in node.bases:
        if isinstance(b, ast.Name):
            bases.append(b.id)
        elif isinstance(b, ast.Attribute) and isinstance(b.value, ast.Name):
            bases.append(f"{b.value.id}.{b.attr}")
    methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    doc = ast.get_docstring(node) or ""
    result.classes.append(ParsedClass(
        name=node.name, file_path=file_path,
        line_start=node.lineno, line_end=node.end_lineno or node.lineno,
        docstring=doc, bases=bases, methods=methods,
        qualname=qualname,
    ))


def _extract_exports(node: ast.Assign, result: ParsedFile) -> None:
    for target in node.targets:
        if isinstance(target, ast.Name) and target.id == "__all__":
            if isinstance(node.value, ast.List):
                for elt in node.value.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        result.exports.append(elt.value)


class _PythonSymbolVisitor(ast.NodeVisitor):
    """Extract symbols with lexical scope so same-named definitions cannot collide."""

    def __init__(self, file_path: str, result: ParsedFile) -> None:
        self._file_path = file_path
        self._result = result
        self._scope: list[str] = []

    def _qualified(self, name: str) -> str:
        return ".".join([*self._scope, name])

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        _extract_functions(node, self._file_path, self._result, self._qualified(node.name))
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:  # noqa: N802
        self._visit_function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:  # noqa: N802
        _extract_classes(node, self._file_path, self._result, self._qualified(node.name))
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()


def _parse_python(file_path: str) -> ParsedFile:
    result = ParsedFile(path=file_path, language="python")
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            source = f.read()
        result.loc = source.count("\n")
    except Exception as e:
        result.parse_error = str(e)
        return result

    try:
        tree = ast.parse(source, filename=file_path)
    except SyntaxError as e:
        result.parse_error = f"syntax error: {e}"
        return result

    if isinstance(tree.body, list) and tree.body:
        first = tree.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            result.docstring = first.value.value.strip()

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            _extract_import(node, result)
        elif isinstance(node, ast.Assign):
            _extract_exports(node, result)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in result.references:
                result.references.append(node.id)
        elif isinstance(node, ast.Attribute):
            if node.attr not in result.references:
                result.references.append(node.attr)
    result.references.sort()

    _PythonSymbolVisitor(file_path, result).visit(tree)
    return result


# ── Tree-sitter multi-language parser ──────────────────────────────

_TS_PARSERS: dict[str, Any] = {}


def _get_ts_parser(language: str) -> Any:
    if language in _TS_PARSERS:
        return _TS_PARSERS[language]
    try:
        import tree_sitter as ts
        lang_map = {
            "javascript": ("tree_sitter_javascript", "Language", "javascript"),
            "typescript": ("tree_sitter_typescript", "Language", "typescript"),
            "rust": ("tree_sitter_rust", "Language", "rust"),
            "go": ("tree_sitter_go", "Language", "go"),
        }
        lang_info = lang_map.get(language)
        if not lang_info:
            return None
        mod_name, lang_attr, _ = lang_info
        mod = importlib.import_module(mod_name)
        lang_cls = getattr(mod, lang_attr)
        parser = ts.Parser(lang_cls)
        _TS_PARSERS[language] = parser
        return parser
    except Exception:
        log.debug("ts_parser_unavailable", language=language)
        return None


# ── Regex-based import scanner (fallback for all languages) ─────────

_IMPORT_PATTERNS: dict[str, list[tuple[str, str, int, bool]]] = {
    "python": [
        (r'^\s*import\s+(\S+)', "module", 0, False),
        (r'^\s*from\s+(\S+)\s+import', "module", 0, True),
    ],
    "javascript": [
        (r"(?:import|export)\s+.*?\s+from\s+['\"]([^'\"]+)['\"]", "module", 0, False),
        (r"(?:const|let|var)\s+\w+\s*=\s*require\s*\(\s*['\"]([^'\"]+)['\"]", "module", 0, False),
    ],
    "typescript": [
        (r"(?:import|export)\s+.*?\s+from\s+['\"]([^'\"]+)['\"]", "module", 0, False),
        (r"(?:import|export)\s+type\s+.*?\s+from\s+['\"]([^'\"]+)['\"]", "module", 0, True),
    ],
    "rust": [
        (r'^\s*use\s+([^;]+);', "module", 0, False),
        (r'^\s*extern\s+crate\s+(\S+);', "module", 0, False),
    ],
    "go": [
        (r'^\s*import\s+["]([^"]+)["]', "module", 0, False),
        (r'^\s*import\s+\(\s*\n([^)]+)\)', "module", 0, False),
    ],
    "java": [
        (r'^\s*import\s+([^;]+);', "module", 0, False),
    ],
    "solidity": [
        (r'^\s*import\s+["\']([^"\']+)["\']', "module", 0, False),
    ],
}


def _scan_imports_regex(file_path: str, language: str) -> list[ParsedImport]:
    imports: list[ParsedImport] = []
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except Exception:
        return imports

    patterns = _IMPORT_PATTERNS.get(language, [])
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "#", "/*", "*")):
            continue
        for pat, _type, _, is_type_only in patterns:
            m = re.match(pat, stripped)
            if m:
                module = m.group(1).strip()
                imports.append(ParsedImport(
                    module=module,
                    names=[],
                    line=i,
                    is_type_checking=is_type_only,
                ))
                break
    return imports


# ── Public API ─────────────────────────────────────────────────────

def parse_file(file_path: str) -> ParsedFile:
    """Parse a single file. Returns ParsedFile with imports, functions, classes."""
    lang = detect_language(file_path)
    if lang == "python":
        return _parse_python(file_path)

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            source = f.read()
    except Exception as e:
        return ParsedFile(path=file_path, language=lang, parse_error=str(e))

    if lang == "rust":
        return _parse_rust(file_path, source)
    if lang == "go":
        return _parse_go(file_path, source)
    if lang in {"c", "cpp"}:
        return _parse_cpp(file_path, source, lang)
    if lang == "java":
        return _parse_java(file_path, source)
    if lang == "kotlin":
        return _parse_kotlin(file_path, source)
    if lang == "csharp":
        return _parse_csharp(file_path, source)
    if lang in {"typescript", "javascript"}:
        return _parse_typescript(file_path, source, lang)

    result = ParsedFile(path=file_path, language=lang, loc=source.count("\n"))

    # Try tree-sitter for other supported languages
    ts_parser = _get_ts_parser(lang)
    if ts_parser:
        try:
            tree = ts_parser.parse(bytes(source, "utf-8"))
            result.docstring = ""
            root = tree.root_node
            cursor = root.walk()
            _walk_ts_tree(cursor, result)
        except Exception as e:
            log.debug("ts_parse_fallback", file=file_path, error=str(e))

    # Fallback: regex imports
    result.imports = _scan_imports_regex(file_path, lang)

    return result


def _walk_ts_tree(cursor: Any, result: ParsedFile) -> None:
    """Walk tree-sitter CST extracting functions, classes, exports."""
    visited = set()
    while True:
        node = cursor.node
        if node.id not in visited:
            visited.add(node.id)
            node_type = node.type

            if node_type in ("function_declaration", "function_definition",
                             "method_definition", "async_function_declaration"):
                name_node = node.child_by_field_name("name")
                if name_node:
                    result.functions.append(ParsedFunction(
                        name=name_node.text.decode("utf-8", errors="replace"),
                        file_path=result.path,
                        line_start=node.start_point[0] + 1,
                        line_end=node.end_point[0] + 1,
                    ))

            elif node_type in ("class_declaration", "class_definition"):
                name_node = node.child_by_field_name("name")
                if name_node:
                    result.classes.append(ParsedClass(
                        name=name_node.text.decode("utf-8", errors="replace"),
                        file_path=result.path,
                        line_start=node.start_point[0] + 1,
                        line_end=node.end_point[0] + 1,
                    ))

        if not cursor.goto_first_child():
            while not cursor.goto_next_sibling():
                if not cursor.goto_parent():
                    return


_CALL_RE = re.compile(r"(?<![A-Za-z0-9_$])([A-Za-z_$][A-Za-z0-9_$]*)\s*\(")
_RECV_CALL_RE = re.compile(
    r"\b(this|self|cls|super|base|[A-Z][A-Za-z0-9_$]*)(?:\.|->|::)(#?[A-Za-z_$][A-Za-z0-9_$]*)\s*\("
)
_RUST_KEYWORDS = {
    "if", "else", "for", "while", "loop", "match", "return", "break", "continue",
    "unsafe", "async", "await", "move", "let", "const", "static", "mut", "ref",
    "where", "impl", "trait", "struct", "enum", "fn", "pub", "use", "mod", "crate",
    "self", "super", "Some", "None", "Ok", "Err", "Box", "Vec", "String", "Option",
    "Result", "true", "false", "as", "in", "type", "dyn",
}
_TS_KEYWORDS = {
    "if", "else", "for", "while", "do", "switch", "case", "catch", "try", "finally",
    "return", "break", "continue", "throw", "new", "typeof", "instanceof", "void",
    "delete", "await", "yield", "function", "class", "interface", "type", "enum",
    "namespace", "import", "export", "from", "as", "default", "extends", "implements",
    "constructor", "super", "this", "let", "const", "var", "true", "false", "null",
    "undefined", "in", "of", "async", "static", "get", "set", "public", "private",
    "protected", "readonly", "abstract", "override", "declare",
}

_RUST_FN_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?(?:const\s+)?"
    r"fn\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_RUST_TYPE_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(struct|enum|trait)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_RUST_IMPL_RE = re.compile(
    r"^\s*impl(?:<[^>]*>)?\s+(?:[A-Za-z0-9_:<>]+\s+for\s+)?([A-Za-z_][A-Za-z0-9_]*)"
)
_TS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:class|interface|enum)\s+"
    r"([A-Za-z_$][\w$]*)(?:<[^>]*>)?(?:\s+extends\s+([A-Za-z0-9_$.]+))?"
)
_TS_TYPE_RE = re.compile(
    r"^\s*(?:export\s+)?(?:declare\s+)?type\s+([A-Za-z_$][\w$]*)"
    r"(?:<[^>]*>)?\s*="
)
_TS_FUNC_RE = re.compile(
    r"^\s*(?:(?:export|default|declare|async)\s+)*function\s*\*?\s*"
    r"([A-Za-z_$][\w$]*)\s*(?:<[^<>]*>)?\s*\("
)
_TS_ARROW_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*"
    r"(?::\s*(?:[^=]|=>)+?)?\s*=\s*(?:async\s+)?"
    r"(?:function\b|(?:<[^>]*>\s*)?\([^)]*\)\s*(?::\s*[^=]+?)?\s*=>|"
    r"[A-Za-z_$][\w$]*\s*=>)"
)
_TS_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|readonly|abstract|async|override|get|set)\s+)*"
    r"(#?[A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\([^;]*\)\s*(?::\s*[^={]+)?\s*\{"
)


def _find_block_end(lines: list[str], start_idx: int, language: str) -> int:
    """Return 1-based end line of a declaration body starting at start_idx (0-based)."""
    depth = 0
    started = False
    in_block_comment = False
    in_string: str | None = None
    i = start_idx
    while i < len(lines):
        line = lines[i]
        j = 0
        while j < len(line):
            ch = line[j]
            if in_block_comment:
                if ch == "*" and j + 1 < len(line) and line[j + 1] == "/":
                    in_block_comment = False
                    j += 2
                    continue
                j += 1
                continue
            if in_string is not None:
                if ch == "\\":
                    j += 2
                    continue
                if ch == in_string:
                    in_string = None
                j += 1
                continue
            if ch == "/" and j + 1 < len(line) and line[j + 1] == "/":
                break
            if ch == "/" and j + 1 < len(line) and line[j + 1] == "*":
                in_block_comment = True
                j += 2
                continue
            if ch == '"':
                in_string = '"'
                j += 1
                continue
            if language == "typescript" and ch in "'`":
                in_string = ch
                j += 1
                continue
            if language == "go" and ch in "'`":
                in_string = ch
                j += 1
                continue
            if language in {"c", "cpp", "java", "kotlin", "csharp"} and ch == "'":
                in_string = "'"
                j += 1
                continue
            if language == "rust" and ch == "'":
                if j + 2 < len(line) and line[j + 1] != "\\" and line[j + 2] == "'":
                    j += 3
                    continue
                if j + 3 < len(line) and line[j + 1] == "\\" and line[j + 3] == "'":
                    j += 4
                    continue
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth <= 0:
                    return i + 1
            elif ch == ";" and not started:
                return i + 1
            j += 1
        i += 1
    return len(lines) if started else start_idx + 1


def _extract_range_calls(
    lines: list[str], start_idx: int, end_idx: int, language: str, own_name: str,
) -> list[str]:
    text = "\n".join(lines[start_idx:end_idx])
    keywords = {
        "rust": _RUST_KEYWORDS,
        "go": _GO_KEYWORDS,
        "c": _CPP_KEYWORDS,
        "cpp": _CPP_KEYWORDS,
        "java": _JAVA_KEYWORDS,
        "kotlin": _KT_KEYWORDS,
        "csharp": _CS_KEYWORDS,
    }.get(language, _TS_KEYWORDS)
    calls: set[str] = set()
    recv_name_starts: set[int] = set()
    for match in _RECV_CALL_RE.finditer(text):
        recv, name = match.group(1), match.group(2)
        recv_name_starts.add(match.start(2))
        if name in keywords or name == own_name:
            continue
        calls.add(f"{recv}.{name}")
    for match in _CALL_RE.finditer(text):
        if match.start(1) in recv_name_starts:
            continue  # already recorded with its receiver prefix
        name = match.group(1)
        if name in keywords or name == own_name:
            continue
        calls.add(name)
    return sorted(calls)


def _estimate_complexity(text: str, language: str) -> float:
    if language == "rust":
        pattern = r"\b(?:if|for|while|loop|match)\b|&&|\|\|"
    elif language == "go":
        pattern = r"\b(?:if|for|range|case)\b|&&|\|\|"
    elif language in {"c", "cpp"}:
        pattern = r"\b(?:if|for|while|switch|case|catch)\b|\?|&&|\|\|"
    elif language in {"java", "csharp"}:
        pattern = r"\b(?:if|for|foreach|while|switch|case|catch)\b|\?|&&|\|\|"
    elif language == "kotlin":
        pattern = r"\b(?:if|for|while|when|catch)\b|&&|\|\|"
    else:
        pattern = r"\b(?:if|for|while|switch|catch|case)\b|&&|\|\||\?\?"
    return float(len(re.findall(pattern, text)))


def _collect_rust_doc(lines: list[str], start_idx: int) -> str:
    doc: list[str] = []
    i = start_idx - 1
    while i >= 0:
        stripped = lines[i].strip()
        if stripped.startswith("///"):
            doc.append(stripped[3:].strip())
            i -= 1
        elif stripped.startswith("#["):
            i -= 1
        else:
            break
    return "\n".join(reversed(doc))


def _collect_ts_doc(lines: list[str], start_idx: int) -> str:
    i = start_idx - 1
    while i >= 0 and not lines[i].strip():
        i -= 1
    if i < 0 or not lines[i].strip().endswith("*/"):
        return ""
    block: list[str] = []
    while i >= 0:
        line = lines[i]
        block.append(line)
        if "/**" in line or "/*" in line:
            break
        i -= 1
    text = "\n".join(reversed(block))
    text = re.sub(r"/\*\*?|\*/", "", text)
    cleaned = [re.sub(r"^\s*\*\s?", "", line) for line in text.splitlines()]
    return "\n".join(cleaned).strip()


def _parse_rust_imports(lines: list[str]) -> list[ParsedImport]:
    imports: list[ParsedImport] = []
    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "/*", "*")):
            continue
        mod_match = re.match(
            r"(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", stripped
        )
        if mod_match:
            imports.append(ParsedImport(
                module=f"self::{mod_match.group(1)}", names=[], line=line_no
            ))
            continue
        use_match = re.match(r"(?:pub(?:\([^)]*\))?\s+)?use\s+([^;]+);", stripped)
        if use_match:
            expr = use_match.group(1).strip()
            if "{" in expr and "}" in expr:
                prefix, rest = expr.split("{", 1)
                prefix = prefix.rstrip(":").strip()
                inner = rest.rsplit("}", 1)[0]
                names: list[str] = []
                for item in (part.strip() for part in inner.split(",")):
                    if not item:
                        continue
                    item = item.split(" as ")[0].strip()
                    if item and item != "self" and "{" not in item:
                        names.append(item)
                imports.append(ParsedImport(module=prefix, names=names, line=line_no))
            else:
                expr = expr.split(" as ")[0].strip()
                imports.append(ParsedImport(module=expr, names=[], line=line_no))
            continue
        extern_match = re.match(r"extern\s+crate\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", stripped)
        if extern_match:
            imports.append(ParsedImport(module=extern_match.group(1), names=[], line=line_no))
    return imports


def _parse_rust(file_path: str, source: str) -> ParsedFile:
    result = ParsedFile(path=file_path, language="rust")
    result.loc = source.count("\n")
    lines = source.splitlines()
    clean_lines = _aligned_clean_lines(source, "rust", lines)

    module_doc: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("//!"):
            module_doc.append(stripped[3:].strip())
        elif not stripped:
            continue
        elif module_doc:
            break
        else:
            break
    result.docstring = "\n".join(module_doc)

    classes_by_name: dict[str, ParsedClass] = {}
    impl_ranges: list[tuple[int, int, str]] = []
    for i, line in enumerate(clean_lines):
        impl_match = _RUST_IMPL_RE.match(line)
        if impl_match:
            end = _find_block_end(clean_lines, i, "rust")
            impl_ranges.append((i + 1, end, impl_match.group(1)))
            continue
        type_match = _RUST_TYPE_RE.match(line)
        if type_match:
            kind, name = type_match.group(1), type_match.group(2)
            end = _find_block_end(clean_lines, i, "rust")
            cls = ParsedClass(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_rust_doc(lines, i),
                bases=[kind] if kind == "trait" else [],
                methods=[],
                qualname=name,
            )
            result.classes.append(cls)
            classes_by_name[name] = cls
            continue
        fn_match = _RUST_FN_RE.match(line)
        if fn_match:
            name = fn_match.group(1)
            end = _find_block_end(clean_lines, i, "rust")
            impl_type = next(
                (tname for start, finish, tname in impl_ranges if start <= i + 1 <= finish),
                None,
            )
            qualname = f"{impl_type}::{name}" if impl_type else name
            body = "\n".join(clean_lines[i:end])
            result.functions.append(ParsedFunction(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_rust_doc(lines, i),
                complexity=_estimate_complexity(body, "rust"),
                calls=_extract_range_calls(clean_lines, i, end, "rust", name),
                qualname=qualname,
                exported=bool(re.match(r"^\s*pub\b", line)),
            ))

    for func in result.functions:
        if "::" not in func.qualname:
            continue
        cls_name = func.qualname.split("::", 1)[0]
        cls = classes_by_name.get(cls_name)
        if cls is not None and func.name not in cls.methods:
            cls.methods.append(func.name)

    result.imports = _parse_rust_imports(clean_lines)
    return result


def _parse_ts_imports(
    lines: list[str], code_lines: list[str] | None = None,
) -> list[ParsedImport]:
    imports: list[ParsedImport] = []
    from_re = re.compile(
        r"^(?:import|export)\s+(?:type\s+)?.*?\s+from\s+['\"]([^'\"]+)['\"]"
    )
    side_effect_re = re.compile(r"^import\s+['\"]([^'\"]+)['\"]")
    require_re = re.compile(r"(?:require|import)\s*\(\s*['\"]([^'\"]+)['\"]\s*\)")

    def _is_code(code_line: str, offset: int, pos: int, length: int) -> bool:
        seg = code_line[offset + pos:offset + pos + length]
        return bool(seg.strip())

    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "/*", "*")):
            continue
        offset = len(line) - len(line.lstrip())
        code_line = (
            code_lines[line_no - 1]
            if code_lines is not None and line_no - 1 < len(code_lines)
            else None
        )
        from_match = from_re.match(stripped)
        if from_match and (code_line is None or _is_code(code_line, offset, 0, from_match.start(1))):
            names: list[str] = []
            brace = re.search(r"\{([^}]*)\}", stripped)
            if brace:
                for item in (part.strip() for part in brace.group(1).split(",")):
                    if item:
                        names.append(item.split(" as ")[0].strip())
            imports.append(ParsedImport(
                module=from_match.group(1),
                names=names,
                line=line_no,
                is_type_checking=bool(re.match(r"^(?:import|export)\s+type\b", stripped)),
            ))
            continue
        side_match = side_effect_re.match(stripped)
        if side_match and (code_line is None or _is_code(code_line, offset, 0, side_match.start(1))):
            imports.append(ParsedImport(module=side_match.group(1), names=[], line=line_no))
            continue
        for req in require_re.finditer(stripped):
            if code_line is not None and not _is_code(code_line, offset, req.start(), req.end() - req.start()):
                continue
            imports.append(ParsedImport(module=req.group(1), names=[], line=line_no))
    return imports


def _find_ts_type_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    for i in range(start_idx, len(lines)):
        line = lines[i]
        semicolon_at_top = False
        for ch in line:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth = max(0, depth - 1)
            elif ch == ";" and depth == 0:
                semicolon_at_top = True
        if depth <= 0 and semicolon_at_top:
            return i + 1
        if depth <= 0 and i > start_idx and i + 1 < len(lines):
            nxt = lines[i + 1].lstrip()
            if re.match(
                r"^(?:export|import|const|let|var|function|class|interface|type|enum|namespace|declare)\b",
                nxt,
            ):
                return i + 1
    return _find_block_end(lines, start_idx, "typescript")


def _parse_typescript(file_path: str, source: str, language: str) -> ParsedFile:
    result = ParsedFile(path=file_path, language=language)
    result.loc = source.count("\n")
    lines = source.splitlines()
    clean_lines = _aligned_clean_lines(source, language, lines)

    classes_by_name: dict[str, ParsedClass] = {}
    class_ranges: list[tuple[int, int, str]] = []
    for i, line in enumerate(clean_lines):
        type_match = _TS_TYPE_RE.match(line)
        if type_match:
            name = type_match.group(1)
            end = _find_ts_type_end(clean_lines, i)
            cls = ParsedClass(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_ts_doc(lines, i),
                bases=[],
                methods=[],
                qualname=name,
                exported=bool(re.match(r"^\s*export\b", line)),
            )
            result.classes.append(cls)
            classes_by_name[name] = cls
            continue
        class_match = _TS_CLASS_RE.match(line)
        if not class_match:
            continue
        name = class_match.group(1)
        end = _find_block_end(clean_lines, i, "typescript")
        bases = [class_match.group(2)] if class_match.group(2) else []
        cls = ParsedClass(
            name=name,
            file_path=file_path,
            line_start=i + 1,
            line_end=end,
            docstring=_collect_ts_doc(lines, i),
            bases=bases,
            methods=[],
            qualname=name,
            exported=bool(re.match(r"^\s*export\b", line)),
        )
        result.classes.append(cls)
        classes_by_name[name] = cls
        class_ranges.append((i + 1, end, name))

    for i, line in enumerate(clean_lines):
        line_no = i + 1
        enclosing = next(
            (name for start, end, name in class_ranges if start <= line_no <= end), None
        )
        if enclosing is not None:
            for method_match in _line_matches(line, _TS_METHOD_RE):
                name = method_match.group(1)
                if name not in _TS_KEYWORDS and name != enclosing:
                    end = _find_block_end(clean_lines, i, "typescript")
                    body = "\n".join(clean_lines[i:end])
                    cls = classes_by_name[enclosing]
                    if name not in cls.methods:
                        cls.methods.append(name)
                    result.functions.append(ParsedFunction(
                        name=name,
                        file_path=file_path,
                        line_start=line_no,
                        line_end=end,
                        docstring=_collect_ts_doc(lines, i),
                        complexity=_estimate_complexity(body, "typescript"),
                        calls=_extract_range_calls(clean_lines, i, end, "typescript", name),
                        qualname=f"{enclosing}.{name}",
                        exported=cls.exported,
                    ))
            continue

        func_matches = _line_matches(line, _TS_FUNC_RE)
        seen_starts = {m.start() for m in func_matches}
        func_matches += [
            m for m in _line_matches(line, _TS_ARROW_RE) if m.start() not in seen_starts
        ]
        for func_match in func_matches:
            name = func_match.group(1)
            end = _find_block_end(clean_lines, i, "typescript")
            body = "\n".join(clean_lines[i:end])
            result.functions.append(ParsedFunction(
                name=name,
                file_path=file_path,
                line_start=line_no,
                line_end=end,
                docstring=_collect_ts_doc(lines, i),
                complexity=_estimate_complexity(body, "typescript"),
                calls=_extract_range_calls(clean_lines, i, end, "typescript", name),
                qualname=name,
                exported=bool(re.match(r"^\s*export\b", line)),
            ))

    result.imports = _parse_ts_imports(
        _aligned_import_lines(source, language, lines),
        _aligned_clean_lines(source, language, lines),
    )
    refs: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "*", "/*")):
            continue
        default_match = re.match(
            r"^export\s+default\s+([A-Za-z_$][\w$]*)\s*;?$", stripped
        )
        if default_match:
            refs.add(default_match.group(1))
        for match in re.finditer(
            r"(?<![=!<>])=(?!=)\s*([A-Za-z_$][\w$]*)\s*(?:;|$)", line
        ):
            refs.add(match.group(1))
    result.references = sorted(refs)
    return result


_GO_KEYWORDS = {
    "if", "else", "for", "range", "switch", "select", "case", "default", "return",
    "defer", "go", "func", "var", "const", "type", "struct", "interface", "map",
    "chan", "package", "import", "break", "continue", "fallthrough", "goto", "true",
    "false", "nil", "append", "make", "len", "cap", "new", "panic", "recover",
    "print", "println", "string", "int", "int32", "int64", "uint", "byte", "rune",
    "error", "any", "bool", "float32", "float64",
}
_CPP_KEYWORDS = {
    "if", "else", "for", "while", "switch", "case", "catch", "try", "return",
    "break", "continue", "throw", "new", "delete", "sizeof", "alignof", "decltype",
    "static_cast", "dynamic_cast", "const_cast", "reinterpret_cast", "typeof",
    "namespace", "class", "struct", "union", "enum", "typedef", "using", "template",
    "public", "private", "protected", "virtual", "override", "final", "const",
    "static", "inline", "extern", "volatile", "mutable", "noexcept", "constexpr",
    "nullptr", "true", "false", "this", "operator", "requires", "concept",
}

_GO_FUNC_RE = re.compile(
    r"^\s*func\s+(?:\(\s*(?:\w+\s+)?\*?([A-Za-z_]\w*)\s*\)\s*)?"
    r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*\("
)
_GO_TYPE_RE = re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(struct|interface)\b")
_GO_IMPORT_BLOCK_RE = re.compile(r"^\s*import\s*\(\s*$")
_GO_IMPORT_SPEC_RE = re.compile(r'^(?:([._A-Za-z]\w*)\s+)?["`]([^"`]+)["`]')
_GO_IMPORT_SINGLE_RE = re.compile(
    r'^\s*import\s+(?:(?:[._A-Za-z]\w*)\s+)?["`]([^"`]+)["`]'
)

_CPP_CLASS_RE = re.compile(
    r"^\s*(?:template\s*<[^>]*>\s*)?(?:typedef\s+)?(class|struct|union)\s+"
    r"(?:[A-Za-z_]\w*\s+)?([A-Za-z_]\w*)\s*(?:final\s*)?"
    r"(?::\s*([^{]+?))?\s*\{"
)
_CPP_ENUM_RE = re.compile(
    r"^\s*(?:template\s*<[^>]*>\s*)?enum(?:\s+class)?\s+([A-Za-z_]\w*)\s*(?::[^{]+)?\{"
)
_CPP_FUNC_RE = re.compile(
    r"(?m)(?:^[ \t]*|[;{}][ \t]*)(?!(?:if|else|for|while|switch|catch|return|case|do|throw|delete|new|"
    r"namespace|class|struct|union|enum|typedef|using|template|static_assert|requires)\b)"
    r"[^;{}\n]*?(?<![A-Za-z0-9_:])([~A-Za-z_]\w*(?:::\w+)*)\s*\([^;{}]*\)\s*"
    r"(?:(?:const|volatile|noexcept|override|final|mutable)\s*)*"
    r"(?::\s*[^{;]*)?(?:->\s*[^{;]+)?\s*\{"
)
_CPP_DECL_RE = re.compile(
    r"(?:^[ \t]*|[;{}][ \t]*)(?!(?:if|else|for|while|switch|catch|return|case|do|throw|delete|new|"
    r"namespace|class|struct|union|enum|typedef|using|static_assert|requires)\b)"
    r"[^;{}\n]*?(?<![A-Za-z0-9_:])([~A-Za-z_]\w*(?:::\w+)*)\s*\([^;{}]*\)\s*"
    r"(?:(?:const|volatile|noexcept|override|final|mutable)\s*)*"
    r"(?:(?::\s*[^;=]*)?(?:->\s*[^;=]+)?\s*(?:=\s*(?:default|delete|0)\s*)?(?=;))"
)
_CPP_INCLUDE_RE = re.compile(r'^\s*#\s*include\s*(["<])([^">]+)[">]')


_REGEX_PREV_KEYWORDS = {
    "return", "typeof", "case", "delete", "void", "in", "instanceof",
    "new", "throw", "yield", "await", "else", "do",
}


def _regex_can_start(source: str, i: int) -> bool:
    """Heuristic: can the ``/`` at ``i`` start a JS/TS regex literal?"""
    j = i - 1
    while j >= 0 and source[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    prev = source[j]
    if prev.isalpha() or prev == "_":
        k = j
        while k >= 0 and (source[k].isalnum() or source[k] in "_$"):
            k -= 1
        return source[k + 1:j + 1] in _REGEX_PREV_KEYWORDS
    if prev == "}":
        # `}` closing a block at line end can precede a regex statement;
        # `}` closing an object literal mid-line is division context.
        return "\n" in source[j + 1:i]
    if prev.isdigit() or prev in "_$)]'\"`":
        return False
    return True


def _scan_mask(source: str, language: str, blank_strings: bool) -> str:
    """Mask comments (always) and optionally string/template contents.

    Frame stack handles JS/TS template literals: text is masked (in full
    mode) but code inside ``${...}`` is scanned as code, including nested
    templates. Kotlin block comments nest; other languages do not.
    Newlines and offsets are preserved.
    """
    out = list(source)
    i = 0
    n = len(source)
    is_ts = language in {"typescript", "javascript"}
    is_rust = language == "rust"
    nested_comments = language in {"kotlin", "rust"}
    quotes = {'"'}
    if language in {"typescript", "javascript", "go"}:
        quotes |= {"'", "`"}
    elif language in {"c", "cpp", "java", "kotlin", "csharp"}:
        quotes |= {"'"}
    # frames: ["code", brace_depth, is_template_expr] | ["template"]
    stack: list[list] = [["code", 0, False]]
    state: str | None = None
    block_depth = 0
    regex_in_class = False

    def _blank(idx: int) -> None:
        if blank_strings and idx < n and source[idx] != "\n":
            out[idx] = " "

    while i < n:
        ch = source[i]
        frame = stack[-1]
        if frame[0] == "template":
            if ch == "\\" and i + 1 < n:
                _blank(i)
                _blank(i + 1)
                i += 2
                continue
            if ch == "`":
                _blank(i)
                stack.pop()
                i += 1
                continue
            if ch == "$" and i + 1 < n and source[i + 1] == "{":
                # Blank the `${` delimiter in masked output so its `{` is
                # not counted as a code block brace by `_find_block_end`.
                _blank(i)
                _blank(i + 1)
                stack.append(["code", 0, True])
                i += 2
                continue
            _blank(i)
            i += 1
            continue
        # code frame
        if state == "block":
            if nested_comments and source[i:i + 2] == "/*":
                out[i] = out[i + 1] = " "
                block_depth += 1
                i += 2
                continue
            if ch == "*" and i + 1 < n and source[i + 1] == "/":
                out[i] = out[i + 1] = " "
                i += 2
                block_depth -= 1
                if block_depth <= 0:
                    state = None
                continue
            if ch != "\n":
                out[i] = " "
            i += 1
            continue
        if state == "regex":
            if ch == "\\" and i + 1 < n:
                _blank(i)
                _blank(i + 1)
                i += 2
                continue
            if ch == "\n":
                state = None
                i += 1
                continue
            if ch == "[":
                regex_in_class = True
            elif ch == "]":
                regex_in_class = False
            elif ch == "/" and not regex_in_class:
                _blank(i)
                state = None
                i += 1
                continue
            _blank(i)
            i += 1
            continue
        if state in quotes:
            if ch == "\\" and i + 1 < n:
                _blank(i)
                _blank(i + 1)
                i += 2
                continue
            _blank(i)
            if ch == state:
                state = None
            i += 1
            continue
        # C# verbatim strings @"..." ("" escapes a quote; backslash is literal)
        if language == "csharp":
            vlen = 0
            if source.startswith('$@"', i) or source.startswith('@$"', i):
                vlen = 3
            elif source.startswith('@"', i):
                vlen = 2
            if vlen:
                for k in range(i, min(n, i + vlen)):
                    _blank(k)
                i += vlen
                while i < n:
                    if source[i] == '"':
                        if i + 1 < n and source[i + 1] == '"':
                            _blank(i)
                            _blank(i + 1)
                            i += 2
                            continue
                        _blank(i)
                        i += 1
                        break
                    _blank(i)
                    i += 1
                continue
        # Kotlin/Java raw triple-quoted strings ("""...""")
        if language in {"kotlin", "java"} and source.startswith('"""', i):
            _blank(i)
            _blank(i + 1)
            _blank(i + 2)
            i += 3
            while i < n:
                if source.startswith('"""', i):
                    _blank(i)
                    _blank(i + 1)
                    _blank(i + 2)
                    i += 3
                    break
                _blank(i)
                i += 1
            continue
        # Rust raw strings: r#"..."#, br#"..."#
        if (
            is_rust
            and (i == 0 or not (source[i - 1].isalnum() or source[i - 1] == "_"))
            and (ch == "r" or (ch == "b" and i + 1 < n and source[i + 1] == "r"))
        ):
            j = i + (2 if ch == "b" else 1)
            k = j
            while k < n and source[k] == "#":
                k += 1
            if k < n and source[k] == '"':
                marker = '"' + "#" * (k - j)
                close = source.find(marker, k + 1)
                stop = n if close == -1 else close + len(marker)
                for x in range(i, stop):
                    _blank(x)
                i = stop
                continue
        # C++ raw strings: R"delim(...)delim"
        if language in {"c", "cpp"} and ch == "R" and i + 1 < n and source[i + 1] == '"':
            paren = source.find("(", i + 2)
            if paren != -1 and paren - (i + 2) <= 16 and "\n" not in source[i + 2:paren]:
                delim = source[i + 2:paren]
                marker = ")" + delim + '"'
                close = source.find(marker, paren + 1)
                stop = n if close == -1 else close + len(marker)
                for x in range(i, stop):
                    _blank(x)
                i = stop
                continue
        # C++ digit separators: 1'000 is not a char literal
        if (
            language in {"c", "cpp"}
            and ch == "'"
            and i > 0
            and i + 1 < n
            and source[i - 1].isalnum()
            and source[i + 1].isalnum()
        ):
            i += 1
            continue
        # TS/JSX apostrophe inside text ("it's") is not a string opener
        if (
            is_ts
            and ch == "'"
            and i > 0
            and i + 1 < n
            and source[i - 1].isalnum()
            and source[i + 1].isalnum()
        ):
            i += 1
            continue
        if ch == "{":
            if frame[2]:
                frame[1] += 1
            i += 1
            continue
        if ch == "}":
            if frame[2] and frame[1] == 0:
                stack.pop()
                _blank(i)
                i += 1
                continue
            if frame[2]:
                frame[1] -= 1
            i += 1
            continue
        if is_ts and ch == "`":
            _blank(i)
            stack.append(["template"])
            i += 1
            continue
        if (
            is_ts
            and ch == "/"
            and i + 1 < n
            and source[i + 1] not in "/*"
            and _regex_can_start(source, i)
        ):
            _blank(i)
            regex_in_class = False
            state = "regex"
            i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            while i < n and source[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            out[i] = out[i + 1] = " "
            i += 2
            state = "block"
            block_depth = 1
            continue
        if ch in quotes:
            _blank(i)
            state = ch
            i += 1
            continue
        i += 1
    return "".join(out)


def _mask_source(source: str, language: str) -> str:
    """Blank out comments/strings while preserving newlines and line offsets."""
    return _scan_mask(source, language, blank_strings=True)


def _mask_comments_only(source: str, language: str) -> str:
    """Blank comments only, preserving string contents and line offsets.

    Used for import parsing: module specifiers are string literals that
    full masking would erase, but commented-out imports must not count.
    """
    return _scan_mask(source, language, blank_strings=False)


def _aligned_clean_lines(source: str, language: str, original_lines: list[str]) -> list[str]:
    """Comment/string-masked lines aligned 1:1 with ``original_lines``."""
    clean = _mask_source(source, language).splitlines()
    if len(clean) < len(original_lines):
        clean.extend([""] * (len(original_lines) - len(clean)))
    return clean[: len(original_lines)]


def _aligned_comment_lines(source: str, language: str, original_lines: list[str]) -> list[str]:
    """Comment-masked lines (strings preserved) aligned with ``original_lines``."""
    clean = _mask_comments_only(source, language).splitlines()
    if len(clean) < len(original_lines):
        clean.extend([""] * (len(original_lines) - len(clean)))
    return clean[: len(original_lines)]


def _aligned_import_lines(source: str, language: str, original_lines: list[str]) -> list[str]:
    """Lines for import parsing: comment-masked, minus string interiors.

    A line that is entirely inside a multi-line string (template literal,
    text block, raw string) is fully masked in the full-mask version, so
    blank it here too — import-looking text inside strings is not an import.
    """
    comment_lines = _aligned_comment_lines(source, language, original_lines)
    full_lines = _aligned_clean_lines(source, language, original_lines)
    out: list[str] = []
    prev_full = ""
    for cl, fl in zip(comment_lines, full_lines):
        # Pure-string lines right after `import (` are Go import specs,
        # not string interiors: keep them.
        is_go_import_spec = language == "go" and prev_full.rstrip().endswith("(")
        if cl.strip() and not fl.strip() and not is_go_import_spec:
            out.append(" " * len(cl))
        else:
            out.append(cl)
        if fl.strip():
            prev_full = fl
    return out


def _match_after_open_brace(line: str, pattern: re.Pattern) -> Any:
    """Match a line-anchored declaration regex after an inline ``{``.

    Handles one-liners such as ``class H { void Run() {} }`` where the
    method does not start at the beginning of the line.
    """
    idx = line.find("{")
    if idx < 0:
        return None
    return pattern.match(line[idx + 1:])


def _line_matches(line: str, pattern: re.Pattern) -> list[Any]:
    """All matches of a line-anchored pattern at segment boundaries.

    Boundaries are line start and the position after each ``{``, ``}``
    or ``;`` — this finds multiple inline declarations on one line such
    as ``class H { void A() {} void B() {} }``.
    """
    starts = [0] + [i + 1 for i, ch in enumerate(line) if ch in "{};"]
    out: list[Any] = []
    seen: set[int] = set()
    for start in starts:
        match = pattern.match(line[start:])
        if match and (start + match.start()) not in seen:
            seen.add(start + match.start())
            out.append(match)
    return out


def _collect_line_doc(lines: list[str], start_idx: int) -> str:
    doc: list[str] = []
    i = start_idx - 1
    while i >= 0:
        stripped = lines[i].strip()
        if stripped.startswith("//"):
            doc.append(stripped[2:].lstrip("/").strip())
            i -= 1
        elif not stripped:
            break
        else:
            break
    return "\n".join(reversed(doc))


def _parse_go_imports(lines: list[str]) -> list[ParsedImport]:
    imports: list[ParsedImport] = []
    i = 0
    while i < len(lines):
        line_no = i + 1
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("//"):
            i += 1
            continue
        if _GO_IMPORT_BLOCK_RE.match(line):
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(")"):
                spec = lines[i].strip()
                if spec and not spec.startswith("//"):
                    match = _GO_IMPORT_SPEC_RE.match(spec)
                    if match:
                        alias, path = match.group(1), match.group(2)
                        imports.append(ParsedImport(
                            module=path,
                            names=[alias] if alias and alias not in {"_", "."} else [],
                            line=i + 1,
                            is_relative=path.startswith("."),
                        ))
                i += 1
            i += 1
            continue
        single = _GO_IMPORT_SINGLE_RE.match(line)
        if single:
            path = single.group(1)
            imports.append(ParsedImport(
                module=path, names=[], line=line_no, is_relative=path.startswith(".")
            ))
        i += 1
    return imports


def _parse_go(file_path: str, source: str) -> ParsedFile:
    result = ParsedFile(path=file_path, language="go")
    result.loc = source.count("\n")
    lines = source.splitlines()
    clean_lines = _mask_source(source, "go").splitlines()

    module_doc: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("//"):
            module_doc.append(stripped[2:].strip())
        elif not stripped:
            continue
        else:
            break
    result.docstring = "\n".join(module_doc)

    classes_by_name: dict[str, ParsedClass] = {}
    class_ranges: list[tuple[int, int, str]] = []
    i = 0
    in_type_group = False
    while i < len(clean_lines):
        line = clean_lines[i]
        if _GO_IMPORT_BLOCK_RE.match(line) or _GO_IMPORT_SINGLE_RE.match(line):
            i += 1
            continue
        if in_type_group:
            if line.strip().startswith(")"):
                in_type_group = False
                i += 1
                continue
            type_match = re.match(r"^\s*([A-Za-z_]\w*)\s+(struct|interface)\b", line)
            if type_match:
                name = type_match.group(1)
                end = _find_block_end(clean_lines, i, "go")
                cls = ParsedClass(
                    name=name,
                    file_path=file_path,
                    line_start=i + 1,
                    line_end=end,
                    docstring=_collect_line_doc(lines, i),
                    methods=[],
                    qualname=name,
                )
                result.classes.append(cls)
                classes_by_name[name] = cls
                class_ranges.append((i + 1, end, name))
            i += 1
            continue
        if re.match(r"^\s*type\s*\(\s*$", line):
            in_type_group = True
            i += 1
            continue
        type_match = _GO_TYPE_RE.match(line)
        if type_match:
            name = type_match.group(1)
            end = _find_block_end(clean_lines, i, "go")
            cls = ParsedClass(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_line_doc(lines, i),
                methods=[],
                qualname=name,
            )
            result.classes.append(cls)
            classes_by_name[name] = cls
            class_ranges.append((i + 1, end, name))
            i += 1
            continue
        func_match = _GO_FUNC_RE.match(line)
        if func_match:
            receiver, name = func_match.group(1), func_match.group(2)
            end = _find_block_end(clean_lines, i, "go")
            qualname = f"{receiver}.{name}" if receiver else name
            body = "\n".join(clean_lines[i:end])
            result.functions.append(ParsedFunction(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_line_doc(lines, i),
                complexity=_estimate_complexity(body, "go"),
                calls=_extract_range_calls(clean_lines, i, end, "go", name),
                qualname=qualname,
                exported=bool(name[:1].isupper()),
            ))
        i += 1

    for func in result.functions:
        if "." not in func.qualname:
            continue
        receiver = func.qualname.split(".", 1)[0]
        cls = classes_by_name.get(receiver)
        if cls is not None and func.name not in cls.methods:
            cls.methods.append(func.name)

    result.imports = _parse_go_imports(_aligned_import_lines(source, "go", lines))
    return result


def _parse_cpp_includes(lines: list[str]) -> list[ParsedImport]:
    imports: list[ParsedImport] = []
    for line_no, line in enumerate(lines, 1):
        match = _CPP_INCLUDE_RE.match(line)
        if not match:
            continue
        delimiter, path = match.group(1), match.group(2).strip()
        imports.append(ParsedImport(
            module=path,
            names=[],
            line=line_no,
            is_relative=delimiter == '"',
        ))
    return imports


def _parse_cpp(file_path: str, source: str, language: str) -> ParsedFile:
    result = ParsedFile(path=file_path, language=language)
    result.loc = source.count("\n")
    lines = source.splitlines()
    masked = _mask_source(source, language)
    clean_lines = masked.splitlines()

    module_doc: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("//"):
            module_doc.append(stripped[2:].lstrip("/").strip())
        elif stripped.startswith("/*") or stripped.startswith("*"):
            continue
        elif not stripped:
            continue
        else:
            break
    result.docstring = "\n".join(module_doc)

    classes_by_name: dict[str, ParsedClass] = {}
    class_ranges: list[tuple[int, int, str]] = []
    for i, line in enumerate(clean_lines):
        class_match = _CPP_CLASS_RE.match(line)
        if class_match:
            name = class_match.group(2)
            end = _find_block_end(clean_lines, i, "cpp")
            bases: list[str] = []
            if class_match.group(3):
                for part in class_match.group(3).split(","):
                    cleaned = re.sub(
                        r"\b(?:public|private|protected|virtual)\b", "", part
                    ).strip()
                    if cleaned:
                        bases.append(cleaned.split("<", 1)[0].strip())
            cls = ParsedClass(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_line_doc(lines, i) or _collect_ts_doc(lines, i),
                bases=bases,
                methods=[],
                qualname=name,
            )
            result.classes.append(cls)
            classes_by_name[name] = cls
            class_ranges.append((i + 1, end, name))
            continue
        enum_match = _CPP_ENUM_RE.match(line)
        if enum_match:
            name = enum_match.group(1)
            end = _find_block_end(clean_lines, i, "cpp")
            cls = ParsedClass(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_line_doc(lines, i) or _collect_ts_doc(lines, i),
                bases=[],
                methods=[],
                qualname=name,
            )
            result.classes.append(cls)
            classes_by_name[name] = cls
            class_ranges.append((i + 1, end, name))

    for match in _CPP_FUNC_RE.finditer(masked):
        full_name = match.group(1)
        start_line = masked.count("\n", 0, match.start(1)) + 1
        name = full_name.split("::")[-1]
        if name in _CPP_KEYWORDS:
            continue
        enclosing = next(
            (
                cls_name for s, e, cls_name in class_ranges
                if s <= start_line <= e
            ),
            None,
        )
        if full_name.isupper() and not enclosing:
            continue
        end = _find_block_end(clean_lines, start_line - 1, "cpp")
        qualname = full_name
        if enclosing and "::" not in full_name:
            qualname = f"{enclosing}::{full_name}"
        body = "\n".join(clean_lines[start_line - 1:end])
        result.functions.append(ParsedFunction(
            name=name,
            file_path=file_path,
            line_start=start_line,
            line_end=end,
            docstring=_collect_line_doc(lines, start_line - 1) or _collect_ts_doc(lines, start_line - 1),
            complexity=_estimate_complexity(body, "cpp"),
            calls=_extract_range_calls(clean_lines, start_line - 1, end, "cpp", name),
            qualname=qualname,
        ))

    # Header-style declarations without a body (`int f();`,
    # `virtual void g() = 0;`). Guard against call statements masquerading
    # as declarations: require an enclosing class, a type-ish prefix
    # before the name, or a qualified ``Class::name``.
    defined_qualnames = {fn.qualname for fn in result.functions}
    for idx, line in enumerate(clean_lines):
        for decl in _CPP_DECL_RE.finditer(line):
            full_name = decl.group(1)
            if full_name.isupper():
                continue
            name = full_name.split("::")[-1]
            if name in _CPP_KEYWORDS:
                continue
            arg_match = re.search(r"\(([^;{}]*)\)", decl.group(0))
            arg_text = arg_match.group(1).strip() if arg_match else ""
            if arg_text and (
                arg_text[0].isdigit()
                or arg_text[0] in "\"'"
                or (arg_text[0] == "-" and arg_text[1:2].isdigit())
            ):
                continue  # variable direct-initialization: `int x(5);`
            # Strings are blanked in clean_lines; re-check the original
            # line (offsets align) for `std::string s("hi");` shapes.
            orig_seg = lines[idx][decl.start():decl.end()]
            orig_arg_match = re.search(r"\(([^;{}]*)\)", orig_seg)
            orig_arg = orig_arg_match.group(1).strip() if orig_arg_match else ""
            if orig_arg and (
                orig_arg[0].isdigit()
                or orig_arg[0] in "\"'"
                or (orig_arg[0] == "-" and orig_arg[1:2].isdigit())
            ):
                continue
            # Evaluate only the segment after the last boundary: a call
            # like `{ return declared(); }` must not inherit the type
            # prefix of the enclosing definition on the same line.
            seg_start = max(
                line.rfind("{", 0, decl.start(1)),
                line.rfind("}", 0, decl.start(1)),
                line.rfind(";", 0, decl.start(1)),
            )
            prefix = line[seg_start + 1: decl.start(1)]
            seg_tokens = re.findall(r"[A-Za-z_]\w*", prefix)
            if seg_tokens and seg_tokens[0] in {
                "return", "if", "for", "while", "switch", "case", "throw",
                "delete", "new", "co_await", "co_return", "co_yield",
            }:
                continue
            if "=" in prefix or prefix.rstrip().endswith(".") or "->" in prefix:
                continue
            enclosing = next(
                (cls_name for s, e, cls_name in class_ranges if s <= idx + 1 <= e),
                None,
            )
            has_type_prefix = bool(seg_tokens)
            if not has_type_prefix and "::" not in full_name:
                continue
            qualname = full_name
            if enclosing and "::" not in full_name:
                qualname = f"{enclosing}::{full_name}"
            if qualname in defined_qualnames:
                continue
            defined_qualnames.add(qualname)
            result.functions.append(ParsedFunction(
                name=name,
                file_path=file_path,
                line_start=idx + 1,
                line_end=idx + 1,
                docstring=_collect_line_doc(lines, idx) or _collect_ts_doc(lines, idx),
                complexity=0.0,
                calls=[],
                qualname=qualname,
            ))

    for func in result.functions:
        if "::" not in func.qualname:
            continue
        parts = func.qualname.split("::")
        cls_name = parts[-2]
        cls = classes_by_name.get(cls_name)
        if cls is not None and func.name not in cls.methods:
            cls.methods.append(func.name)

    result.imports = _parse_cpp_includes(_aligned_import_lines(source, language, lines))
    return result


_JAVA_KEYWORDS = {
    "if", "else", "for", "while", "do", "switch", "case", "try", "catch", "finally",
    "return", "throw", "new", "super", "this", "synchronized", "assert", "instanceof",
    "class", "interface", "enum", "record", "extends", "implements", "package", "import",
    "public", "private", "protected", "static", "final", "abstract", "native", "default",
    "void", "boolean", "byte", "short", "int", "long", "float", "double", "char",
    "true", "false", "null",
}
_KT_KEYWORDS = {
    "if", "else", "for", "while", "do", "when", "try", "catch", "finally", "return",
    "throw", "new", "this", "super", "is", "in", "as", "fun", "val", "var", "class",
    "interface", "object", "package", "import", "public", "private", "protected",
    "internal", "open", "abstract", "final", "override", "suspend", "inline", "infix",
    "operator", "tailrec", "external", "const", "data", "sealed", "enum", "inner",
    "companion", "true", "false", "null", "it",
}
_CS_KEYWORDS = {
    "if", "else", "for", "foreach", "while", "do", "switch", "case", "try", "catch",
    "finally", "return", "throw", "new", "this", "base", "using", "namespace", "class",
    "struct", "interface", "enum", "record", "public", "private", "protected", "internal",
    "static", "readonly", "const", "virtual", "override", "abstract", "sealed", "async",
    "await", "in", "out", "ref", "is", "as", "typeof", "sizeof", "nameof", "true",
    "false", "null", "var", "void", "string", "int", "long", "bool", "double", "float",
}

_JAVA_CLASS_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|abstract|final|static|sealed|non-sealed|strictfp)\s+)*"
    r"(class|interface|enum|record)\s+([A-Za-z_$][\w$]*)(?:<[^>]*>)?"
    r"(?:\s+extends\s+([^{;]+?))?(?:\s+implements\s+([^{;]+?))?\s*\{"
)
_JAVA_FUNC_RE = re.compile(
    r"^\s*(?:@[\w.]+(?:\([^)]*\))?\s+)*"
    r"(?:(?:public|private|protected|static|final|abstract|synchronized|native|"
    r"default|strictfp)\s+)*(?:<[^>]+>\s*)?"
    r"(?:(?:[A-Za-z_$][\w$<>\[\],.?]*)\s+)?"
    r"([A-Za-z_$][\w$]*)\s*\([^;{}]*\)\s*(?:throws\s+[^{;]+?)?\{"
)
_KT_CLASS_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|open|abstract|sealed|data|inner|"
    r"value|annotation|inline|expect|actual|enum|companion)\s+)*"
    r"(class|interface|object)\s+([A-Za-z_]\w*)(?:<[^>]*>)?(?:\([^)]*\))?"
    r"(?:\s*:\s*([^{]+?))?\s*\{"
)
_KT_FUN_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|open|abstract|final|override|"
    r"suspend|inline|infix|operator|tailrec|external|expect|actual|const)\s+)*"
    r"(?:<[^>]+>\s*)?fun\s+(?:<[^>]*>\s*)?"
    r"(?:([A-Za-z_]\w*)\.)?([A-Za-z_]\w*)\s*\("
)
_CS_CLASS_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|abstract|sealed|partial|"
    r"readonly|ref|unsafe|new)\s+)*(class|struct|interface|enum|record)\s+"
    r"([A-Za-z_]\w*)(?:<[^>]*>)?(?:\([^)]*\))?(?:\s*:\s*([^{]+?))?\s*\{"
)
_CS_FUNC_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|virtual|override|abstract|"
    r"sealed|async|extern|unsafe|new|partial|readonly|ref)\s+)*"
    r"(?:(?:[A-Za-z_][\w<>\[\],.?]*)\s+)?"
    r"([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\([^;{}]*\)\s*(?:where\s+[^{]+?)?\{"
)


def _split_supertypes(text: str | None) -> list[str]:
    if not text:
        return []
    bases: list[str] = []
    for part in text.split(","):
        cleaned = re.sub(r"\([^)]*\)", "", part).strip()
        cleaned = cleaned.split("<", 1)[0].strip()
        cleaned = re.sub(r"^(?:public|private|protected|virtual|abstract|open|internal)\s+", "", cleaned)
        if cleaned and cleaned not in {"new", "extends", "implements", "by"}:
            bases.append(cleaned)
    return bases


def _parse_java_imports(lines: list[str]) -> list[ParsedImport]:
    imports: list[ParsedImport] = []
    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped.startswith("import "):
            continue
        match = re.match(r"import\s+(?:static\s+)?([A-Za-z_$][\w$.]*(?:\.\*)?)\s*;", stripped)
        if match:
            imports.append(ParsedImport(module=match.group(1), names=[], line=line_no))
    return imports


def _parse_kotlin_imports(lines: list[str]) -> list[ParsedImport]:
    imports: list[ParsedImport] = []
    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped.startswith("import "):
            continue
        match = re.match(r"import\s+([A-Za-z_][\w.]*(?:\.\*)?)(?:\s+as\s+\w+)?", stripped)
        if match:
            imports.append(ParsedImport(module=match.group(1), names=[], line=line_no))
    return imports


def _parse_cs_imports(lines: list[str]) -> list[ParsedImport]:
    imports: list[ParsedImport] = []
    pattern = re.compile(
        r"^\s*(?:global\s+)?using\s+(?!\()(?:static\s+)?"
        r"(?:([A-Za-z_]\w*)\s*=\s*)?([A-Za-z_][\w.]*)\s*;"
    )
    for line_no, line in enumerate(lines, 1):
        match = pattern.match(line)
        if match:
            alias, module = match.group(1), match.group(2)
            imports.append(ParsedImport(
                module=module,
                names=[alias] if alias else [],
                line=line_no,
            ))
    return imports


def _module_doc_c_like(lines: list[str]) -> str:
    doc: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("//"):
            doc.append(stripped[2:].lstrip("/").strip())
        elif stripped.startswith("/*") or stripped.startswith("*"):
            continue
        elif not stripped:
            continue
        else:
            break
    return "\n".join(doc)


def _parse_java(file_path: str, source: str) -> ParsedFile:
    result = ParsedFile(path=file_path, language="java")
    result.loc = source.count("\n")
    lines = source.splitlines()
    clean_lines = _mask_source(source, "java").splitlines()
    result.docstring = _module_doc_c_like(lines)

    classes_by_name: dict[str, ParsedClass] = {}
    class_ranges: list[tuple[int, int, str]] = []
    for i, line in enumerate(clean_lines):
        match = _JAVA_CLASS_RE.match(line)
        if not match:
            continue
        name = match.group(2)
        end = _find_block_end(clean_lines, i, "java")
        bases = _split_supertypes(match.group(3)) + _split_supertypes(match.group(4))
        cls = ParsedClass(
            name=name,
            file_path=file_path,
            line_start=i + 1,
            line_end=end,
            docstring=_collect_line_doc(lines, i) or _collect_ts_doc(lines, i),
            bases=bases,
            methods=[],
            qualname=name,
        )
        classes_by_name[name] = cls
        class_ranges.append((i + 1, end, name))
        result.classes.append(cls)

    for i, line in enumerate(clean_lines):
        enclosing = next(
            (name for start, end, name in class_ranges if start <= i + 1 <= end), None
        )
        if enclosing is None:
            continue
        for match in _line_matches(line, _JAVA_FUNC_RE):
            name = match.group(1)
            if name in _JAVA_KEYWORDS:
                continue
            end = _find_block_end(clean_lines, i, "java")
            body = "\n".join(clean_lines[i:end])
            result.functions.append(ParsedFunction(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_line_doc(lines, i) or _collect_ts_doc(lines, i),
                complexity=_estimate_complexity(body, "java"),
                calls=_extract_range_calls(clean_lines, i, end, "java", name),
                qualname=f"{enclosing}.{name}",
            ))
            cls = classes_by_name.get(enclosing)
            if cls is not None and name not in cls.methods:
                cls.methods.append(name)

    result.imports = _parse_java_imports(_aligned_import_lines(source, "java", lines))
    return result


def _parse_kotlin(file_path: str, source: str) -> ParsedFile:
    result = ParsedFile(path=file_path, language="kotlin")
    result.loc = source.count("\n")
    lines = source.splitlines()
    clean_lines = _mask_source(source, "kotlin").splitlines()
    result.docstring = _module_doc_c_like(lines)

    classes_by_name: dict[str, ParsedClass] = {}
    class_ranges: list[tuple[int, int, str]] = []
    for i, line in enumerate(clean_lines):
        match = _KT_CLASS_RE.match(line)
        if not match:
            continue
        name = match.group(2)
        end = _find_block_end(clean_lines, i, "kotlin")
        bases = _split_supertypes(match.group(3))
        cls = ParsedClass(
            name=name,
            file_path=file_path,
            line_start=i + 1,
            line_end=end,
            docstring=_collect_line_doc(lines, i) or _collect_ts_doc(lines, i),
            bases=bases,
            methods=[],
            qualname=name,
        )
        classes_by_name[name] = cls
        class_ranges.append((i + 1, end, name))
        result.classes.append(cls)

    for i, line in enumerate(clean_lines):
        for match in _line_matches(line, _KT_FUN_RE):
            receiver, name = match.group(1), match.group(2)
            if name in _KT_KEYWORDS:
                continue
            enclosing = next(
                (cls_name for start, end, cls_name in class_ranges if start <= i + 1 <= end),
                None,
            )
            if "{" in line:
                end = _find_block_end(clean_lines, i, "kotlin")
            elif re.search(r"\)\s*(?::\s*[^=]+)?=\s*", line):
                end = i + 1
            else:
                end = _find_block_end(clean_lines, i, "kotlin")
            if receiver:
                qualname = f"{receiver}.{name}"
            elif enclosing:
                qualname = f"{enclosing}.{name}"
            else:
                qualname = name
            body = "\n".join(clean_lines[i:end])
            result.functions.append(ParsedFunction(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_line_doc(lines, i) or _collect_ts_doc(lines, i),
                complexity=_estimate_complexity(body, "kotlin"),
                calls=_extract_range_calls(clean_lines, i, end, "kotlin", name),
                qualname=qualname,
            ))
            if enclosing and not receiver:
                cls = classes_by_name.get(enclosing)
                if cls is not None and name not in cls.methods:
                    cls.methods.append(name)

    result.imports = _parse_kotlin_imports(_aligned_import_lines(source, "kotlin", lines))
    return result


def _parse_csharp(file_path: str, source: str) -> ParsedFile:
    result = ParsedFile(path=file_path, language="csharp")
    result.loc = source.count("\n")
    lines = source.splitlines()
    clean_lines = _mask_source(source, "csharp").splitlines()
    result.docstring = _module_doc_c_like(lines)

    classes_by_name: dict[str, ParsedClass] = {}
    class_ranges: list[tuple[int, int, str]] = []
    for i, line in enumerate(clean_lines):
        match = _CS_CLASS_RE.match(line)
        if not match:
            continue
        name = match.group(2)
        end = _find_block_end(clean_lines, i, "csharp")
        base_text = match.group(3)
        if base_text:
            base_text = re.split(r"\bwhere\b", base_text)[0]
        cls = ParsedClass(
            name=name,
            file_path=file_path,
            line_start=i + 1,
            line_end=end,
            docstring=_collect_line_doc(lines, i) or _collect_ts_doc(lines, i),
            bases=_split_supertypes(base_text),
            methods=[],
            qualname=name,
        )
        classes_by_name[name] = cls
        class_ranges.append((i + 1, end, name))
        result.classes.append(cls)

    for i, line in enumerate(clean_lines):
        enclosing = next(
            (name for start, end, name in class_ranges if start <= i + 1 <= end), None
        )
        if enclosing is None:
            continue
        for match in _line_matches(line, _CS_FUNC_RE):
            name = match.group(1)
            if name in _CS_KEYWORDS:
                continue
            end = _find_block_end(clean_lines, i, "csharp")
            body = "\n".join(clean_lines[i:end])
            result.functions.append(ParsedFunction(
                name=name,
                file_path=file_path,
                line_start=i + 1,
                line_end=end,
                docstring=_collect_line_doc(lines, i) or _collect_ts_doc(lines, i),
                complexity=_estimate_complexity(body, "csharp"),
                calls=_extract_range_calls(clean_lines, i, end, "csharp", name),
                qualname=f"{enclosing}.{name}",
            ))
            cls = classes_by_name.get(enclosing)
            if cls is not None and name not in cls.methods:
                cls.methods.append(name)

    result.imports = _parse_cs_imports(_aligned_import_lines(source, "csharp", lines))
    return result


_DEFAULT_EXCLUDE_DIRS = frozenset({
    ".venv", "venv", "__pycache__", ".git", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", "node_modules", "target", "build", "dist", ".tox", ".nox",
    ".eggs", ".hypothesis", ".import_linter_cache", "site-packages",
    "__pypackages__", "htmlcov",
})


def is_skipped_dir(name: str, exclude_dirs: set[str] | frozenset[str] | None = None) -> bool:
    """Return True for virtualenvs, caches, build outputs, and other non-source dirs."""
    if exclude_dirs and name in exclude_dirs:
        return True
    if name in _DEFAULT_EXCLUDE_DIRS:
        return True
    if name.startswith(".venv") or name.startswith(("venv-", "venv_")):
        return True
    if name.startswith("venv") and name[4:].isdigit():
        return True
    if name.endswith(".egg-info"):
        return True
    return False


def _is_link_or_junction(path: str) -> bool:
    """True for symlinks and Windows junctions (``islink`` misses junctions)."""
    if os.path.islink(path):
        return True
    try:
        return Path(path).is_junction()
    except (OSError, RuntimeError):
        return False


def find_all_source_files(root_dir: str, exclude_dirs: set | None = None) -> list[str]:
    """Find all supported source files (Python, Rust, TS/JS) in a directory tree."""
    files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [
            d for d in dirnames
            if not is_skipped_dir(d, exclude_dirs)
            and not _is_link_or_junction(os.path.join(dirpath, d))
        ]
        for f in filenames:
            if not is_source_file(f):
                continue
            path = os.path.join(dirpath, f)
            if _is_link_or_junction(path):
                continue
            files.append(path)
    return sorted(files)


def find_all_py_files(root_dir: str, exclude_dirs: set | None = None) -> list[str]:
    """Find all Python files in a directory tree."""
    return [
        path for path in find_all_source_files(root_dir, exclude_dirs)
        if path.lower().endswith(".py")
    ]
