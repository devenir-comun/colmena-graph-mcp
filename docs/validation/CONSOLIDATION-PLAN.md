# Consolidation Plan v2.1 — from benchmarked Tier 2 to credible Tier 1 path

- **Status:** DRAFT for owner approval (no heavy job launched by this document)
- **Date:** 2026-12-19
- **Base:** `audit/v2-preregistration` (PR #16; E1/E4/E5/E7/E10 closed, E6/E9
  written, E2 pilot-only, E3 complete with G3 not met, E8 not run)
- **Owner constraints honoured:** one heavy job at a time; no further gin
  `go test` screening; Docker with CPU/RAM caps for scale/Ladybug work; GPU
  only if an embeddings arm is ever justified (the graph work is CPU/IO/network).

## 0. Position frozen by this plan

Colmena is consolidated as a **local-first, deterministic structural-memory
MCP for coding agents** (Tier 2 today). It is not marketed as a semantic
engine until a scoped resolver passes a new gate. New languages, new tools
and new surfaces are frozen until Phase 2 closes.

Already decided (do not re-litigate without new evidence):

- Scoped-TS variants measured in E1 are **not merged** (gate G1 not met).
- RRF hybrid from E4 is **not merged** (gate G4 not met).
- `hunk` selection is **not promoted**; mutation gate 0.70 stands (E6).
- `pack_context` guard `0.12` stays (E5 sweep: no neighbour dominates it).

## 1. Phase A — Robustness fixes without behaviour experiments (days)

Parallelisable. Each item is a bugfix/UI-honesty change with a regression
test; none changes ranking/resolution policy.

| # | Change | Where | Test |
|---|---|---|---|
| A1 | Unified symbol resolution: leaf name, qualname and `file:symbol` all resolve in `search_code`, `explain_symbol`, `impact_analysis`, `verify_claim` (incl. `symbol_exists` matching qualname). Ambiguous leaf matches return candidates + `ambiguous: true`, never silent first-hit. | `app/mcp_server_full.py`, `infra/code_intel/impact_analyzer.py`, `claim_verifier.py` | `test_v2_phase1_hardening.py` extensions (E10 qualname arm was 5/26) |
| A2 | Confidence/freshness surface: responses carry `resolution` (`ast|scoped|name-only|ambiguous|unresolved`), `freshness` (`fresh|stale|unknown`) and unresolved-call counts in `get_system_health`/`doctor`. | server + `ontology_builder` stats | `get_system_health` schema test |
| A3 | Snapshot integrity: internal checksum over canonical graph JSON, verified on load; `COLMENA_SNAPSHOT_TRUST` semantics documented as operator-trust; stat-fingerprint caveat printed by `colmena snapshot inspect`. | `infra/code_intel/snapshot.py` | tampered-checksum and stale-signature tests |
| A4 | MCP conformance vectors in CI: parse errors, invalid requests, notifications, batch, unknown method/tool, oversized frame (already capped), `ping`. | `tests/test_mcp_runtime.py` + smoke | vector suite green on Linux+Windows |
| A5 | Claim-lint for docs: script fails CI if README/VALIDATION numbers lack N or a raw-JSON link. | `scripts/ci_claim_lint.py` | run in PR CI |

Exit gate A: full suite + ruff/mypy/import-linter clean; install base still
6 packages; E10 qualname arm ≥90% resolution (logic fix, not score claim).

## 2. Phase B — E1b scoped resolution, take 2 (the semantic bet)

Pre-register `PREREGISTRATION-v2.1.md` **before** code. Binding maps per
language, replacing repo-wide name fallback only inside the scoped pool:

- **TS/JS:** named/default/namespace imports, aliases, type-only imports,
  re-export/barrel expansion up to 3 hops with visited-set; receiver calls
  (`obj.m()`) resolve only via class-of-receiver or imported namespace.
- **Python:** `from x import y [as z]`, `import x[.y] [as z]` binding maps;
  ambiguous bare names return `ambiguous` candidates (details in A2) instead
  of an arbitrary global hit.
- **Go:** package-import binding map (control language; should not regress).

Oracle: existing E1 SCIP indexes (same pins/oracles, no re-clone). Metrics:
intra/cross precision-recall per repo, ghost rate, unresolved rate.

