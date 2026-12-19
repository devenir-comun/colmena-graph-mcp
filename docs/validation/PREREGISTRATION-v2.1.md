# Pre-Registration v2.1 — Consolidation experiments (amendment to v2)

- **Status:** DRAFT frozen before any v2.1 codepath is measured. Commit this
  file first, then implement behind `COLMENA_SCOPED_RESOLUTION` (default off).
- **Date:** 2026-12-19
- **Base:** `audit/v2-preregistration` @ E1 powered (`e1_powered.json`),
  E4 (`e4_ranking_ablation.json`), E5 (`e5_pack_context.json`).
- **Seed:** `20261218` (unchanged). Bootstrap: 10,000 paired resamples.

## Amendments to campaign v2

1. **E1b replaces the G1 follow-up.** Campaign v2 gate G1 (+15pp pooled TS
   cross precision) was **not met** by variants A/B/C/E and nothing merged.
   G1b below is a *new* gate evaluated on a *harder* policy (binding maps,
   not just candidate restriction). It does not retroactively pass G1.
2. **E2 powered gin screening is cancelled** (owner instruction, host load);
   E2 remains pilot evidence. Not re-opened by v2.1.
3. **E3 code-graph arm in campaign v2 was invalid** (preindex failed on all
   repos). E3b re-runs only with preindex validation.

## E1b — Scoped binding-map resolution (Phase B)

- **Hypothesis H1b:** restricting cross-file candidates to functions bound
  by the caller file's imports (named/default/namespace/alias/re-export,
  barrel expansion ≤3 hops) raises TS and Python cross-file precision to
  ≥0.75 / ≥0.65 pooled, at ≤5pp recall loss vs the E1 baseline.
- **Arms:** `off` (current E1 baseline, repo-wide name fallback) vs `scoped`
  (binding-map pool; ambiguous bare names in TS/Py resolve to *unresolved*
  with candidates recorded, never to an arbitrary global hit). Go is the
  control (package-import binding map).
- **Oracle/repos:** identical E1 pins + SCIP indexes. Metrics identical to
  E1 (intra/cross P/R, ghost rate, unresolved rate, mapping coverage).
- **Gate G1b:** TS pooled cross P ≥ 0.75 **and** Python pooled cross P ≥ 0.65,
  recall loss ≤5pp per language, ghost rate ≤10% in TS+Python.
  - Pass → scoped becomes default for TS/Py/Go; E1 envelope in README updated.
  - Fail → flag stays off (or is removed), envelope updated with the failed
    attempt, and Colmena is positioned as heuristic Tier 2 permanently
    unless an LSP/SCIP sidecar extra is funded separately.

## E4b — Ranking fusion, take 2 (Phase C1)

- **Arms:** Colmena fused (current), `colmena_ast_only`, BM25 alone,
  PageRank alone, seed+imports lexical, RRF(graph, bm25), weighted
  graph+lexical fusion.
- **Repos/splits:** dev = click/zod/gin/axios/rich (E4 repos minus holdout);
  **holdout = trpc + fastapi** (same holdout spirit as G4; these were not
  used to design E4's hybrid). ~100 commits/repo, walk-forward as E4.
- **Gate G4b:** fusion beats the best single baseline on holdout MRR
  (paired CI excludes 0) **and** loses ≤2pp Recall@8 on any repo.
  Fail ⇒ no fusion merged; BM25 result stands as the ranking caveat.

## E5b — pack_context allocator, take 2 (Phase C2)

- **Arms:** current packer, seed+imports baseline, new allocator
  (seed skeleton + direct imports first, then neighbours by marginal
  recall/token), each at 1k/2k/4k/8k on the E5 six repos, 25 commits.
- **Gate G5b:** new allocator Pareto-dominates seed+imports (recall ≥ and
  touched-token precision ≥, one strict) in ≥4/6 repos, or dominates the
  current packer on both metrics pooled. Fail ⇒ current packer stays.

## E3b — Agentic value, take 2 (Phase D)

- Arms: native, Colmena-minimal (6 tools), Colmena-curated (14).
  Code-graph arm included **only** if preindex validation passes
  (`.code-graph` DB present and non-trivial) — otherwise NOT_RUN.
- Tasks: 48 multi-hop from the frozen E3 manifest categories (new task
  sample, same construction rules, new seed recorded in its manifest).
- Models: DeepSeek V4.1 Flash (fast) + one stronger model available via
  OpenCode Go at run time (exact id frozen in the E3b manifest).
- **Gate G3b:** success non-inferior (−5pp margin) **and** (tokens −20%
  **or** turns −20%) vs native in **both** models. Fail ⇒ token-saving
  claims stay retired; minimal profile decision follows the data.

## E8 — Scale (Phase E)

Docker-capped (`--cpus=2 --memory=8g`), sizes 1k → 10k, 50k only if 10k
shows no blow-up. No gate: envelope measurement only (cold/incremental,
RSS, snapshot, p95) with canonical parity required for any speed claim.
