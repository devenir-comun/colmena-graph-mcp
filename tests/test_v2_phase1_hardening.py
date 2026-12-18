"""Phase-1 (v2 audit) regression tests: confirmed scannner/security bugs.

Each test pins a bug reproduced before the fix (see REVIEW.md). Keep the
reproduction inputs byte-identical to the probe cases.
"""

from pathlib import Path

import app.mcp_server_full as srv
from infra.code_intel.ast_parser import parse_file


def _names(parsed) -> list[str]:
    return [f.name for f in parsed.functions]


def test_rust_char_literal_double_quote_does_not_swallow_following_fn(tmp_path: Path):
    src = tmp_path / "a.rs"
    src.write_text(
        "pub fn first() {}\n"
        "const Q: char = '\"';\n"
        "pub fn second() { helper(); }\n"
        "fn helper() {}\n",
        encoding="utf-8",
    )
    assert _names(parse_file(str(src))) == ["first", "second", "helper"]


def test_rust_char_literals_and_lifetimes_coexist(tmp_path: Path):
    src = tmp_path / "a.rs"
    src.write_text(
        "const A: char = '\\'';\n"
        "const B: u8 = b'\"';\n"
        "const C: char = '\\n';\n"
        "fn takes<'static>(x: &'static str) -> &'static str { x }\n"
        "pub fn after() {}\n",
        encoding="utf-8",
    )
    names = _names(parse_file(str(src)))
    assert "after" in names
    assert "takes" in names


def test_go_raw_string_backslash_does_not_eat_closing_backtick(tmp_path: Path):
    src = tmp_path / "a.go"
    src.write_text(
        "package x\n"
        "var S = `a\\`\n"
        "func Second() { helper() }\n"
        "func helper() {}\n"
        "var T = `x`\n"
        "func Third() {}\n",
        encoding="utf-8",
    )
    assert _names(parse_file(str(src))) == ["Second", "helper", "Third"]


def test_tsx_jsx_apostrophes_do_not_swallow_following_code(tmp_path: Path):
    src = tmp_path / "a.tsx"
    src.write_text(
        "export function A() { return <p>users' favorites</p>; }\n"
        "export function B() { return <p>'cause I said</p>; }\n"
        "export function Second() { helper(); }\n"
        "const s = 'x';\n"
        "function helper() {}\n",
        encoding="utf-8",
    )
    names = _names(parse_file(str(src)))
    assert "Second" in names
    assert "helper" in names


def test_read_file_secret_policy_strips_ads_and_trailing_dot_space(
    monkeypatch, tmp_path: Path
):
    """Windows ADS (`name:$DATA`, `name:hidden`) and trailing dot/space must
    not evade the secret policy: Win32 opens the underlying denied file's
    stream even though the lexical basename differs."""
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("COLMENA_ALLOW_SECRET_FILES", raising=False)
    notes = tmp_path / "notes.txt"
    notes.write_text("ok\n", encoding="utf-8")
    for rel in (
        "cert.pem:$DATA",
        "cert.pem:$data",
        "cert.pem:hidden",
        "auth.json:hidden",
        ".npmrc:$DATA",
        "cert.pem ",
        "auth.json.",
        ".git/config",
        ".git./config",
        "sub/.git.:$DATA/config",
    ):
        assert srv._read_denied(str(notes), rel) is True, rel
    # Benign names still allowed, including a harmless named stream on a
    # benign file and the env template exception.
    assert srv._read_denied(str(notes), "notes.txt") is False
    assert srv._read_denied(str(notes), ".env.example") is False