**Gate G1b (new, pre-registered):** pooled TS cross precision ≥0.75 **and**
Python cross ≥0.65, recall loss ≤5pp vs E1 baseline per language, ghost
rate ≤10%. Below gate: no merge; Colmena stays explicitly heuristic Tier 2
and the README envelope is updated with the failed attempt.

## 3. Phase C — Ranking and context, take 2 (E4b/E5b)

- **E4b fusion:** arms = current Colmena, BM25 alone, PageRank alone,
  seed+imports, graph+lexical RRF, graph+lexical weighted fusion.
  Dev repos = E4 dev set; **holdout = repos not used in E4 tuning**
  (gin/fastapi/axum were BM25 wins — they stay holdout-adjacent evidence,
  not tuning targets). Gate: beat the best single baseline on holdout MRR
  (CI excludes 0) with ≤2pp Recall@8 loss anywhere.
- **E5b context allocator:** seed skeleton + direct imports first, then
  neighbours by marginal recall per token; compare vs seed+imports and
  current packer at 1k/2k/4k/8k. Gate: Pareto-dominate seed+imports
  (recall ≥, precision ≥ one strict) in ≥4/6 repos, or keep current packer.

## 4. Phase D — E3b agentic value, take 2

Design fixes from E3 lessons:

- Code-graph arm only counts if preindex validates (assert `.code-graph`
  DB exists + non-trivial size); otherwise arm = NOT_RUN, never silent 0.
- Arms: native, Colmena-minimal (proposed 6 tools: search/explain/impact/
  pack/select/verify), Colmena-curated (14). 36–48 multi-hop tasks,
  2 models (fast DeepSeek-class + one stronger), 3 reps.
- Metrics: success, tokens, turns **and** tool-call error/empty-result rate.
- **Gate G3b:** success non-inferior (−5pp margin) **and** (tokens −20%
  **or** turns −20%) in both models. Failure ⇒ marketing stays at
  “auditable local context”, never “saves tokens”.

## 5. Phase E — Scale in capped Docker (E8)

- Image from the repo Dockerfile + `[storage]` only in the container;
  `--cpus=2 --memory=8g`, one job at a time, results JSON committed after.
- Sizes 1k → 10k first; 50k only if 10k shows no superlinear blow-up.
- LadybugDB cold index measured separately from in-memory build; parity
  check (canonical relation sets) required before any speed claim.
- No gin/axum test-suite screening; E2 powered remains pilot-grade and is
  **not** a blocker for this plan (superseded by E3b decision value).

## 6. Sequencing and PR slicing

```
PR-A1 qualname resolution + ambiguity        (small, tests first)
PR-A2 confidence/freshness surface           (small)
PR-A3 snapshot checksum                      (small)
PR-A4/A5 conformance vectors + claim-lint    (CI only)
── merge A ──► tag v2.1-baseline
PR-B   E1b binding maps behind env flag COLMENA_SCOPED_RESOLUTION=1 (default off)
## gate G1b ──► merge (flag on for TS/Py) or revert flag, envelope updated
PR-C1  E4b fusion (offline eval only, no product change until gate)
PR-C2  E5b allocator (offline eval only)
## gates ──► merge winners with regression suites
PR-D   E3b harness (preindex validation) + run
PR-E   E8 container run + scale envelope in README
docs   SYNTHESIS.md final + README numbers updated from JSON only
```

Rough effort: A ≈ 2–4 days; B ≈ 1–2 weeks incl. re-measure; C ≈ 1 week;
D ≈ 3–5 days of wall-clock runs (API-bound); E ≈ 1–2 days of capped runs.

## 7. Risks and stop criteria

- If G1b fails: stop chasing semantic precision in regex land; either fund
  an optional LSP/SCIP sidecar extra (outside base install) or accept
  Tier 2 permanently. Do not keep tuning variants against the same test set.
- If E3b fails again: the agentic value claim is retired; Colmena is sold
  on auditability/offline determinism, and tool surface shrinks to minimal.
- If E8@10k blows up: LadybugDB path is labelled experimental for large
  repos; in-memory path remains the supported story.
- Any phase that needs >2 parallel heavy jobs is out — sequencing is the plan.
