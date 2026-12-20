# lob-core functional audit — 2026-12-20

Target: `E:\lob-core` @ `3cc9a8f` (572 sources: 557 Python, 15 Rust;
read-only throughout — index built in-process, freshness drill on a
3-file copy under temp). Method: real MCP tool coroutines from
`app.mcp_server_full` against a fresh ontology, plus stdio spot-checks.

## Index

- Build: **6,9 s**, 5.458 nodes / 13.420 edges / 574 files
  (4.098 functions, 771 classes; languages python 559, rust 15 files).
- Top callees surface sane: `CircularBuffer::len` (856 incoming, Rust),
  `BaseLobCoreStrategy._submit_market` (76), `TickFeatureContext.set` (71),
  `get_clock` (53).

## Battery (21/22 → 22/22 after fix F-A1)

| Surface | Query | Result |
|---|---|---|
| `get_system_health` | graph_quality + coverage blocks | OK — freshness `fresh`, calls resolved/unresolved counted, coverage `missing` stated (no silent degrade) |
| `get_code_stats` | totals | OK — 5458 / 13420 / 574 |
| `search_code[get_clock]` | leaf | OK — 1 hit, `core/clock_provider.py` |
| `search_code[CircularBuffer.len]` | Rust qualname | OK — class hit returned (qualname search) |
| `search_code[main]` | ambiguous leaf | OK — ranked hits, no crash |
| `explain_symbol[TickFeatureContext.set]` | qualname | OK — `resolution=qualname`, 1 match, impact attached |
| `impact_analysis[qualname]` | `BaseLobCoreStrategy._submit_market` | **FAIL → FIXED** (see F-A1) |
| `impact_analysis[get]` | ambiguous leaf | OK — `resolution=name`, `ambiguous=true`, 10 candidates |
| `verify_claim symbol_exists` | `CircularBuffer.len` (Rust) | OK — CONFIRMED, `ambiguous=true` (2 candidates: impl blocks) |
| `verify_claim symbol_exists` | `TickFeatureContext.set` (Python) | OK — CONFIRMED qualname (A1 works in field) |
| `verify_claim symbol_exists` | `get_clock` (leaf) | OK — CONFIRMED |
| `verify_claim has_callers` | `get_clock` | OK — CONFIRMED, 53 direct callers |
| `pack_context` 1k / 4k | `kernels/tick_context.py` | OK — 958/1000 (2 neighbours), 3788/4000 (6 neighbours, share 0.89) |
| `select_tests` | `src/shadow/parquet_store.py` + `use_git_diff` | OK — 1 selected, no full-suite fallback, coverage `missing` reported |
| `pr_risk_report` | same diff | OK — LOW 0.2, 8 impacted files |
| `trace_route` | `/health` (no FastAPI surface) | OK — graceful `found:false` with suggestions structure |
| `read_file` | normal + `:​$DATA` ADS variant | OK — lines returned; ADS variant `file not found` (denied path, no leak) |
| `find_coverage_blindspots` | min_importers=3 | OK — 78 blindspots, top `custom_data.py` risk 91 |
| `find_hidden_coupling` | min_count=3 | OK — 2 hidden pairs with counts |

## Freshness drill (copy of real lob-core files, temp tree)

- T0: `has_callers(get_clock)` → CONFIRMED (1 caller, `consumer.py`).
- Edit: added `consumer2.py` calling `get_clock`.
- T1 health: `freshness=stale` correctly reported; after fingerprint
  recheck the server rebuilt and reported **2 callers** — stale state
  was both detectable and recoverable without process restart.

## Snapshot integrity

- Export → write `.json.gz` → read: `checksum_verified=True`.
- Tampered node name → `ValueError: snapshot checksum mismatch`. OK.

## Findings

| # | Sev | Finding | Fix |
|---|---|---|---|
| F-A1 | Medium | `impact_analysis` MCP response dropped the A1 `resolution` metadata: the tool serialises via `to_compact_dict()`, which omitted the field (present in `to_dict()` and in `explain_symbol`). Agents could not tell qualname hits from ambiguous leaf merges on the main blast-radius tool. | `to_compact_dict()` now includes `resolution`; regression added to `test_impact_and_explain_carry_resolution_metadata` (compact assertion). Verified live on lob-core. |

Non-findings worth recording: coverage reported `missing` rather than
pretending freshness; `trace_route` degrades gracefully on a non-web
repo; ambiguous Rust qualname (`CircularBuffer.len`, 2 impl blocks)
surfaces `ambiguous=true` instead of silently picking one.
