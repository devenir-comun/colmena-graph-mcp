# Phase-1 Code Review — Validation Campaign v2

- **Date:** 2026-12-18 · **Branch:** `audit/v2-preregistration`
- **Base:** `02cc391` (v0.4.0) + v2 pre-registration `c3832f4`
- **Host:** Windows NT 10.0.26300, Python 3.14.4, Ryzen 9 5900X / 32 GiB,
  git 2.53.0.windows.3, real_ladybug 0.15.3 (dev extra, Cypher probes only)
- **Method:** this repo indexed with Colmena itself (dogfood: 107 files,
  1,124 nodes, 3,397 edges via `colmena stats/search/impact`), then direct
  source read of the priority surfaces, then throwaway PoC probes against
  the live code (scanner inputs in temp dirs, a real LadybugDB instance, a
  prepared hostile git repo, the stdio runtime over a pipe). Every
  CONFIRMED finding below was reproduced *before* its fix and has a
  regression test in `tests/test_v2_phase1_hardening.py` (unless noted).
- **Scope rule (pre-registration §0):** Phase 1 is bugfixes only. Findings
  that are design/heuristic limitations are recorded here and routed to
  the experiments that decide them (E1/E2/E9), not "improved" ad hoc.

## Confirmed findings (fixed in Phase 1)

| # | Severity | Surface | Finding | Fix commit |
|---|---|---|---|---|
| F1 | **High** | git helpers vs hostile repo | Repo-local `core.fsmonitor` config is executed by `git diff`/`git status` from a prepared repo (tarball-extracted `.git/config`), despite `--no-ext-diff --no-textconv`. Reached via `select_tests`/`pr_risk_report` (`use_git_diff`) and coverage-drift diffs. Marker-command PoC executed on this host. | `db6f13c` — all product git calls pass `-c core.fsmonitor=false` |
| F2 | Medium | snapshot loader | `read_snapshot` checked only *compressed* size, then `gzip.decompress()` unbounded: a 306 KB file expanded to 300 MiB in RAM before any validation (gzip bomb). Corrupt zlib streams also escaped as non-`ValueError`. | `5877823` — streaming decompress with `MAX_DECOMPRESSED_SNAPSHOT_BYTES` cap; loader degrades to rebuild on invalid snapshots |
| F3 | Medium | `read_file` secret policy | NTFS alternate-data-stream suffixes evaded the policy: `cert.pem:$DATA`, `auth.json:hidden`, `.npmrc:$DATA` passed every basename/suffix check (`_read_denied == False`) while Win32 still opens the denied file's stream. Checker-level bypass confirmed pre-fix; Python `open()` of a named stream confirmed on this host. (Explicit `:$DATA` is not openable through Python here; the named-stream variant is.) Trailing dot/space variants were already caught end-to-end via the realpath candidate — kept as defence in depth. | `cd97af0` — each path part normalised (cut at `:`, strip trailing dots/spaces) before policy checks |
| F4 | Medium | Rust scanner | Char literals were not recognised: `'"'` opened a string state and swallowed every following function until the next `"` in the file. Silent symbol/call loss on valid, common Rust code. | `75d7477` — Rust char-literal recognition (`'"'`, `'\''`, `b'"'`, `'\n'`, `'\xNN'`, `'\u{…}'`) distinct from lifetimes (`'a`, `'static`) |
| F5 | Medium | TS/JSX scanner | Apostrophes in JSX text swallowed following code: possessive `users'` (previous-char alnum, next char space) and leading `'cause` both opened a bogus string that persisted across lines until an unrelated quote. | `75d7477` — quote-after-alphanumeric is text; unterminated single-line strings abort at EOL (all single-line-string languages) |
| F6 | Medium-Low | Go scanner | Backslash was treated as an escape inside Go raw (backtick) strings, so `` `a\` `` consumed its own closing backtick and masked following declarations. Go raw strings have no escapes. | `75d7477` — no escape processing in Go backtick state |
| F7 | Low-Medium | MCP stdio runtime | Unbounded `readline()`: a single giant frame (32 MiB tested) was buffered whole before parsing; no frame-size limit existed. | `db6f13c` — `MAX_FRAME_BYTES` (16 MiB) cap; oversized frames drained to EOL and answered `-32700`, session recovers |
| F8 | Low | test suite | `test_server_loads_fresh_snapshot_and_rebuilds_when_stale` was flaky: same-size rewrite within one mtime tick produced an identical stat fingerprint (root cause: F10). | `0535adc` — explicit mtime bump in the test |

## Investigated, no bypass confirmed

- **Cypher guard (`core/cypher_guard.py`, `--full` `query_code_graph`).**
  Probed against a real LadybugDB 0.15.3 instance. The DB *does* execute
  multi-statements when reached (`MATCH …; CREATE …` inserted a node), so
  the guard is load-bearing — and it held for every payload class tried:
  plain/semicolon writes, `CALL {…}` subqueries, `FOREACH`, comment-hidden
  keywords, keywords inside literals/backtick identifiers. Two semantic
  divergences were measured and analysed:
  - `''` doubling: the guard treats it as an escaped quote (string
    continues); LadybugDB treats it as close+open (adjacent literals are
    a parse error). The code/string segmentation of surrounding text is
    nevertheless identical (the reopen is immediate), so no code segment
    becomes reachable that the guard strips. Benign today; noted because
    guard and engine string rules are not literally the same machine.
  - Backslash escapes (`\'`, `\\`): guard and engine agree.
  - `REMOVE`: guard passed it, engine rejects it (parse error). Added to
    the blocklist anyway (`db6f13c`) as version-independent defence in
    depth.
  Residual nit (availability, not security): identifiers/properties
  containing blocked words at a word boundary (e.g. `n.delete`) are
  refused.
