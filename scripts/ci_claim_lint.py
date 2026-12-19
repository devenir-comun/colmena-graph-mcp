"""Claim-lint (consolidation A5): headline numbers need evidence.

Scope (intentionally narrow): table rows in README.md that contain a
numeric claim must carry a claim label (`[measured`/`[pilot`/`[design`),
an N (or an explicit count like `N=10 repos` / `100 claims` / `408 files`),
and a link to raw JSON under docs/validation/. Long-form prose in
VALIDATION.md is excluded by design (it is the detailed record; the
README headline table is the claim surface that must stay auditable).

Usage: python scripts/ci_claim_lint.py
Exit 0 = clean, 1 = violations.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

ROW_RE = re.compile(r"^\|.*\d.*\|")
LABEL_RE = re.compile(r"\[(measured|pilot|design claim)\b")
N_RE = re.compile(r"N\s*[=≥>]\s*[\d,]+|\b\d+\s+(?:repos|claims|files|commits|mutants|languages|tools)\b")
JSON_RE = re.compile(r"docs/validation/[^\s)\]]+\.json|\]\([^)]*\.json\)")
SEP_RE = re.compile(r"^\|[\s:|-]+\|$")


def check() -> list[str]:
    violations: list[str] = []
    lines = README.read_text(encoding="utf-8", errors="strict").splitlines()
    # table context inheritance (validity envelope paragraph above its table)
    ctx_label = ctx_n = ctx_json = False
    for lineno, line in enumerate(lines, 1):
        if SEP_RE.match(line.strip()):
            continue
        if LABEL_RE.search(line):
            ctx_label = True
        if N_RE.search(line):
            ctx_n = True
        if JSON_RE.search(line):
            ctx_json = True
        if line.startswith("## ") and "Benchmarks" not in line and "Validity" not in line and "Known limits" not in line:
            ctx_label = ctx_n = ctx_json = False
        if not ROW_RE.match(line) or line.startswith("|---"):
            continue
        if "Parser" in line and "Call edges" in line:
            continue  # header row
        if not re.search(r"\d", line):
            continue
        if "[design claim]" in line:
            continue
        has_label = bool(LABEL_RE.search(line)) or ctx_label
        has_n = bool(N_RE.search(line)) or ctx_n
        has_json = bool(JSON_RE.search(line)) or ctx_json
        missing = []
        if not has_label:
            missing.append("label")
        if not has_n:
            missing.append("N")
        if not has_json:
            missing.append("raw-json-link")
        if missing:
            snippet = line.strip()[:140].encode("ascii", "backslashreplace").decode("ascii")
            violations.append(f"README.md:{lineno}: missing {','.join(missing)} :: {snippet}")
    return violations


def main() -> int:
    violations = check()
    if violations:
        print("claim-lint violations:")
        for v in violations:
            print("  " + v)
        return 1
    print("claim-lint OK: README headline numbers carry label, N and raw-JSON links")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
