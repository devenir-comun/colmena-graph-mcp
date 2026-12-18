# E9 — Security red-team (validation v2)

Surfaces from Phase 1 (`REVIEW.md`), each exercised with a concrete PoC
attempt during the review. Regression tests: `tests/test_v2_phase1_hardening.py`
plus the pre-existing hardening suites. Host: Windows 11 (NT 10.0.26300),
Python 3.12/3.14 CI matrix in PR CI.

| Surface | PoC attempt | Result |
|---|---|---|
| Hostile git config (`core.fsmonitor`) | Prepared repo with `core.fsmonitor` pointing at a marker script; plain `git diff`/`git status` executed it; product diff paths (`select_tests`/`pr_risk_report` with `use_git_diff`, coverage-drift diffs) after fix did not. | **Confirmed → fixed** (`-c core.fsmonitor=false` on all product git calls). |
| git textconv / external diff drivers | Marker textconv driver via `.gitattributes` + config; plain `git diff` executed it (control), product invocations with `--no-ext-diff --no-textconv` did not. | Resisted (pre-existing mitigation verified). |
| Snapshot gzip bomb | 306 KB `.gz` expanding to 300 MiB; pre-fix `read_snapshot` decompressed unbounded into RAM before any size check. | **Confirmed → fixed** (streaming decompress with output cap; malformed shapes rejected; loader degrades to rebuild). |
| Snapshot poisoning (stale/malicious graph) | Hand-crafted snapshot dicts with non-object nodes / non-numeric module counts crashed `graph_from_snapshot` with raw `ValueError`. Semantically-valid false graphs require write access to the snapshot path + computable stat fingerprint — accepted trust boundary (operator-placed file), documented in REVIEW F11. | Structural crash **fixed**; semantic poisoning = accepted boundary. |
| `read_file` secret-policy bypass | NTFS ADS variants (`cert.pem:$DATA`, `auth.json:hidden`, `.npmrc:$DATA`) passed every basename/suffix check pre-fix while Win32 opens the underlying stream; trailing dot/space variants already caught via realpath candidate. | **Confirmed (checker level) → fixed** (per-part ADS/dot/space normalisation). Named-stream `open()` confirmed on host; explicit `:$DATA` not openable via Python here. |
| Symlink/junction escape | Indexer walk skips link/junction dirs and files; `_safe_path` realpath containment; `pack_context` re-checks. TOCTOU between check and open remains (accepted, local-first). | Resisted (residual TOCTOU noted). |
| Cypher guard injection (`--full`) | Probed against a real LadybugDB 0.15.3: multi-statement writes (DB *does* execute them when reached), `CALL {}` subqueries, `FOREACH`, comment-hidden keywords, keyword-in-literal tricks, backtick identifiers. String-escape divergence (`''` doubling) analysed: guard and engine segment code/string identically despite different escape rules. `REMOVE` passed the guard but is rejected by the engine; blocklisted anyway as defence in depth. | No bypass confirmed; `REMOVE` added to blocklist. |
| JSON-RPC runtime fuzzing | 32 MiB single frame buffered whole pre-fix; malformed JSON, unknown methods, batch arrays, notifications probed. | Frame-size DoS **confirmed → fixed** (16 MiB cap, drain + `-32700`, session recovers). |
| Scanner masking escapes (ghost symbols) | Comment/string/template/raw-string/JSX/Rust-char/Go-raw-string cases: three confirmed escapes (Rust `'"'`, Go raw-string backslash, TSX apostrophes). | **Confirmed → fixed** (Phase 1 F4–F6), regression-tested in E7 corpus. |

Residual accepted risks: TOCTOU on path checks; snapshot semantic
poisoning by a writer of the data dir (trust boundary); dev-only
benchmark scripts contain their own git invocations (operator-run
against operator-cloned repos, outside the product trust boundary).
