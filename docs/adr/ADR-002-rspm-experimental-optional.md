# ADR-002: RSPM Sleep Engine as an Experimental & Optional Module

- **Status:** Accepted — **Evaluated (2026-12-13): Remains Optional/Experimental (Not Promoted to Core)**; archived in the historical `lab/experiments` archive (not shipped in the MVP tree)
- **Date:** 2026-12-06 (Evaluated: 2026-12-13)

> **MVP note:** RSPM is not shipped in the product package. The MVP MCP exposes 13 curated tools by default (18 with `--full`); experimental RSPM code, harnesses, and Stage-1/Stage-2 results are preserved in the historical `lab/experiments` archive (not shipped in this product checkout). Platform references below are historical.

## Context
Colmena follows a **modular hexagonal architecture**:
- **Layer 1 (`ColmenaMCP`):** Deterministic code graph + MCP tools (**13 curated / 18 with `--full`** in the MVP), **zero LLM**, zero orchestration.
- **Layer 2 (`colmena-graph-mcp`):** Engineering harness (tests, coverage, policy, ACP for Goose Desktop).
- **Layer 3 (`infra/orchestrator/`):** Multi-agent orchestration (QueenCore, Sequential/Parallel/Loop workflows, episodic memory).

Recursive Self-Pruning Memory (RSPM) — offline sleep consolidation with tombstoning, scope promotion, counter-evidence failure decay, temporal decay, and cross-tombstoning (`STALE`) — is a promising hypothesis for reducing repeated agent mistakes on verifiable code failures (`test_fail`, `lint_fail`, `build_fail`, `invariant_fail`), but it has not yet been validated across weeks of production runs.

## Decision
1. Keep ``infra/memory/rspm_sleep.py`` (`RSPMSleepEngine`) strictly **experimental and optional**.
2. `ColmenaMCP` (Layer 1) and the core engineering harness (Layer 2) **must have zero hard dependencies** on `RSPMSleepEngine`.
3. Every rule distilled by RSPM must carry verifiable provenance (`provenance_commit`, `DISTILLED_FROM -> FailureEpisode`), never hard-delete raw episodes (tombstone only), demote on counter-evidence (≥2 failures), and reconcile against live symbols in `core.lbug` (`STALE`).
4. **Pre-Registered Graduation & Kill Criteria (Level-4 Walk-Forward Replay Protocol):**
   Evaluation uses a chronological walk-forward replay over ≥ 30 verifiable bug-fix/failure episodes (`t_1 ... t_n`, zero future leakage), comparing **3 mandatory arms**:
   - `no_memory` (Control 0 — baseline recurrence and retry loops).
   - `flat_rag_memory` (Control 1 — raw top-K failure retrieval without sleep consolidation).
   - `rspm_sleep` (Treatment — `RSPMSleepEngine` distillation, promotion, counter-evidence demotion, and AST `reconcile_with_core`).
   - **Stage 1 (Deterministic Replay, \$0 LLM):** Measures retrieval precision/recall, pruning compression (injected context tokens), and real AST staleness across chronological commits (`scripts/benchmark_rspm_replay.py`).
   - **Stage 2 (LLM Agent Replay):** Measures deterministic error-signature recurrence (`hash(exc_type + symbol + test)`), retry loops (`edit -> verifier -> fail`), and net tokens/solved episode via paired bootstrap 95% CI.
   - **Graduation to Core:** ≥ 20% reduction in error recurrence **and** retry loops vs `no_memory` (paired 95% CI > 0), **strictly outperforms `flat_rag_memory`**, demotion/stale rate ≤ 30%, and acceptable net token cost.
   - **Kill / Archive Criterion:** If `rspm_sleep` improves < 10% over `no_memory`, **loses to or ties `flat_rag_memory`**, or exceeds 40% demotion/stale rate after ≥ 30 episodes, RSPM remains archived/optional and is never coupled to Layer 1.

## Consequences
- Preserves the simplicity and reliability of the core hexagonal architecture (avoiding premature overengineering).
- Allows safe experimentation and honest measurement on `ontology.lbug` without risking the code intelligence layer.
