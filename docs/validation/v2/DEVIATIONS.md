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

## 2026-12-18 — E2 powered gin screening cancelled by owner instruction

The powered E2 run (gin+click, target 50 confirmed) was stopped by the
campaign owner after it saturated the host (parallel background jobs +
`go test` build loops). Per owner instruction, the gin test scripts
are not launched again in this campaign. E2 stands at pilot level:
gin 10 confirmed/65 attempted (caught 100% all depths, ~74% reduction),
click 2/52 (depth2 catches both). Gate G2 is therefore evaluated as
**pilot evidence only** in SYNTHESIS; powered E2 remains scheduled
work for a follow-up campaign, ideally container-isolated.

## 2026-12-18 — E2 screening: fix-subject filter relaxed for powered run

Pilot funnel (fix-subject commits only): click confirmed 2/52 attempted
(the eligible fix pool exhausts at 72 commits after burn-in), gin
10/65. The powered run therefore drops the subject filter
(`--any-subject`): eligibility = any commit touching ≥1 source + ≥1
test file, confirmation rule unchanged (transplanted tests fail on
parent, pass at fix). Recorded before the powered run; pilot results
remain labelled pilot.

## 2026-12-19 — E3/E3b token-saving framing retired; instrument redesigned (owner correction)

Owner correction: measuring whether Colmena "saves tokens" is the wrong
axis. The tool's value is epistemic, not economic:

1. **Knowledge grep cannot produce** — blast radius, co-change, hidden
   coupling and test-impact relations that require joining call/import
   graph edges with git history, not text search.
2. **Freshness** — whether the answer reflects the current tree and
   recent history (index staleness, coverage-context age), which no
   grep provides. Measured as staleness detection and degradation
   quality, not cost.
3. **Dynamics** — how the graph evolves: churn, hot/fragile nodes,
   co-change drift over time; answers that change correctly as the
   repo changes.

Consequences recorded before any E3c design:

- **E3b stopped at 243/1152 records** (native+DeepSeek, click/zod) by
  owner decision. Records preserved in the temp workspace; resumable
  but NOT continued: its gate measured the retired axis. E3b partial
  results (if reported) must be labelled as such.
- **Gate G3/G3b are voided as product criteria** (kept in the record as
  history: E3 full = no token/turn saving, equal success; that result
  is about the metric, and only secondarily about the tool).
