# Validation v2 — Deviations Log

Deviations from `docs/validation/PREREGISTRATION-v2.md`, appended with date
and reason. Gate changes require a new dated revision of the
pre-registration itself; entries here never move a gate.

## 2026-12-18 — E1 harness bring-up corrections (pilot phase, pre-results)

During E1 harness development on the click pilot, three defects in the
*measurement harness* (not the product) were found and fixed before any
pilot number was recorded as a claim:

1. **SCIP symbol-string tokenizer.** Splitting descriptors on `/` loses
   every method leaf after the first `#`. Correct encoding: descriptors
   are concatenated name+suffix (`#` type, `().` method, `:` term,
   `.` namespace), with one backticked module segment separated by `/`.
   Fixed in `scripts/validation_v2_e1.py::_parse_symbol`.
2. **Packed-range decoding.** Three-element ranges are
   `[startLine, startCharacter, endCharacter]`; the harness initially
   mapped the third element to endLine instead of startLine, corrupting
   every single-line range and all containment-based caller attribution.
3. **Parameter symbols.** SCIP occurrences for parameters carry symbols
   like `func().(ctx)` with Definition role; registering them made
   parameter name-ranges compete as caller bodies. They are now excluded
   from definitions; caller attribution uses the enclosing (body) range
   carried by genuine Definition occurrences, smallest-containing wins.

Caller attribution is therefore entirely from SCIP positions; Colmena
supplies only the edges under test and the node mapping (file +
qualified-name suffix).

## 2026-12-18 — Release-tag operationalisation (all experiments)

"Most recent release tag" is operationalised as: tags matching bare
semver (`v?\d+\.\d+\.\d+…`), preferring the crate-prefixed family
`<repo>-<semver>` when upstream uses a workspace scheme (axum:
`axum-v0.8.9`), ordered by tag creatordate descending, first whose
tagged commit date is ≤ 2026-12-18. Resolved pins are recorded in the
experiment manifests before measurement (E1 pins:
`docs/validation/v2/e1_pins.json`).

## 2026-12-18 — Typed multi-line ranges (scip-go)

scip-go emits typed ranges only (`single_line_range` /
`multi_line_enclosing_range`); the harness initially read only packed
ranges and single-line enclosing ranges, so Go caller attribution
collapsed (0 mappable oracle edges on gin). Fixed to honour typed
ranges with precedence per scip.proto, before any Go number was
recorded. Packed-only oracles (scip-python: click/rich) are unaffected.

## 2026-12-18 — Rust oracle split unreliable; TS index tsconfig for axios/preact

- rust-analyzer SCIP (axum/clap): extracted oracle edges classify
  100% cross-file by caller/callee definition files, which cannot be
  correct — caller attribution artefact of the experimental exporter
  (duplicate-symbol warnings; definition-body ranges absent for many
  methods). Rust results are reported on the `all` split only, with
  `split_reliable: false` in `e1_powered.json`. Rust intra/cross is
  NOT_MEASURED in this run.
- axios/preact: upstream tsconfig indexes only `.d.ts` files (no
  implementation). The oracle copies in the temp workspace were given
  an explicit index-only tsconfig (allowJs, include implementation
  globs). Product checkouts untouched; oracle coverage/mapping rates
  reported per repo in `e1_powered.json`.

## 2026-12-18 — E1 click pilot observation (NOT a powered claim)

Pilot run (harness bring-up, 1 of 10 repos):
`docs/validation/v2/e1_click_pilot.json` — click @ 8.5.1, scip-python
0.6.8: intra-file precision 0.53 / recall 0.38; cross-file precision
0.041 / recall 0.86 (oracle cross denominator small: 138 distinct
mappable pairs). Manual sampling of uncorroborated cross-file edges
shows bare-name ghost resolution (`_resolve_call_target` falls back to
any same-named function repo-wide, ontology_builder.py:1501-1502).
No product change follows from the pilot alone: the powered 10-repo
E1 run decides under gate G1's methodology, and any Python resolver
change requires its own pre-registered amendment + re-measurement
(see SYNTHESIS).
