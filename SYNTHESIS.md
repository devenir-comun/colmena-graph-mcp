# SYNTHESIS — Validation campaign v2 + consolidation (what survived, what broke)

- **Date:** 2026-12-19/20 · **Branch:** `audit/v2-preregistration` (PR #16)
- **Evidence:** `docs/validation/v2/*.json` (+ `DEVIATIONS.md`) ·
  pre-registrations `PREREGISTRATION-v2.md`, `PREREGISTRATION-v2.1.md` ·
  `REVIEW.md` · `LOBCORE_AUDIT.md` · `E3C_REDESIGN.md`
- **Rule kept throughout:** gates frozen before measuring; FAILs reported
  with the same detail as PASSes; no gate moved post-hoc.

## What survived measurement

| Claim | Evidence | Status |
|---|---|---|
| Symbol extraction across 8 languages | E7 adversarial corpus (408 files): leaf P/R 0.95–1.00 | **Survived** — scanners are adequate extractors; errors concentrate in known corners (generic receivers, namespace methods, record/sealed forms) |
| Ranking ≥ PageRank (MRR) | E4 powered (~95 commits × 8 repos): wins/ties 8/8, significant in 5/8 | **Survived vs PageRank**; see BM25 below |
| `pack_context` > Aider RepoMap | E5 powered: recall + touched-precision higher at nearly all budgets 1k–8k | **Survived vs RepoMap**; see seed+imports below |
| Local-first footprint & safety | 6 base packages; Phase-1 fixes (fsmonitor, ADS, gzip-bomb, frame cap); Cypher guard held under real LadybugDB probes | **Survived and hardened** |
| Resolver honesty (A1) | qualname/leaf/ticket resolution + ambiguity surfacing; lob-core live audit 22/22 surfaces | **Survived** (1 compact-dict bug found & fixed F-A1) |

## What broke (and what we did about it)

| Claim | Evidence | Decision |
|---|---|---|
| “Call graph is precise cross-file” | E1 SCIP truth (10 repos): TS pooled cross P 0.48, Python 0.27 (click 0.04) | **Broken.** Two scoped attempts (v2 variants + E1b binding maps: TS→0.60) both missed their gates (G1, G1b). No default change; scoped mode behind flag, default off. Remaining FP mass is receiver-method bindings needing types — next step is receiver/LSP info, not more name tuning |
| “Ranking beats lexical baselines” | E4: BM25 beats Colmena MRR significantly on gin/fastapi/axum; E4b fusions fail holdout gate G4b | **Broken.** No fusion merged. BM25 caveat stays in README until a new pre-registered fusion passes on fresh holdout |
| “`pack_context` precision is the advantage” | E5/E5b: trivial seed+imports beats packer precision everywhere | **Reframed.** Old packer replaced by the E5b allocator (dominates old packer 6/6 repos both metrics; Pareto vs seed+imports in 3/6). Precision claim permanently tied to the allocator numbers, not the old ones |
| “`verify_claim` is trustworthy” | E10 external: 77% (leaf) vs SCIP; qualname arm 5/26 pre-A1 | **Partially broken, partially fixed.** A1 unified resolution (qualname/ticket/ambiguity) shipped and verified on lob-core; the 77% external ceiling remains a graph-recall limit, documented |
| “Mutation score passes / hunk is safe” | E6: 0.5333 vs gate 0.70 FAIL; hunk recall 0.719 on stale coverage | **Broken, unchanged.** Gate not relaxed; hunk not promoted; quantified path to 0.70 written (assertion programme + harness restoration + population re-version) |
| “Agent gains come as token savings” | E3 full (540 runs): tokens −0.01%, turns +3.3% worse, success equal | **Wrong axis (owner correction).** G3/G3b voided as criteria; E3c partial (177 records) shows the epistemic split instead: freshness drills Colmena 67% vs native 29%; joint pr-risk still weak everywhere. E3c full run not continued (cost); partial frozen as pilot evidence |

## Validity envelope (ship this, nothing stronger)

- **Extraction (all 8 languages):** strong (E7). Python AST is exact;
  regex scanners lose mainly on generic receivers, namespace-wrapped
  methods, abstract/record/sealed declarations.
- **Call edges:** intra-file good (TS 0.82 P, Go 0.89 P); cross-file
  heuristic (TS 0.48–0.60 P depending on scoped mode, Go 0.53,
  Python repo-dependent 0.04–0.68, Rust all-edges 0.15 with split
  unreliable). `COLMENA_SCOPED_RESOLUTION=1` trades ghost edges for
  unresolved ones in TS; default remains legacy global resolution.
- **Ranking/context:** MRR-competitive with graph baselines, beaten by
  BM25 on 3/8 repos; context packing strong on recall vs RepoMap after
  the allocator, precision-contested by seed+imports.
- **Freshness:** stat fingerprint with documented collision window
  (F10); staleness is reported (`graph_quality.freshness`, coverage
  states fail closed) and recoverable live (lob-core drill).
- **Scale:** not yet measured at 10k/50k (E8 prepared, capped Docker;
  run pending owner go-ahead). lob-core anchor: 574 files built in
  ~7 s in-process (5.458 nodes / 13.420 edges).

## Product changes shipped by this campaign (each cites gate or bug+test)

1. **Security/correctness fixes F1–F8** (REVIEW.md) — each with regression tests.
2. **A1 unified resolution + A2 health surface** (lob-core F-A1 compact fix included).
3. **A3 snapshot checksum** (integrity; authenticity remains operator-trust).
4. **A4 MCP conformance vectors + A5 claim-lint in CI.**
5. **E5b `pack_context` allocator as default** (gate G5b, `COLMENA_PACKER=legacy` opt-out).
6. **Scoped resolution behind flag** (measured, gate missed — explicitly not default).
7. **Docs:** README rewrite (conditional pitch, envelope, ≤7-row headline
   table, expanded negatives), VALIDATION v2 addendum, TOOLS leaf-resolution note.

Explicitly **not** shipped: scoped-by-default resolution, ranking fusion,
hunk promotion, token-saving claims, new languages/tools.

## Recommendation (Tier 2 → credible Tier 1 path)

1. **Receiver-aware resolution** (LSP/SCIP sidecar as opt-in extra, base
   stays stdlib) — the only identified lever for cross-file precision.
2. **Freshness as a feature, not a caveat:** promote K2-style drills into
   CI (stale index scenarios) and finish E3c K2/K3 axes when an owner
   window for the run exists.
3. **New ranking fusion attempt only with fresh holdout** (E4 repos are
   now seen; reuse would be tuning to the test).
4. **Close E8** (capped Docker 1k→10k) before any scale claim.

Until (1) lands, Colmena is honestly positioned as a Tier-2 local-first
structural-memory MCP with Tier-1-grade evidence discipline — which is
itself a differentiator worth keeping.
