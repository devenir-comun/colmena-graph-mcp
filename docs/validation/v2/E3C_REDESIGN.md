# E3c — Agentic instrument redesign proposal (Phase D')

Status: PROPOSAL for owner approval. No run launched. Supersedes the
token-saving framing of E3/E3b per the 2026-12-19 owner correction
recorded in `DEVIATIONS.md`.

## Why the old instrument was wrong

E3/E3b asked: "does giving the agent Colmena reduce tokens/turns at
equal success?" That presupposes the tool is a cheaper grep. It is not:
its outputs (blast radius, co-change, test impact, freshness state) are
knowledge objects grep cannot produce at any budget. The correct
question is epistemic:

> **Colmena aporta conocimiento del repo que grep+lectura no pueden
> derivar solas, y lo mantiene fresco a medida que el repo cambia.**

## Three measurement axes (primary metrics)

### K1 — Joint knowledge (graph × history)

Tasks whose correct answer requires composing at least two edge types
that no single text search joins:

- "If I change X, which files co-changed with its callers in the last
  150 commits?" (calls × co-change)
- "Which tests actually exercise the symbols this diff touches?"
  (diff → symbols → callers → test files)
- "Which pairs in this PR always change together but have no direct
  import/call edge?" (hidden coupling)

Ground truth: deterministic from the SCIP oracle graph (frozen indexes)
joined with git history at the pinned commits — same construction as the
E3 manifest, no Colmena labelling functions. Native arm gets the same
turn/token caps; it is expected to fail structurally, and that failure
mode (partial answers, wrong joins) is itself recorded.

**Metric:** success (F1/recall per task rule) and *join completeness*
(fraction of required relation hops evidenced in the answer).

### K2 — Freshness scenarios

Controlled stale-state drills on a scratch copy of a small repo:

1. Index at T0; edit a symbol (rename caller, add import) at T1;
   query at T1.
2. Coverage contexts generated at T0; add a test file at T1 (the E6
   hunk-blindness mechanism); run test selection for the new test's area.

**Metrics:** stale-detection (does the answer/report flag staleness?),
degradation quality (does it fall back safely instead of answering
confidently wrong?), and recovery cost (reindex time to fresh state).
This converts REVIEW F10/E6 findings from caveats into measured
behaviour: Colmena must *know when it doesn't know*.

### K3 — Dynamics under churn

Same joint questions asked at commit T and T+Δ (Δ = 30–100 commits of
real history) on 2 repos. Answers must track the intervening changes.

**Metrics:** answer-tracking accuracy (changes reflected), and false-
stability rate (answers identical where ground truth moved).

## Secondary descriptors (not gates)

Tokens, turns, wall-time and tool-error rate are recorded per run as
cost descriptors. They inform UX tuning (e.g. minimal vs curated
profile) but cannot pass/fail the product thesis.

## Protocol sketch (to freeze in E3C manifest before any call)

- 36 tasks: 16 K1 joint, 12 K2 freshness drills (deterministic, some
  local/no-model), 8 K3 dynamics pairs. Models: 1 fast (DeepSeek Flash)
  for K1; K2/K3 dynamics include at least one no-LLM scoring path
  (tool outputs scored directly) because freshness is a tool property,
  not a model property.
- Arms: native, Colmena-curated, Colmena-minimal. Code-graph arm only
  with validated preindex (E3b lesson).
- Estimated cost: ~4–6 h wall-clock API-bound, resumable JSONL,
  sequential only.

## Decision rule (proposed, to pre-register)

Colmena's agentic claim survives iff:

- K1 success ≥ native + 25pp (joint tasks are the thesis), **and**
- K2 stale scenarios: ≥80% detected-or-safe-degradation, 0 confident-wrong,
  **and**
- K3 tracking accuracy ≥80%.

Failure on any axis narrows the claim to that axis's honest boundary
(e.g. “strong joint answers, weak freshness signalling”) — recorded in
SYNTHESIS, not averaged away.

## Narrative consequences (docs)

- README pitch already leads with multi-file blast-radius/test-selection/
  PR-risk; add the freshness/dynamics sentence explicitly and retire any
  residual “cheaper than grep” implication (the trivia caveat stays).
- VALIDATION addendum: E3/E3b token results relabelled historical with a
  pointer here; E3c results land under epistemic headings.