- **Redesign (E3c, Phase D'): primary metrics become epistemic** —
  (a) joint-question success: questions answerable only by composing
  graph + history edges (grep gets the same budget and fails by
  construction); (b) freshness scenarios: edits between index and
  query, scored on stale-detection and correct degradation;
  (c) accuracy under churn: same question at T and T+Δ commits.
  Tokens/turns are demoted to secondary cost descriptors.
- **Narrative fix:** README/docs must sell knowledge/freshness/dynamics,
  not savings. The "skip for trivial lookups" guidance stays — it is
  the honest boundary of the same argument.

## 2026-12-19 — E1b scoped binding maps: gate G1b NOT met (no default change)

Binding-map scoping (direct imports + barrel expansion ≤3 hops, ambiguous
bare names refused) measured on the identical E1 TS/Python repos/oracles
(raw: `e1b_scoped_raw.json` vs baseline `e1_powered_raw.json`):

| Language | Cross P baseline → scoped | Cross R baseline → scoped | Ghost baseline → scoped |
|---|---:|---:|---:|
| TS pooled (4 repos) | 0.482 → **0.604** | 0.693 → 0.737 | — |
| zod | 0.505 → 0.672 | 0.795 → 0.892 | 0.256 → 0.182 |
| trpc | 0.509 → 0.591 | 0.581 → 0.572 | 0.283 → 0.221 |
| axios | 0.155 → 0.215 | 0.721 → 0.884 | 0.143 → 0.124 |
| preact | 0.738 → 0.794 | 0.861 → 0.750 | 0.115 → 0.076 |
| Python pooled (2) | 0.267 → **0.276** | 0.632 → 0.636 | — |
| click | 0.041 → 0.043 | 0.855 → 0.855 | 0.592 → 0.717 |
| rich | 0.599 → 0.612 | 0.615 → 0.620 | 0.332 → 0.326 |

Gate G1b (TS ≥0.75, Py ≥0.65, ghost ≤10%) **not met**. Python barely moves:
its ghost mass is receiver-method calls (`obj.m()`) whose binding needs
receiver types, which name+import scoping cannot supply — the remaining
TS FP mass is likewise receiver-heavy. Scoped mode stays behind
`COLMENA_SCOPED_RESOLUTION` (default off); enabling it is an operator
choice trading ghost edges for unresolved ones. Per PREREGISTRATION-v2.1,
further variant tuning against this test set stops here: the next
semantic step requires receiver/type information (LSP/SCIP sidecar),
costed separately.

## 2026-12-18 — E3 agent model changed to OpenCode Go DeepSeek V4.1 Flash

Per campaign owner instruction (2026-12-18), the E3 agent provider is
changed from the manifest's NVIDIA Step-5 protocol to
`opencode-go/deepseek-v4.1-flash` executed via the bundled OpenCode
CLI (`run --format json`, per-arm OPENCODE_CONFIG_DIR selecting MCP
servers). Direct Zen API keys on this host are expired (401
api_key_expired); the CLI's own auth path works and reports cost 0.
Tasks, ground truth and scoring rules from the frozen manifest are
unchanged; repetitions (×3) replace seeds (CLI exposes no seed).
All arms share the same CLI build agent/native tools and differ only
in attached MCP servers. Smoke: trivial lookups 5–22 s/task at
~7–12k tokens (NVIDIA smoke baseline: 88k tokens / 554 s / no answer
on the same task shape).

## 2026-12-18 — E4/E5 commit selection: lazy diff-tree (operationalisation)

`git log --name-only` over a 6000-commit window fails on blobless
partial clones of large histories (trpc: zero eligible commits in both
E4 and E5 first attempts). E4/E5 harnesses now select commits lazily:
SHA+parent list (no diff), chronological, per-commit `diff-tree`
eligibility (2..12 source files), first 20 eligible dropped as
burn-in, first N after burn-in taken. Deterministic and outcome-blind;
recorded here because it replaces the seeded-subsample branch of
preregistration §2 for these experiments (the subsample branch is
retained in code for pools larger than the lazy window).

## 2026-12-18 — E3 harness tool-output cap (uniform across arms)

Tool outputs are truncated to 6000 chars per call in the E3 harness
(benchmark_llm_e2e used 12000). A smoke run showed the model looping
grep calls until context exhaustion (88k tokens, no final answer, on a
trivial lookup). The cap applies identically to native and MCP arms;
max turns stays at the manifest's 12.

## 2026-12-18 — E1 gate G1 scoped-TS attempts: gate NOT met, no merge

G1 triggered (TS pooled cross precision 0.482 < 0.60). Four scoped
variants were measured on the same TS repos/oracles before any verdict
(raw JSON: `e1_ts_scoped_raw.json`, `e1_ts_scopedB_raw.json`,
`e1_ts_scopedC_raw.json`, `e1_ts_scopedE_raw.json` vs baseline
`e1_powered_raw.json`). Pooled TS cross-file (baseline P=0.482/R=0.693):

| Variant | Policy | Pooled P | ΔP | Pooled R | ΔR |
|---|---|---:|---:|---:|---:|
| A | imports-only scope, no fallback | 0.764* | +28pp | 0.427 | −27pp |
| B | A + repo-unique-name fallback | 0.620 | +13.8pp | 0.678 | −1.5pp |
| C | B + 2-hop import expansion | 0.614 | +13.3pp | 0.690 | −0.3pp |
| E | C + no unique fallback for receiver calls | 0.626 | +14.4pp | 0.689 | −0.4pp |

*Variant A pooled over tp/colmena_cross of its own run.

Gate (≥+15pp precision, ≤5pp recall loss): **NOT met** by any variant
under pooled reading (best +14.4pp) or per-repo reading (only zod
passes both criteria individually: E-variant P +22.8pp / R +2.8pp;
trpc +7.5pp/−4.1pp; axios +6.1pp/+16pp small-n; preact +5.6pp/−11pp
n=36). Per the pre-registration, no scoped-resolution change is merged
from this campaign; the builder modifications were reverted after
measurement. Variants B/C/E are recall-neutral with a real ~+14pp
precision gain — a follow-up campaign may re-register a per-repo or
≥+10pp pooled gate *before* re-measuring; this campaign does not move
the gate post-hoc.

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