- **git textconv/external diff.** Already mitigated with
  `--no-ext-diff --no-textconv` in product diff paths; verified with a
  marker driver (not executed with flags; executed without). Dev-only
  benchmark scripts contain their own hardcoded git calls (e.g.
  `scripts/benchmark_support.py` `git status`) — those run against
  operator-cloned repos in a dev context and are out of the product
  trust boundary; E9 may revisit.
- **Symlink/junction escape.** Indexer walk skips link/junction dirs and
  files (`find_all_source_files` + `_is_link_or_junction`); `_safe_path`
  uses realpath containment; `pack_context` re-checks paths. Residual:
  TOCTOU between check and open is inherent to path-based checks on a
  local-first tool and is accepted.
- **Coverage freshness / silent degradation.** Examined
  `_coverage_status` + `test_selector`: states `missing`/`unknown`/
  `partial`/`stale` are never treated as fresh; stale observed coverage
  is confidence-capped and static transitive expansion is retained;
  legacy manifests without a tree hash fail closed to `partial`.
  No silent-upgrade path found. Informational only: coverage
  manifest/JSON in the local data dir are loaded without a size cap
  (operator-generated local files, inside the trust boundary).
- **MCP wire parity.** Handshake version negotiation, notification
  dropping, parse/invalid-request error shapes behave; batch arrays are
  accepted (superset of current spec, harmless). The `install_smoke`
  handshake checks in CI cover current clients. The one protocol-facing
  robustness gap was F7.

## Known limitations routed to experiments (not Phase-1 fixes)

| # | Limitation | Evidence | Route |
|---|---|---|---|
| F9 | Cross-file call resolution is name-based: an unresolved caller binds to *some* same-named function elsewhere. Probe: `d.py: caller2()` with no import/callable `helper` defined locally resolved to `a.py:helper`. Same class as the documented TS cross-file weakness (SCIP pilot: 54.2% cross-file corroboration). | E1 (gates any resolver change on measured precision/recall; G1) |
| F10 | Source fingerprints (ontology cache + snapshot freshness) are stat-only: `rel:size:mtime_ns`. Same-size edits inside one mtime tick — or with mtime deliberately preserved — are invisible until cache TTL (300 s for the ontology cache; at snapshot-load time the window is whatever the stat collision allows). Content hashing every check would defeat the cheap-check design; this is a product tradeoff, not a coding slip. | Documented; E8/E9 may revisit. Test deflaked (F8) |
| F11 | Snapshot fingerprint is freshness, not authenticity: anyone who can write the snapshot file and stat the target tree can recompute a matching signature and inject a semantically-valid-but-false graph. Structural validation (F2 fix) rejects malformed shapes only. Acceptable only because snapshot placement (`COLMENA_GRAPH_SNAPSHOT` / data dir) is already operator-trusted. | Accepted trust boundary; documented here and in SYNTHESIS |
| F12 | Heuristic scanners remain heuristic in the large (generics/macros/decorators/JSX corners beyond the confirmed cases above). F4–F6 fix the reproduced instances; the general envelope is unmeasured until E7. | E7 |

## Verification

- `ruff check .` clean · `mypy app core infra` clean ·
  `lint-imports` 2/2 kept · `scripts/ci_import_check.py` OK
- `pytest tests/ -q`: **306 passed, 3 skipped** on this host (Windows
  symlink-privilege skips; see PR CI for the authoritative Linux+Windows
  matrix). Base install unchanged: `pydantic` + `structlog`.
