# Colmena Benchmarks (Methodology, Ablation & Honest Results)

> **Current product validation (2026-12-17):** for current multi-language metrics, quality-suite numbers, calibration and reproduce commands see [`docs/VALIDATION.md`](docs/VALIDATION.md). The tables below are the historical lab benchmark record.

> **MVP packaging note (2026-12-16):** the product package ships the deterministic code-intelligence core in memory (no required external services). Benchmark harnesses, manifests, workflows, and experiment tests referenced in this document are preserved in the historical `lab/experiments` lab archive (not part of this product checkout); the audited tables and verdicts below remain the record. Paths/links/reproduction commands, test counts, and nightly/benchmark/mutation CI descriptions below describe that archived lab state; on `master` CI only runs lint, tests, and the clean-install smoke matrix. `scripts/benchmark_support.py` stays in the product tree only as the shared provenance helper used by `scripts/generate_coverage_contexts.py`.
>
> **Reproducibility status (product checkout):** tables below that cite missing harnesses (`benchmark_blast_radius.py`, `benchmark_test_selection.py`, `benchmark_mutation_testing.py`, `benchmark_system_efficiency.py`, `benchmark_coverage_drift.py`) are a **historical record, not reproducible evidence from this checkout** — do not cite them as current validation. What does reproduce here: `python scripts/bench_quick.py` (MCP `tools/list` token counts + walk-forward localization vs grep/PageRank via `scripts/benchmark_e2e.py`) and the current numbers in [`docs/VALIDATION.md`](docs/VALIDATION.md).

Colmena follows **benchmark-driven graph engineering** ([`ADR-003`](docs/adr/ADR-003-benchmark-driven-graph.md)). Every graph edge, ranking heuristic, and memory mechanism must justify its complexity through an appropriate reproducible protocol: walk-forward ablations for historical ranking, exact canonical parity for indexing, paired fault/mutation experiments for selection, and repeated-snapshot measurements for system efficiency.

---

## Level-2 Benchmark: Walk-Forward Ablation vs. Real `git log`

### Methodology (Zero Data Leakage)
- **Ground truth:** Real commits from `git log` touching between 2 and `MAX_FILES_PER_COMMIT = 12` live Python files, resolving standard package roots and `src/`-layouts.
- **Zero co-change leakage with static AST at `HEAD`:** The walk-forward protocol strictly splits historical git commits so that for commit `i`, temporal co-change is mined ONLY from older commits `commits[i+1:]` (strictly older, zero leakage). The structural AST ontology is evaluated from the reconstructible snapshot at `HEAD`.
- **Query:** Given one modified file `seed` in commit `C`, rank the Top-8 files most likely to co-change with `seed`.
- **Agent-oriented metrics:**
  - **MRR (Mean Reciprocal Rank):** how high the first true impacted file appears (`1.0` = rank #1, `0.5` = rank #2).
  - **Recall@5 / Recall@8:** fraction of truly co-changed files captured in the Top-5 / Top-8 files an agent actually reads.
  - **Micro Precision / Micro F1** + **95% Bootstrap Confidence Intervals** (1,000 resamples by commit).
- **Strategies compared on identical commits:**
  1. `grep_top8`: naive regex match on module stem, truncated to Top-8.
  2. `cochange_only_top8`: git history `CO_CHANGED_WITH` only (zero AST).
  3. `ast_idf_top8`: 1-hop AST (`IMPORTS_FILE` + `FUNCTION_CALLS` + test naming convention capped at 2 slots in `impact_analyzer.rank_file_impact`) weighted by **File-Degree IDF** (down-weighting high-degree hubs like `__init__.py` or `settings.py`).
  4. `fused_idf_top8`: production `rank_file_impact` fusing File-Degree IDF AST + walk-forward `cochange` + sibling prior, truncated to Top-8.

### Reproducing Locally

> Historical commands below reference harnesses preserved in the lab
> archive, **not in this checkout** (see banner at top). For a current
> reproduction use `python scripts/bench_quick.py`.

```bash
# On this repository (includes ablation, 95% CI, and FN error buckets)
# HISTORICAL harness — not present in this checkout:
python scripts/benchmark_blast_radius.py

# On any external Python repository
python -c "import json; from scripts.benchmark_blast_radius import run_comparative_benchmark; print(json.dumps(run_comparative_benchmark(max_commits=100, repo_dir='/path/to/repo')['ablation_walkforward'], indent=2))"
```

---

### Ablation Results Across 3 Real Python Codebases (2026-12-13)

#### 1. `colmena-mcp` (Historical N = 36 commits baseline)

| Strategy | MRR | MRR 95% CI | Recall@5 | Recall@8 | Micro F1 | F1 95% CI | Preds/q |
|---|---:|---|---:|---:|---:|---|---:|
| `cochange_only_top8` | 0.0355 | `[0.003, 0.085]` | 2.23% | 2.23% | 2.16% | `[0.003, 0.047]` | 0.29 |
| `grep_top8` | 0.2364 | `[0.159, 0.283]` | 9.21% | 12.84% | 12.69% | `[0.101, 0.150]` | 4.11 |
| `ast_idf_top8` | 0.4273 | `[0.305, 0.514]` | **21.23%** | 26.17% | 23.41% | `[0.169, 0.325]` | 5.65 |
| **`fused_idf_top8`** | **0.4308** | `[0.306, 0.517]` | 21.01% | **26.28%** | **23.56%** | `[0.171, 0.325]` | 5.67 |

#### 1b. `colmena-mcp` — Refreshed Production Ranker Alignment (2026-12-16, N = 58 commits)

Aligned `scripts/benchmark_blast_radius.py` (`_eval_ablation_walkforward` and KPI gate) directly to production `rank_file_impact`, unifying `MAX_FILES_PER_COMMIT = 12` and eliminating the inline divergent `_ast_scores` heuristic:

| Strategy | MRR | MRR 95% CI | Recall@5 | Recall@8 | Micro F1 | F1 95% CI | Preds/q |
|---|---:|---|---:|---:|---:|---|---:|
| `cochange_only_top8` | 0.0930 | `[0.066, 0.205]` | 6.13% | 6.13% | 4.56% | `[0.023, 0.074]` | 0.43 |
| `grep_top8` | 0.2682 | `[0.214, 0.318]` | 15.15% | 17.41% | 14.05% | `[0.117, 0.170]` | 3.92 |
| `ast_idf_top8` | 0.4037 | `[0.330, 0.458]` | 25.33% | 29.80% | **20.33%** | `[0.166, 0.248]` | 6.38 |
| **`fused_idf_top8`** | **0.4284** | `[0.352, 0.495]` | **25.68%** | **30.08%** | 20.32% | `[0.166, 0.248]` | 6.42 |

**Paired bootstrap $\Delta$ (N = 58 commits):**
- `fused_idf` − `grep_top8`: $\Delta$ F1 `[+0.024, +0.111]` (**significant**), $\Delta$ MRR `[+0.083, +0.233]` (**significant**), $\Delta$ Recall@8 `[+0.092, +0.222]` (**significant**).
- `fused_idf` − `ast_idf`: $\Delta$ MRR `[+0.013, +0.048]` (**statistically significant MRR gain**, $p < 0.05$).

**KPI Gate `BLAST_RADIUS_1HOP_F1` transition:**
- **Raw unranked 1-hop traversal (`graph_1hop_raw`):** micro-F1 = `0.1392`, Precision = `0.0890`, Recall = `0.3201`, preds/q = `18.05`. Persisting the full canonical graph with 1,786 qualified call edges doubled the unranked prediction set from 8.8 to 18.05 files, raising recall but diluting precision below the 0.15 floor. Preserved in benchmark output for historical audit traceability.
- **Production `rank_file_impact` 1-hop AST (`graph_1hop`):** micro-F1 = **`0.2033`**, Precision = `0.1822`, Recall@8 = `29.80%`, preds/q = `6.38`. File-Degree IDF down-weighting and bounded Top-8 selection restore precision, **passing the 0.15 gate** (`passed=True`) with no threshold adjustments. Observed safe degradation is reported as observed behavior, not a separately tuned mechanism.
- **Longitudinal Memory (`RSPM`, [`ADR-002`](docs/adr/ADR-002-rspm-experimental-optional.md)):** remains *optional / experimental, not promoted to core*.

#### 2. External Repo A — `lob-core` (437 `.py` files, 3,777 nodes, 7,424 edges, N = 92 commits, *pre-sibling-prior baseline*)

| Strategy | MRR | MRR 95% CI | Recall@5 | Recall@8 | Micro F1 | F1 95% CI | Preds/q |
|---|---:|---|---:|---:|---:|---|---:|
| `cochange_only_top8` | 0.1034 | `[0.067, 0.150]` | 6.61% | 7.17% | 6.29% | `[0.045, 0.086]` | 1.30 |
| `ast_idf_top8` | 0.1779 | `[0.100, 0.186]` | 9.38% | 11.34% | 8.68% | `[0.065, 0.109]` | 5.73 |
| `grep_top8` | 0.1931 | `[0.127, 0.212]` | 10.33% | 11.66% | 9.81% | `[0.076, 0.121]` | 4.32 |
| **`fused_idf_top8`** | **0.2483** | `[0.173, 0.270]` | **14.08%** | **16.37%** | **10.90%** | `[0.087, 0.133]` | 5.86 |

#### 3. External Repo B — `lob_navigator` (867 `.py` files, 6,383 nodes, 13,302 edges, N = 98 commits, *pre-sibling-prior baseline*)

| Strategy | MRR | MRR 95% CI | Recall@5 | Recall@8 | Micro F1 | F1 95% CI | Preds/q |
|---|---:|---|---:|---:|---:|---|---:|
| `cochange_only_top8` | 0.0423 | `[0.009, 0.065]` | 1.89% | 1.89% | 3.20% | `[0.008, 0.069]` | 0.67 |
| `grep_top8` | 0.1511 | `[0.086, 0.170]` | 7.20% | 9.11% | 7.33% | `[0.052, 0.097]` | 4.52 |
| `ast_idf_top8` | 0.1694 | `[0.098, 0.189]` | 9.32% | 11.96% | 9.17% | `[0.066, 0.122]` | 5.96 |
| **`fused_idf_top8`** | **0.1963** | `[0.114, 0.210]` | **11.02%** | **12.91%** | **9.75%** | `[0.069, 0.131]` | 6.03 |

---

### Paired Bootstrap $\Delta$ Significance (95% CI on Exact Same Commits)

Comparing marginal CIs across strategies evaluated on the same commits is overly conservative because commit difficulty variance cancels out when paired. Computing $\Delta = \text{metric}_A - \text{metric}_B$ per commit (1,000 bootstrap resamples; significant when lower bound > `0.0`):

| Repo | Comparison | $\Delta$ F1 95% CI | $\Delta$ MRR 95% CI | $\Delta$ Recall@8 95% CI | Significant Gains |
|---|---|---|---:|---:|---|
| **`colmena-mcp`** (N=36) | `fused_idf` − `grep_top8` | `[+0.049, +0.192]` | `[+0.098, +0.300]` | `[+0.082, +0.240]` | **F1, MRR, R@8** |
| | `fused_idf` − `ast_idf` | `[-0.001, +0.006]` | `[-0.012, +0.020]` | `[+0.000, +0.002]` | None *(short git history)* |
| **`lob-core`** (N=92) | `fused_idf` − `grep_top8` | `[-0.009, +0.031]` | `[+0.011, +0.096]` | `[+0.021, +0.102]` | **MRR, R@8** |
| | `fused_idf` − `ast_idf` | `[+0.014, +0.033]` | `[+0.040, +0.117]` | `[+0.032, +0.130]` | **F1, MRR, R@8** |
| **`lob_navigator`** (N=98) | `fused_idf` − `grep_top8` | `[-0.003, +0.052]` | `[-0.003, +0.072]` | `[+0.001, +0.086]` | **R@8** |
| | `fused_idf` − `ast_idf` | `[-0.002, +0.016]` | `[-0.000, +0.031]` | `[-0.002, +0.037]` | None *(borderline MRR)* |

---

### False-Negative Error Analysis (`fused_idf_top8` across all 3 repos)

| Error Bucket | `colmena-mcp` | `lob-core` | `lob_navigator` | Actionable Interpretation |
|---|---:|---:|---:|---|
| `cross_module_non_ast` | 37.2% | **57.9%** | **49.8%** | Multi-module refactors, event buses, re-exports |
| `test_parallel` | **37.5%** | 2.7% | 14.4% | Tests modified alongside code without stem match (needs observed `TEST_COVERS`) |
| `same_directory_sibling` | 7.6% | **24.6%** | 13.5% | Sibling modules edited together without direct import |
| `orchestration_or_script` | 14.8% | 14.4% | 16.9% | CLI scripts, workers, gateway wiring |
| `config_or_wiring` | 3.0% | 0.4% | 5.3% | Settings/DI/schema changes |

---

### Honest Conclusions & Limitations

1. **Co-change requires a minimum git history floor:** On `colmena-mcp` (N=36), `fused_idf_top8` (`0.4308` MRR) only marginally edges `ast_idf_top8` (`0.4273` MRR) and their paired difference is not statistically significant because `cochange_only` averages only `0.29` predictions/query on short history. Once history deepens (`lob-core`, N=92), `fused_idf` beats `ast_idf` with **statistical significance on all 3 metrics** (`F1`, `MRR`, `R@8`), and beats `grep_top8` significantly on **Recall@8 across all 3 codebases**.
2. **Graphs are candidate rankers, not complete oracles:** Absolute Recall@8 (`12.9%–26.3%` across the 3 repos) confirms that static AST + co-change cannot predict arbitrary multi-module refactors (`cross_module_non_ast` = 37%–58% of FNs).
   - **Validated static upgrade (2026-12-13 — `same_directory_sibling` prior):** Adding a directory-size-decayed sibling prior (`0.28 / log2(dir_size + 1)` for cohesive non-test packages of 2–12 files) yielded statistically significant paired gains ($p < 0.05$) across `colmena-mcp` (MRR `0.389 → 0.402`, R@8 `21.1% → 25.4%`, F1 `18.8% → 22.9%`, $\Delta$ F1 `[+0.0001, +0.1059]`) and `lob_navigator` (MRR `0.196 → 0.206`, R@8 `12.9% → 14.7%`, F1 `9.8% → 10.7%`, $\Delta$ F1 `[+0.0014, +0.0188]`), and positive movement on `lob-core` (F1 `10.9% → 11.8%`, R@8 `16.4% → 17.3%`). Promoted to `infra/code_intel/impact_analyzer.py`.
   - **Follow-up ablations against `cross_module_non_ast` (2026-12-13, paired bootstrap 95% CI):**
     - *1-level `__init__.py` re-export expansion:* **DROPPED** — degraded `colmena-mcp` significantly ($\Delta$ MRR `[-0.031, -0.003]`, $\Delta$ F1 `[-0.095, -0.001]`) and had ~0 effect on `lob-core` and `lob_navigator`.
     - *Lightweight stdlib BM25 over function/class signatures & docstrings:* **Significant MRR & Recall@8 gains on large repos** — `lob-core` (MRR `0.253 → 0.272`, $\Delta$ `[+0.005, +0.033]`; R@8 `17.3% → 21.0%`, $\Delta$ `[+0.018, +0.093]`) and `lob_navigator` (MRR `0.206 → 0.222`, $\Delta$ `[+0.003, +0.035]`; R@8 `14.7% → 17.0%`, $\Delta$ `[+0.004, +0.067]`), while raising MRR (`0.433 → 0.444`) on `colmena-mcp` at the cost of lower micro-F1 when filling all 8 slots unconditionally. Candidate for gated backfill on large repos (>300 files).
     - *Co-change commit-size weighting (`1/len(files)`) & temporal recency decay (`half_life = 90d`):* **DROPPED (ADR-003)** — walk-forward paired bootstrap across `colmena-mcp` (N=30), `encode/httpx` (N=30), and `fastapi/typer` (N=11) showed `size_weight` produced `Δ = +0.0000` (conditional `cnt / file_freq[fa]` with `max_files=10` already normalizes commit size) and `recency` slightly degraded MRR (`-0.0042` on `colmena-mcp`, `-0.0028` on `httpx`) by downweighting valid pairs in sparse histories.
     - *Virtual boundary edges (HTTP routes `/...` & NATS/EventBus subjects `colmena.*`):* **DEFERRED (ADR-003)** — on `colmena-mcp` (N=40) linked `0` files (`Δ = 0`); on event-driven `ColmenaConsolidada` (627 files, 74 files linked across FastAPI + NATS, N=30), MRR moved `0.1940 → 0.2023` ($\Delta$ `[+0.0000, +0.0250]`, `R@8` `+0.42 pp` `[+0.00, +1.25]`, `F1` `-0.08 pp` `[-1.50, +1.17]`, only `5/30` queries changed). Positive directionally for event-driven backends, but CI includes `0`, so not promoted into default `rank_file_impact`.
3. **Test Selection (`select_tests`) — Scaled Paired Fault-Injection Benchmark (N = 27 Real Faults, Bootstrap 95% CI):**
   Evaluated on **27 real single-file faults** (top-level functions + class methods across `core/`, `infra/`, `app/`) injected into isolated temporary copies of `colmena-mcp` (`scripts/benchmark_test_selection.py`, 69 total test files, ground truth = actual failing test files under full `pytest`). Dynamic per-test contexts generated via `pytest --cov-context=test` + `coverage json --show-contexts -o data/coverage_contexts.json` (91 source files mapped):

   | Strategy | Mean Suite Reduction (95% CI) | Fault Detection Rate (95% CI) | Bug-Revealing Test Recall (95% CI) |
   |---|---:|---:|---:|
   | `naive_convention` *(fallback to full suite on miss)* | 36.3% `[18.1%, 54.4%]` | 96.3% `[88.9%, 100%]` (26/27) | 86.7% `[74.0%, 94.6%]` |
   | `graph_static` *(AST 2-hop + calls + convention)* | **92.2%** `[90.1%, 94.2%]` | 85.2% `[70.4%, 96.3%]` (23/27) | 64.3% `[54.9%, 71.3%]` |
   | **`graph_plus_observed` *(AST + `--cov-context=test`, 91 files)*** | **91.7%** `[89.4%, 93.8%]` | **88.9%** `[74.1%, 100%]` (24/27) | **71.4%** `[63.4%, 78.0%]` |

   *Honest failure analysis:* Across all 27 faults, **24/24 (100%)** of faults with at least one in-process test were detected by `graph_plus_observed` while running only ~5.7 of 69 test files (**91.7% reduction**). All **3 missed faults** (`test_selector.py`, `regression_detector.py`, `agent_governor.py`) were covered exclusively by `tests/test_fire_suite_e2e.py` (which executes code inside spawned child subprocesses; opt-in `scripts/cov_subprocess/sitecustomize.py` is provided for `COVERAGE_PROCESS_START` tracing in CI).
   - **Line / Diff-Hunk Granularity (`hunk_plus_observed`, `changed_lines` + `load_line_coverage_from_json`):** Paired evaluation on **N = 27** fault-revealing mutations in `colmena-mcp` (`22/27` narrowed to exact line-covering tests; *run on the post-Bloque-1 snapshot where direct in-process unit tests cover all 27 target modules, so both paired arms `graph_plus_observed` at `91.4%` reduction and `hunk_plus_observed` at `97.5%` achieved `27/27` fault detection — unlike the earlier `24/27` pre-unit-test table above*) raised mean suite reduction from **`91.4%` → `97.5%` (+6.1 pp)** while sustaining **`27/27 (100.0%)` Fault Detection Rate** (`40.46%` bug-revealing test recall vs `67.69%` for file-level `graph_plus_observed`). *Tradeoff:* `hunk_plus_observed` excels for fast inner-loop TDD (1–3 surgical test files per edited function), whereas file-level `graph_plus_observed` catches broader downstream integration tests for pre-commit/CI gates. **Reproducibility status:** this was an exploratory paired evaluation before the fourth strategy arm was integrated into `scripts/benchmark_test_selection.py`. It is retained for history only and is superseded by the baseline-subtracted Phase-2 result below (`94.4%` hunk reduction on the canonical 40-commit drift population).

---

## System-Efficiency Benchmark (#1) — Latency, RAM, Disk, Cold vs Incremental

Implemented by ``scripts/benchmark_system_efficiency.py``, with shared reproducibility helpers in [`scripts/benchmark_support.py`](scripts/benchmark_support.py). The benchmark is offline, $0 LLM, and copies the repository into a temporary snapshot before any index mutation.

### Method (measured separately — not conflated)

- **`cold_ontology_build`:** `build_ontology()` in a fresh child process (`PYTHONDONTWRITEBYTECODE=1`, `PYTHONHASHSEED=0`); reports both library time and full process wall time.
- **`cold_db_index`:** `scripts/initialize_and_index.py` writing a fresh LadybugDB.
- **Query latency:** `rank_file_impact()` plus file-level and hunk-level `select_tests_for_changes()` over deterministic low/medium/high fan-out targets, with pooled and per-target statistics.
- **`incremental_reindex`:** identical single-function add/restore workloads on three source files after a warm DB; each restore is untimed and the final DB must match a fresh full build exactly.
- **`blue_green_publish`:** production `publish_blue_green()` path seeded with a full active `core.lbug` baseline on every repeat (copy + reindex + checkpoint + atomic pointer swap), with copy/reindex/checkpoint/swap timings and exact published-graph parity.
- **Resources:** cross-platform peak RSS sampling plus DB/WAL/shadow bytes.
- **Correctness:** exact node and relation sets for `FUNCTION_CALLS`, separate `CONTAINS_FUNCTION`/`CONTAINS_CLASS`, `BELONGS_TO_MODULE`, `DEPENDS_ON`, and `IMPORTS_FILE`, using qualified symbol identities and unique `(from,to,type)` semantics.

Here, **cold means a fresh process or a fresh database, not a flushed OS cache**. The warm parent has already built one ontology before the child repeats. The RSS column is the median of each run's sampled peak RSS, not the maximum across runs.

### Canonical Phase-1 baseline — 2026-12-14 (commit `ea5ee0f`, clean tree)

Measured from a clean checkout state with `schema_version=2`, `measurement_contract_version=colmena-system-efficiency-v2`, `dirty=false`, and source-tree SHA-256 `e2c00b01e1f11728b8af25d145fd48ca2d20a1e7393a6d5fc9e0d5d381db2791`.

Snapshot: **235 `.py` files** (157 source + 78 tests), **2,187 nodes**, **4,441 unique relations**. Qualified identities now cover methods, nested functions, and async functions, so these counts are not directly comparable with the older collision-affected graph.

```powershell
python scripts/benchmark_system_efficiency.py --repo . --cold-repeats 3 --db-cold-repeats 2 --incremental-repeats 10 --blue-green-repeats 2 --query-iterations 100 --max-targets 6 --cochange --cov-json data/coverage_contexts.json --out benchmark-results/system_efficiency_phase1_clean.json
```

| Unit | Samples | p50 | p95 / p99 | Median per-run peak RSS | Disk / snapshot |
|---|---:|---:|---:|---:|---:|
| Fresh-process `build_ontology()` | 3 | **1,020.4 ms** | 1,050.9 / 1,050.9 ms | 62.0 MiB | — |
| Fresh child wall time | 3 | 1,465.6 ms | 1,498.0 / 1,498.0 ms | — | — |
| Fresh LadybugDB index | 2 | **18,945.7 ms** | 19,206.6 / 19,206.6 ms | 680.6 MiB | 9.2 MiB |
| `rank_file_impact()` | 600 | **6.86 ms** | 27.53 / 28.28 ms | — | — |
| File-level `select_tests_for_changes()` | 600 | **4.55 ms** | 25.12 / 25.87 ms | — | — |
| Hunk-level `select_tests_for_changes()` | 600 | **0.285 ms** | 0.300 / 0.308 ms | — | — |
| Coverage contexts load (first parse) | 1 | 69.9 ms | — | — | — |
| Co-change matrix load | 1 | 150.7 ms | — | — | — |
| Incremental `reindex_file()` + untimed restore | 30 | **501.3 ms** | 581.4 / 697.8 ms | 299.2 MiB | 21.7 MiB |
| `publish_blue_green()` from full active baseline | 2 | **601.2 ms** | 730.9 / 730.9 ms | 317.0 MiB | 14.4 MiB active; 9.2 MiB copied |

| KPI | Value | Target | Result |
|---|---:|---:|---|
| `CODE_ONTOLOGY_REBUILD` | 1.051 s | <10 s | **PASS** |
| `RANK_FILE_IMPACT_P95` | 27.532 ms | <100 ms | **PASS** |
| `SELECT_TESTS_P95` | 25.121 ms | <100 ms | **PASS** |
| `SELECT_TESTS_HUNK_P95` | 0.300 ms | <100 ms | **PASS** |
| `ONTOLOGY_INCREMENTAL_REINDEX_P95` | 0.581 s | <1 s | **PASS** |

The fresh/incremental comparison remains an operational mixed-pipeline comparison, not an equivalence-by-latency claim. The evidence for equivalence is the parity contract below.

### Canonical correctness: cold, incremental restore, and Blue-Green

| Node / relation set | In-memory graph | Cold DB | Incremental restored | Blue-Green published | Result |
|---|---:|---:|---:|---:|---|
| `CodeFile` | 235 | 235 | 235 | 235 | **PASS** |
| `CodeFunction` | 1,611 | 1,611 | 1,611 | 1,611 | **PASS** |
| `CodeClass` | 335 | 335 | 335 | 335 | **PASS** |
| `CodeModule` | 6 | 6 | 6 | 6 | **PASS** |
| `FUNCTION_CALLS` | 1,551 | 1,551 | 1,551 | 1,551 | **PASS** |
| `CONTAINS_FUNCTION` | 1,611 | 1,611 | 1,611 | 1,611 | **PASS** |
| `CONTAINS_CLASS` | 335 | 335 | 335 | 335 | **PASS** |
| `BELONGS_TO_MODULE` | 235 | 235 | 235 | 235 | **PASS** |
| `DEPENDS_ON` | 249 | 249 | 249 | 249 | **PASS** |
| `IMPORTS_FILE` | 460 | 460 | 460 | 460 | **PASS** |

All comparisons are exact canonical sets, not count-only checks. Raw and unique `FUNCTION_CALLS` are both 1,551 (`duplicate_occurrences_collapsed=0`). The legacy `call_count` property is not interpreted as measured multiplicity. Incremental checks also passed `all_restores_passed=true`, `mutation_functions_removed=true`, and final function delta `0`.

Both Blue-Green repeats copied the complete active baseline (`copied_active=true`, `copy_bytes=9,670,656`) and published exact graph parity. Example timing decomposition: copy `3.3 ms`, reindex `609.5 ms`, checkpoint `115.1 ms`, pointer swap `1.4 ms`; the second repeat measured `516.4 ms` reindex and `79.2 ms` checkpoint.

The Level-2 ranking gate was rerun on the same code because qualified IDs and async indexing change the graph: **235 files, N=44 commits, `BLAST_RADIUS_1HOP_F1=0.1512` vs target `0.15` — PASS** (`micro_recall=0.2977`, `commit_hit_rate=0.8636`). Preserving the prior deterministic lexical-resolution order avoided a small initial F1 regression without hiding async symbols or weakening the threshold.

*Statistical note:* cold/DB/Blue-Green p95/p99 values are maxima at N=3/N=2/N=2 and are not stable tail estimates. Query distributions have 600 pooled samples and are also reported per target in the JSON; incremental has 30 samples. The nightly job uses larger repeat counts and uploads the report plus same-revision coverage contexts.

### Quiet rerun — 2026-12-15 (commit `71ade74`, clean tree, after stopping stale background work)

A second clean run was executed on a quieter host state after the stale `post_commit_reindex.py` process was stopped. No Python process was consuming >0.1 CPU during the 3-second precheck; OS-cache state remains uncontrolled.

```powershell
python scripts/benchmark_system_efficiency.py --repo . --cold-repeats 3 --db-cold-repeats 2 --incremental-repeats 10 --blue-green-repeats 2 --query-iterations 100 --max-targets 6 --cochange --cov-json data/coverage_contexts.json --out benchmark-results/system_efficiency_phase5_quiet.json
```

Snapshot grew to **244 `.py` files**, **2,310 nodes**, and **4,709 unique relations**.

| Metric | 2026-12-15 quiet rerun |
|---|---:|
| Fresh-process `build_ontology()` p50 / p95 | 789.4 / 790.8 ms |
| Fresh child wall p50 / p95 | 1,169.7 / 1,174.2 ms |
| Fresh LadybugDB p50 / p95 | 20,322.3 / 20,548.1 ms |
| `rank_file_impact()` p95 | 17.608 ms |
| File-level `select_tests_for_changes()` p95 | 15.531 ms |
| Hunk-level `select_tests_for_changes()` p95 | 0.347 ms |
| Incremental `reindex_file()` p95 | 501.9 ms |
| `publish_blue_green()` p95 | 659.2 ms |
| Peak RSS, cold DB | 711.7 MiB |
| Cold DB snapshot size | 9.5 MiB |

KPIs PASS:

| KPI | Value | Target |
|---|---:|---:|
| `CODE_ONTOLOGY_REBUILD` | 0.791 s | <10 s |
| `RANK_FILE_IMPACT_P95` | 17.608 ms | <100 ms |
| `SELECT_TESTS_P95` | 15.531 ms | <100 ms |
| `SELECT_TESTS_HUNK_P95` | 0.347 ms | <100 ms |
| `ONTOLOGY_INCREMENTAL_REINDEX_P95` | 0.502 s | <1 s |

Correctness parity remained PASS for cold DB, restored incremental, and Blue-Green. Both Blue-Green samples copied the full active baseline (`9,936,896` bytes) and published exact relation parity.

### Historical local baseline — 2026-12-13 (pre-`b833bba` working snapshot, 229 `.py`, 1,430 nodes, 2,726 edges)

These values were measured on a dirty snapshot based on `fd182bc` before the later graph-diagnostics tools were committed. They are **not a canonical baseline for the current HEAD** and must not be compared directly with the later 234-file scale results below. A clean-snapshot baseline will replace this historical record after the parity and measurement-contract fixes in the next phase.

Command:

```powershell
python scripts/benchmark_system_efficiency.py --repo . --cold-repeats 3 --db-cold-repeats 2 --incremental-repeats 20 --blue-green-repeats 2 --query-iterations 100 --max-targets 6 --cochange --cov-json data/coverage_contexts.json --out benchmark-results/system_efficiency_head.json
```

| Unit | p50 | p95 / p99 | Median per-run peak RSS | Disk / snapshot |
|---|---:|---:|---:|---:|
| Fresh-process `build_ontology()` | **619.7 ms** | 713.2 / 713.2 ms | 60.7 MiB | — |
| Fresh child wall time | 1,126.8 ms | 1,169.1 / 1,169.1 ms | — | — |
| Fresh LadybugDB index | **11,337.9 ms** | 30,194.3 / 30,194.3 ms | 519.5 MiB | 9.1 MiB |
| `rank_file_impact()` | **3.20 ms** | 6.08 / 9.57 ms | — | — |
| `select_tests_for_changes()` | **1.30 ms** | 5.05 / 7.88 ms | — | — |
| Coverage contexts load | 68.9 ms | — | — | — |
| Incremental `reindex_file()` | **340.8 ms** | 493.8 / 571.1 ms | 288.5 MiB | 19.7 MiB |
| `publish_blue_green()` | **368.3 ms** | 408.6 / 408.6 ms | 275.5 MiB | 8.6 MiB |

KPIs recorded by the harness:

| KPI | Value | Target | Result |
|---|---:|---:|---|
| `RANK_FILE_IMPACT_P95` | 6.079 ms | <100 ms | **PASS** |
| `SELECT_TESTS_P95` | 5.045 ms | <100 ms | **PASS** |
| `ONTOLOGY_INCREMENTAL_REINDEX_P95` | 0.4938 s | <1 s | **PASS** |

On this snapshot, incremental `reindex_file()` p95 uses **4.4%** of the fresh DB index p50; median incremental uses **3.0%**. Query latency is **16.5×**–**19.8×** below the 100 ms p95 target. This is a mixed-pipeline, mixed-percentile operational comparison, not an equivalence proof. The limited incremental check passed (`all_gates_passed=true`, expected vs observed function delta matched), but full relation parity did not pass or was not measured as described below.

### Historical correctness cross-check: cold DB vs in-memory graph

The historical report separated latency from semantic parity, but only compared counts. On that snapshot:

| Entity / relationship | In-memory graph | Cold LadybugDB | Parity |
|---|---:|---:|---|
| `CodeFile` | 229 | 229 | **PASS** |
| `CodeFunction` | 861 | 861 | **PASS** |
| `CodeClass` | 334 | 334 | **PASS** |
| `CodeModule` | 6 | 6 | **PASS** |
| `BELONGS_TO_MODULE` | 229 | 229 | **PASS** |
| `DEPENDS_ON` | 242 | 242 | **PASS** |
| `FUNCTION_CALLS` | 559 raw / 547 unique pairs | 547 | **PENDING exact set comparison** |
| `IMPORTS_FILE` | 440 | absent / `null` | **FAIL** |

The 12-call delta is explained by duplicate call occurrences in the in-memory list being collapsed by LadybugDB `MERGE`; it is **not evidence that 12 distinct call relations were lost**. The same identity issue is more visible in containment (`1,256` raw `defined_in` edges for `861` functions plus `334` classes), because current function IDs do not encode class or nested scope. Exact canonical relation-set parity, a defined `call_count` policy, and qualified symbol identities remain follow-up work.

This is why the benchmark does **not** present the incremental LadybugDB path as an equivalent accelerated version of `build_ontology()` for `rank_file_impact()` or `select_tests_for_changes()`: entity counts match, but `IMPORTS_FILE` is not persisted and relation-set/multiplicity parity has not yet been enforced.

### Exploratory Scale Latency & Coverage Drift (superseded by canonical harnesses below)

These operational checks were run with ad hoc local commands before the Phase-1/2 harnesses existed. They use different snapshots and metric definitions from the historical baseline above; the figures are useful as hypotheses and directional evidence, **not as one canonical comparable series**. `cold_ast` refers to a complete `build_ontology()` operation, not parser-only AST extraction. The drift figures are superseded by the source-bound Phase-2 protocol below; the scale matrix remains follow-up work.

- **Multi-scale AST & Incremental Reindex Latency:**
  - `colmena-mcp` (234 files, 2,781 edges): `cold_ast = 476.6 ms`, `incremental_reindex_med = 207.9 ms`
  - `fastapi/typer` (643 files, 7,535 edges): `cold_ast = 663.5 ms`, `incremental_reindex_med = 430.2 ms`
  - `synthetic-1500` (1,500 files, 5,925 edges): `cold_ast = 443.6 ms`, `incremental_reindex_med = 179.7 ms`
- **Coverage Drift (`data/coverage_contexts.json` staleness on `colmena-mcp`, 91 covered files):**
  - `0` commits stale (`0` changed): `file_obs_recall = 100.00%`, `hunk_line_recall = 100.00%`, `hunk_fallbacks = 0/91`
  - `10` commits stale (`16` changed): `file_obs_recall = 100.00%`, `hunk_line_recall = 98.90%`, `hunk_fallbacks = 0/91`
  - `20` commits stale (`47` changed): `file_obs_recall = 100.00%`, `hunk_line_recall = 98.90%`, `hunk_fallbacks = 6/91`
  - `40` commits stale (`94` changed): `file_obs_recall = 99.18%`, `hunk_line_recall = 96.70%`, `hunk_fallbacks = 20/91`
  - *Exploratory operational hypothesis:* the selector uses exclusive hunk-only tests when an exact line hit exists; otherwise it combines file-level observed coverage with static AST signals. Regenerating `coverage_contexts.json` every **15–20 commits** (or nightly in CI) is a candidate rule, not yet a validated CI policy. The drift harness must clarify the eligible-file denominator (the reported `20/91` fallbacks coexist with 94 changed files) and validate end-to-end fault detection, not just mapping recall.

### Honest limitations

1. This is a **historical local Windows baseline on 229 files**, not yet the external 200/1,000/5,000-file matrix or a clean-current-HEAD measurement.
2. Fresh-process p95 comes from only 3 repeats, fresh DB p95 from 2 repeats, and Blue-Green p95 from 2 repeats. At those sample sizes nearest-rank p95/p99 equals the maximum observation; they are reported for completeness, not as stable tail estimates.
3. The second fresh DB repeat was much slower than the first (`11.3 s` → `30.2 s`), so the p95 is a conservative upper bound for this local run, not a stable OS-cache-controlled measurement.
4. Query p95 is measured from 600 pooled samples, but query targets are heterogeneous and per-target distributions are not yet reported.
5. `IMPORTS_FILE` is reported as absent / `null` because the current LadybugDB schema/writer does not persist that edge. This is a faithful coverage gap, not a benchmark artifact.
6. `FUNCTION_CALLS` compares 559 raw occurrences with 547 unique persisted pairs. The 12-row delta is duplicate collapsing; the next phase must compare exact sets and define multiplicity instead of treating it as a failed relation-count gate.
7. The incremental report proves only its intended function-count mutation. Its final DB has `CodeModule=18` vs `6`, `FUNCTION_CALLS=483` vs `547`, and `DEPENDS_ON=259` vs `242`; full semantic parity after restore/reindex is still unverified.
8. The first Blue-Green sample initializes `blue_green_base.lbug` but the production resolver finds no `core.active`/`core.lbug`, so it starts from an empty DB rather than copying the full baseline. Subsequent samples copy only the previously published partial DB; the current Blue-Green timing is therefore not a validated full-active-DB copy baseline.
9. `build_ontology()` remains cold-only in the in-memory query path; the incremental LadybugDB path is measured separately and does not yet serve `rank_file_impact()`.
10. At the time of that historical run, `data/coverage_contexts.json` was untracked and unbound to a source commit. Phase 2 replaces this with a generated JSON + manifest contract and CI artifacts.

---

## Coverage Drift Benchmark (#2) — Freshness and End-to-End Selection

Implemented by ``scripts/benchmark_coverage_drift.py`` and [`scripts/generate_coverage_contexts.py`](scripts/generate_coverage_contexts.py), with the four-arm fault harness in ``scripts/benchmark_test_selection.py``. Everything is offline, deterministic, and $0 LLM.

### Protocol and provenance

- Historical baseline: commit `5c346f4ece95d7a96ac5b05189fc677ca03bf434` (`HEAD~40` relative to the Phase-1 canonical `f076685`).
- Baseline suite: **479 tests passed** before generating coverage; **86 source files** have usable per-test line contexts.
- The generator records pre-generation and post-generation Git state separately, source-tree hash, coverage JSON SHA-256, dependency versions, generation command, and coverage-config fallback. Generated JSON and manifest are ignored artifacts, not committed source.
- First-parent commit ages `0/10/20/40`; changed files and changed lines come from `git diff -U0` against that exact baseline.
- The mapping proxy uses explicit denominators and 1,000 file-cluster bootstrap resamples. It is **not** a mutation or fault-detection score.

Metric definitions:

- `file_mapping_recall` = changed files present in the stale map / all changed non-deleted Python files.
- `hunk_file_recall` = eligible changed files with at least one covered changed line / mapped changed files with changed lines.
- `changed_line_recall` = covered changed lines / changed lines in hunk-eligible files.
- `hunk_fallback_rate` = eligible changed files without an exact line hit / hunk-eligible files.

### Canonical mapping results

| Age | Changed files | File-mapped | Hunk-eligible | Hunk fallbacks | File mapping recall | Hunk file recall | Changed-line recall | Fallback rate (95% CI) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0 | 0 | 0 | 0 | 100% | 100% | 100% | 0% |
| 10 | 34 | 20 | 20 | 8 | 58.82% | 60.00% | 30.91% | **40.00%** `[18.75%, 61.90%]` |
| 20 | 67 | 28 | 28 | 7 | 41.79% | 75.00% | 19.29% | **25.00%** `[9.68%, 41.94%]` |
| 40 | 94 | 32 | 32 | 9 | 34.04% | 71.88% | 27.29% | **28.13%** `[12.90%, 44.12%]` |

Under pre-registered proxy thresholds (`file_mapping_recall >= 95%`, `hunk_fallback_rate <= 10%`), the previous **15–20 commit refresh rule is not supported**. Freshness must be driven by commit age **and** changed-file/hunk volume; mapping recall alone does not establish whether static/file fallback still catches a fault.

### End-to-end selection under 40 commits of drift

The full fixed population was evaluated on commit `f076685` using the stale baseline coverage map. Each fault **replaces** a statement at its original line, preserving coverage line identity. The harness runs a pristine baseline, subtracts baseline-failing files, discovers full-suite ground truth, and then actually executes every selected suite in a fresh snapshot for each strategy.

- 27 existing targets attempted; 3 stale/nonexistent target names are explicitly reported.
- **26/27 faults evaluated**; `infra/orchestrator/intent_router.py::IntentResult.is_valid` had no new failure after baseline subtraction and remains visible rather than disappearing from accounting.
- Pristine baseline failure: `tests/test_fire_suite_e2e.py`, subtracted everywhere.
- **No selected-suite timeouts and no graph/hunk full-suite fallbacks.**

| Strategy | Actual fault detection | Bug-revealing test recall (95% CI) | Mean suite reduction (95% CI) |
|---|---:|---:|---:|
| `naive_convention` | 26/26 (100%) | 93.62% `[81.82%, 99.19%]` | 45.4% `[26.5%, 64.2%]` |
| `graph_static` | 26/26 (100%) | 79.79% `[75.00%, 88.37%]` | 89.4% `[86.5%, 92.2%]` |
| `graph_plus_observed` (file) | **26/26 (100%)** | **86.17%** `[81.67%, 94.92%]` | 88.9% `[86.1%, 91.8%]` |
| `hunk_plus_observed` | **26/26 (100%)** | **51.06%** `[31.25%, 80.56%]` | **94.4%** `[91.9%, 96.9%]` |

Paired hunk-minus-file deltas (1,000 resamples over the same fault indices):

- Fault detection: `0.0 pp` `[0.0, 0.0]` — both detect **26/26**.
- Suite reduction: **+5.5 pp** `[+2.8, +8.4]`.
- Bug-revealing test recall: **−35.11 pp** `[−53.64, −9.52]`.
- Hunk selected exactly one test file in **15/26** faults and narrowed the suite relative to file-level in **18/26**; no hunk arm required full-suite fallback.

This supersedes the earlier provisional `97.5%` hunk figure with an executable, baseline-subtracted result: hunk remains useful for the fast TDD loop, while file-level remains the broader pre-commit/CI option. These are synthetic statement-replacement faults, not yet the scaled AST mutation score of Benchmark #3.

### Refresh lifecycle and CI

- `python scripts/generate_coverage_contexts.py --repo . --out data/coverage_contexts.json` regenerates contexts plus `data/coverage_contexts.manifest.json`.
- `python scripts/benchmark_coverage_drift.py --repo . --coverage <baseline-json> --ages 0,10,20,40 --out benchmark-results/coverage-drift-proxy.json` reproduces the mapping table.
- Append `--execute-selection --workers 4` to run the complete fault population at each requested age; use `--fault-files core/cypher_guard.py` for a bounded smoke.
- Nightly CI creates the historical worktree, regenerates baseline coverage, runs the complete proxy and a real 0/40-commit selection smoke, validates provenance/accounting, and uploads reports plus the manifest.
- The full 27-fault-per-age run is available for scheduled/manual execution but is intentionally not a per-PR gate.

---

## Level-3 End-to-End Agent Benchmark (SWE-bench Style, 2 Arms)

Evaluates the exact same LLM agent (`gemini-3.1-flash-lite`, `temperature=0.0`, `max_steps=2`) solving **8 real bug-fix issues** injected into isolated temporary copies of `colmena-mcp` (`scripts/benchmark_e2e_level3.py`), verified by hidden `FAIL_TO_PASS` oracle tests:

- **Arm A (`baseline_grep_full_pytest`):** `grep` context localization + full `pytest tests/` verification loop.
- **Arm B (`colmena_impact_select_tests`):** Colmena `rank_file_impact` (`fused_idf` + `sibling_prior`) + `select_tests_for_changes` (`graph_plus_observed`).

| Metric | Arm A: `baseline_grep_full_pytest` | Arm B: **`colmena_impact_select_tests`** | Improvement | Paired Bootstrap 95% CI ($\Delta$) |
|---|---:|---:|---:|---|
| **Pass Rate** *(hidden oracle)* | 87.5% (7/8) | **87.5% (7/8)** | Equal *(0 regressions)* | — |
| **Total Wall-Clock Time** | 949.6s (118.7s / task) | **139.9s (17.5s / task)** | **6.8× faster (−85.3%)** | `[-120.1s, -72.0s]` (**significant**) |
| **Total Test Time (`pytest`)** | 880.1s (110.0s / task) | **85.3s (10.7s / task)** | **10.3× faster (−90.3%)** | `[-118.8s, -69.9s]` (**significant**) |
| **Total Tokens (`usageMetadata`)** | 41,962 (5,245 / task) | **29,750 (3,719 / task)** | **−29.1% tokens** | `[-2,553, -557]` (**significant**) |

*Note:* Both arms missed the exact same task (`issue_07_governor_budget_exhausted`, 255-line file truncated at `maxOutputTokens=2400`). No regressions were introduced by `select_tests`.

---

## External Validation & Regression Fixes (`ColmenaConsolidada`, `4d86687 → e680deb`)

Running Colmena in Shadow Mode against an external multi-service `src/`-layout repository (`ColmenaConsolidada`, `586` `.py` files, `colmena/src/colmena/...`) exposed two real bugs that were invisible on flat-layout repos, and verified both fixes with before/after measurements:

1. **Bug 1 (`src/`-layout blind spot):** `ontology_builder.py` indexed `colmena/src/colmena/config/di.py` as `colmena.src.colmena.config.di` instead of `colmena.config.di`, yielding **0 AST `IMPORTS_FILE` edges** across package boundaries.
2. **Bug 2 (`test_convention` slot starvation):** `rank_file_impact` matched `stem in fname` without capping, causing `memory.py` to fill 7 of 8 Top-8 slots with `tests/memory/*` and evict `memory_service.py` and `di.py`.

| Metric on `ColmenaConsolidada` | Before (`4d86687`) | After (`e680deb`) | Measured Delta |
|---|---:|---:|---|
| **AST Graph Edges** | 4,536 | **5,177** | **+641 real AST edges** |
| **A1 (`health.py`) `select_tests`** | 1 / 64 (`convention` 0.4) | **3 / 67 (95.5% red.)** | Catches `test_api_health.py` via **`direct_import` (0.95)** |
| **A2 (`memory.py`) Top-8 Recall / MRR** | 25% (1/4), MRR `0.125` | **75% (3/4), MRR `1.0`** | **+50 pts Recall@8** (`test_memory_stats_api.py` #1, `memory_service.py` #5, `config/__init__.py` #6) |

---

## External Open-Source Validation (`encode/httpx` & `fastapi/typer`, \$0 LLM)

To verify that Colmena does not overfit to internal repositories, we ran the exact same walk-forward ablation and fault-injection suites on two widely used open-source Python repositories:

### Level-2 Walk-Forward Impact Ablation (vs. `grep_top8`)

| OSS Repo | Strategy | MRR | Recall@5 | Recall@8 | Micro F1 | Paired $\Delta$ vs `grep_top8` (95% CI) |
|---|---|---:|---:|---:|---:|---|
| **`encode/httpx`** | `grep_top8` | 0.1920 | 15.87% | 18.34% | 19.02% | — |
| *(60 `.py`, N=30)* | `ast_idf_top8` | 0.3471 | 29.99% | 34.91% | 20.59% | — |
| | **`fused_idf_top8`** | **0.3859** | **30.23%** | **35.39%** | **20.99%** | **MRR `[+0.104, +0.350]`, R@8 `[+0.088, +0.373]`** *(also beats `ast_idf` significantly on MRR `[+0.004, +0.080]`)* |
| **`fastapi/typer`** | `grep_top8` | 0.0746 | 4.46% | 7.95% | 4.65% | — |
| *(643 `.py`, N=11)* | **`fused_idf_top8`** | **0.3607** | **26.29%** | **32.04%** | **16.53%** | **F1 `[+0.040, +0.182]`, MRR `[+0.154, +0.532]`, R@8 `[+0.150, +0.518]`** *(significant on all 3)* |

### Paired `select_tests` Fault-Injection on `encode/httpx` (31 test files, 54 mapped, 5 faults)

| Strategy | Fault Detection Rate | Bug-Revealing Test Recall | Mean Suite Reduction |
|---|---:|---:|---:|
| `naive_convention` | 80.0% `[0.40, 1.00]` | **7.1%** `[0.04, 0.10]` | 96.1% *(misses 93% of failing tests)* |
| `graph_static` | 80.0% `[0.40, 1.00]` | 61.4% `[0.18, 1.00]` | 40.6% |
| **`graph_plus_observed`** | **100.0%** `[1.00, 1.00]` **(5/5)** | **70.0%** `[0.32, 1.00]` | **34.8%** `[3.2%, 69.7%]` |

*Honest takeaway:* Because `httpx` is a tightly coupled core library (97% coverage where core modules like `_config.py` and `_urls.py` are exercised by ~65% of test files), `select_tests` shows **observed adaptive behavior**: suite reduction scales from 91.7% (modular multi-service repo) down to 34.8% while keeping **100% fault detection** — avoiding the catastrophic 7.1% recall of naive filename matching. This is an observed outcome across the two repositories, not a separately tuned mechanism.

---

### Root-caused CI defect: order-dependent call resolution in incremental reindex (2026-12-16)

The Level-2 `System-Efficiency Benchmark smoke` step failed on `ubuntu-latest` with
`incremental reindex integrity/parity check failed`, reporting `FUNCTION_CALLS`
`missing_in_db_count` and `extra_in_db_count` **equal** (47 on the runner) with
identical callers and different callees, while total edge counts matched
(`graph_count == db_count == 1788`). Equal missing/extra with equal totals is the
signature of *re-pointed* edges, not lost ones.

Reproduced locally by perturbing the candidate ordering in
`_function_lookups` (`infra/code_intel/incremental_indexer.py`): with the sort
reversed the same smoke fails with 2 missing / 2 extra. Naming the nodes shows
`ColmenaACPAgent.prompt` and `ColmenaACPAgent._build_gateway` calling `get` —
a bare name defined in **7 files** — resolved to `config/di.py` by the ontology
walk and to `infra/orchestrator/memory/cache.py` by the incremental path. The
47-edge runner variant is the incoming-edge case of the same mechanism, `initialize`
being defined in `app/acp_server.py`, `infra/adapters/ladybug_adapter.py` and
`infra/memory/rspm_sleep.py` with 47 callers.

Two contributing defects in `_capture_incoming_relations` / `_function_lookups`:

1. Incoming calls were captured by **callee name only**, so the exact edge identity
   was discarded before the file swap and re-derived afterwards.
2. Candidate pools were ordered by the **absolute** `f.path`, so the tie-break winner
   depended on the workspace location; ordering by the repo-relative `f.name`
   reproduces the ontology walk order on every machine.

**Not fixed in this commit, deliberately.** Both candidate fixes touch
`infra/code_intel/incremental_indexer.py`, which is one of the 27 source files pinned
by SHA-256 inside frozen population `175a2c35…`. Any real edit breaks
`--verify-only` with `source hash mismatch`, and per [ADR-004](docs/adr/ADR-004-deterministic-mutation-testing.md)
silently editing a pinned source file to make a gate pass is exactly what the frozen
population exists to prevent. Landing the fix requires the pre-registered decision to
re-version the population (new `population_sha256`, rebuilt from the same declared
quotas), after which v2/v3 scores are no longer directly comparable — which is why
this is recorded here instead of being pushed through.

`tests/test_phase1_graph_parity.py::test_incremental_preserves_edge_identity_under_name_collision`
locks the invariant so the future fix is protected; it is documented as an invariant
lock rather than a bug-catcher, because both resolutions use the same ascending order
and therefore agree on content alone.

**Resolution note (2026-12-16, post-MVP packaging):** the fix has since landed on
`master` (`fix(code-intel): preserve call-edge identity in incremental reindex`, plus
the same-transaction local-node lookup fix). The regression tests now live in
`tests/test_incremental_indexer_parity.py` and fail against the pre-fix code. The
frozen mutation population was left byte-for-byte untouched in the archived `lab/experiments` state; the
deferral above applied while that population and the benchmark harness still lived on
the product branch.

---

## Mutation Testing Benchmark (#3) — AST Mutants and Selector Preservation

Implemented by ``scripts/mutation_mutator.py``, ``scripts/benchmark_mutation_testing.py``, and ``scripts/aggregate_mutation_shards.py``, with the pre-registered policy in [`ADR-004`](docs/adr/ADR-004-deterministic-mutation-testing.md). The benchmark is offline, $0 LLM, and uses only stdlib AST mutation.

### Method

- Mutations replace one expression inside a function or method using UTF-8 byte ranges; the rest of the file is preserved, including line numbers.
- Operators include boolean and/or/not, comparison boundary/equality/identity/membership, arithmetic sign/scale, boolean/int/float constants, and conditional-expression swaps.
- The population is frozen in ``benchmarks/mutation_manifest.json`` before execution: 150 mutants, 26 source files, max 8 mutants/file, max 20% per operator, 100 covered-statement mutants and 50 exact-uncovered mutants.
- A second, reviewed population is frozen in ``benchmarks/mutation_manifest_v2.json``: 240 mutants, max 15 mutants/file, 210 covered-statement and 50 exact-uncovered mutants, with explicit per-operator quotas replacing the uniform 20% cap. Quotas are declared in the source before any mutant is executed.
- Source and coverage artifacts are hashed; hash mismatch yields `STALE_POPULATION`.
- Pristine baseline runs twice or from a reproducible reusable baseline; baseline failures are subtracted.
- Full pytest is the kill oracle. File and hunk outcomes are projected and audited by actual selected-suite execution; audit disagreement fails acceptance.
- Clustered bootstrap resamples source files, not independent mutants.
- The oracle ignores the known recursive benchmark-harness tests and the ignored migration handshake test; ignored files are recorded in reports.

Reproduction:

```bash
python scripts/benchmark_mutation_testing.py --repo . --verify-only
python scripts/benchmark_mutation_testing.py --repo . --baseline-only --pytest-workers 4 --baseline-out benchmark-results/mutation-shards/mutation-baseline.json
python scripts/benchmark_mutation_testing.py --repo . --shards 15 --shard-index 0 --workers 2 --pytest-workers 4 --baseline-json benchmark-results/mutation-shards/mutation-baseline.json --bootstrap 0 --audit-count 1 --progress benchmark-results/mutation-shards/progress-shard-000.jsonl --out benchmark-results/mutation-shards/mutation-shard-000.json
python scripts/aggregate_mutation_shards.py --repo . --shard-dir benchmark-results/mutation-shards --bootstrap 10000 --require-complete --out benchmark-results/mutation-testing.json
```

### Canonical result — 2026-12-14, commit `2ad1632`

Complete population: **150/150**, no missing or duplicate IDs.

**Population refreshed 2026-12-15 after the reindex optimization.** The source hash of `infra/code_intel/incremental_indexer.py` changed, so the 2026-12-14 result is retained as history only and its verdict does not apply to the current manifest. The refreshed population was then executed fully; its result is recorded below.

| Gate / Metric | Result | Threshold | Status |
|---|---:|---:|---|
| Full mutation score | **0.3267** | ≥0.70 | **FAIL** |
| Full-suite killed | **49/150** | ≥100 | **FAIL** |
| Scorable mutants | **150** | ≥145 | **PASS** |
| Invalid / timeout | 0 / 0 | ≤1 / ≤1 | **PASS** |
| File clusters | **26** | ≥20 | **PASS** |
| Non-exception kills | **39** | ≥70 | **FAIL** |
| File kill recall | **1.000** | ≥0.95 | **PASS** |
| Hunk kill recall | **0.857** | ≥0.90 | **FAIL** |
| Hunk score deficit vs file | **0.0467** | ≤0.05 | **PASS** |
| Hunk reduction gain | **+7.57 pp** | ≥5 pp | **PASS** |
| Hunk-minus-file lower CI | **−0.0816** | ≥−0.05 | **FAIL** |
| Projection audit mismatches | **0** | 0 | **PASS** |

| Arm | Killed | Mutation score | Mean suite reduction | Fallbacks |
|---|---:|---:|---:|---:|
| Full oracle | 49/150 | 0.3267 | — | — |
| File selector | 49/150 | 0.3267 | 88.29% | 0 |
| Hunk selector | 42/150 | 0.2800 | 95.86% | 0 |

The hunk-minus-file observed differences were recall **−14.3 percentage points** (7 of 49 killed mutants missed) and suite reduction **+7.57 pp**; the reduction CI was positive, but the mutation-score noninferiority CI lower bound remained below the pre-registered threshold.

### Operator weakness visible in the result

| Operator family | Killed | Mutation score |
|---|---:|---:|
| `BOOL_NOT_DROP` | 9/11 | 81.8% |
| `ARITH_SCALE` | 6/14 | 42.9% |
| `CMP_EQUALITY` | 4/11 | 36.4% |
| `CONST_INT` | 11/30 | 36.7% |
| `CONST_BOOL` | 2/8 | 25.0% |
| `CONST_FLOAT` | 3/20 | 15.0% |
| `ARITH_SIGN` | 2/14 | 14.3% |
| `CMP_BOUNDARY` | 1/10 | 10.0% |

### Refreshed result — 2026-12-15, commit `eace2c0`

Complete population: **150/150**, no missing or duplicate IDs, 0 invalid, 0 timeout.

| Gate / Metric | Refreshed result | Threshold | Status |
|---|---:|---:|---|
| Full mutation score | **0.3267** | ≥0.70 | **FAIL** |
| Full-suite killed | **49/150** | ≥100 | **FAIL** |
| Scorable mutants | **150** | ≥145 | **PASS** |
| Invalid / timeout | 0 / 0 | ≤1 / ≤1 | **PASS** |
| File clusters | **26** | ≥20 | **PASS** |
| Non-exception kills | **39** | ≥70 | **FAIL** |
| File kill recall | **1.000** | ≥0.95 | **PASS** |
| Hunk kill recall | **0.878** | ≥0.90 | **FAIL** |
| Hunk score deficit vs file | **0.040** | ≤0.05 | **PASS** |
| Hunk reduction gain | **+3.15 pp** | ≥5 pp | **FAIL** |
| Hunk-minus-file lower CI | **−0.0736** | ≥−0.05 | **FAIL** |
| Projection audit mismatches | **0** | 0 | **PASS** |

| Arm | Killed | Mutation score | Mean suite reduction | Fallbacks |
|---|---:|---:|---:|---:|
| Full oracle | 49/150 | 0.3267 | — | — |
| File selector | 49/150 | 0.3267 | 87.99% | 0 |
| Hunk selector | 43/150 | 0.2867 | 91.14% | 7 |

The refreshed run kept the same full-suite power (`49/150`), while hunk selection improved kill recall (`0.857 → 0.878`) but lost reduction gain (`+7.57 → +3.15 pp`) because 7 mutants fell back from hunk to broader selection. File selection still did not miss any full-suite kill. The hunk misses were concentrated in `infra/code_intel` (`ast_parser.py`, `impact_analyzer.py`, `ontology_builder.py`), `infra/memory/rspm_sleep.py`, and `infra/policy/agent_governor.py`.

### Verdict and follow-up

**Verdict: `INSUFFICIENT_POWER`.** The refreshed population was not enlarged after seeing outcomes. The initial frozen population is dominated by constant-heavy mutants and weak boundary/arithmetic operators; a reviewed population redesign is required before any mutation-score promotion decision.

The file-level selector did not lose any full-suite kill in this population (`kill_recall = 1.0`). Hunk selection improved suite reduction by **+7.57 pp**, but missed 7 of 49 killed mutants and did not meet the pre-registered noninferiority CI. Under ADR-004, hunk remains useful for fast local narrowing but is **not promoted as a standalone CI gate**.

In the refreshed population, file selection again lost zero full-suite kills, but hunk selection missed 6 of 49 and its reduction gain fell to **+3.15 pp**. The refreshed verdict remains `INSUFFICIENT_POWER`.

### Reviewed population v2 — executed 2026-12-15, commit `c66edbc`

The v2 population was defined before execution and its acceptance thresholds were not changed after seeing outcomes:

- total: **240 mutants**
- max per file: 15
- observed covered stratum: 210
- exact-uncovered stratum: 50
- decision-bearing operators dominate the quota mix, while arithmetic and constant operators remain represented
- acceptance unchanged: `≥100` full-suite kills, `≥0.70` mutation score

Complete population: **240/240**, no missing or duplicate IDs, 0 invalid, 0 timeout, projection audit mismatches **0**.

| Gate / Metric | v2 result | Threshold | Status |
|---|---:|---:|---|
| Full mutation score | **0.4208** | ≥0.70 | **FAIL** |
| Full-suite killed | **101/240** | ≥100 | **PASS** |
| Scorable mutants | **240** | ≥145 | **PASS** |
| Invalid / timeout | 0 / 0 | ≤1 / ≤1 | **PASS** |
| File clusters | **26** | ≥20 | **PASS** |
| Non-exception kills | **82** | ≥70 | **PASS** |
| File kill recall | **1.000** | ≥0.95 | **PASS** |
| Hunk kill recall | **0.891** | ≥0.90 | **FAIL** |
| Hunk score deficit vs file | **0.0458** | ≤0.05 | **PASS** |
| Hunk reduction gain | **+3.11 pp** | ≥5 pp | **FAIL** |
| Hunk-minus-file lower CI | **−0.0819** | ≥−0.05 | **FAIL** |
| Projection audit mismatches | **0** | 0 | **PASS** |

| Arm | Killed | Mutation score | Mean suite reduction | Fallbacks |
|---|---:|---:|---:|---:|
| Full oracle | 101/240 | 0.4208 | — | — |
| File selector | 101/240 | 0.4208 | 87.61% | 0 |
| Hunk selector | 90/240 | 0.3750 | 90.72% | 16 |

**Verdict: `FAIL`.** The reviewed population raised measured power substantially (`0.3267 → 0.4208`; non-exception kills `39 → 82`) and now clears the absolute kill-count gate (`101 ≥ 100`), so the verdict is `FAIL` rather than `INSUFFICIENT_POWER`. The pre-registered `≥0.70` mutation-score gate is still unmet by a wide margin, and every hunk gate also fails: hunk missed 11 of 101 kills, its reduction gain stayed at **+3.11 pp**, and the lower 95% CI for hunk-minus-file remains **−0.0819**. File selection again lost zero full-suite kills.

| Operator | Killed / Scorable | Score |
|---|---:|---:|
| `BOOL_NOT_DROP` | 17/28 | 0.607 |
| `CMP_MEMBERSHIP` | 10/15 | 0.667 |
| `IFEXP_SWAP` | 6/10 | 0.600 |
| `ARITH_SCALE` | 14/25 | 0.560 |
| `CMP_IDENTITY` | 6/12 | 0.500 |
| `CMP_EQUALITY` | 15/30 | 0.500 |
| `BOOL_AND_OR` | 11/25 | 0.440 |
| `CONST_FLOAT` | 4/10 | 0.400 |
| `CONST_INT` | 7/20 | 0.350 |
| `CONST_BOOL` | 3/10 | 0.300 |
| `ARITH_SIGN` | 5/25 | 0.200 |
| `CMP_BOUNDARY` | 3/30 | **0.100** |

The operator mix confirms the diagnosis: the quota shift to decision-bearing operators worked where those operators are testable (`BOOL_NOT_DROP` 0.607, `CMP_MEMBERSHIP` 0.667, `IFEXP_SWAP` 0.600), but `CMP_BOUNDARY` remains nearly inert (3/30) even at a fixed 30-mutant quota. The remaining gap to 0.70 is therefore a test-suite assertion problem, not only a population-mix problem.

Under ADR-004 the hunk selector is still **not promoted as a standalone CI gate**: recall 0.891, reduction gain +3.11 pp, and a noninferiority CI that does not clear −0.05 in either population.

### Oracle-strengthened re-run — 2026-12-16, commit `ffcadd2`

The same frozen population (240 mutants, unchanged thresholds) was re-executed after the boundary-semantics tests were added. Complete population: **240/240**, 0 missing, 0 duplicates, 0 invalid, 0 timeout, projection audit mismatches **0**.

| Gate / Metric | v2 (before) | v3 (after) | Threshold | Status |
|---|---:|---:|---:|---|
| Full mutation score | 0.4208 | **0.5333** | ≥0.70 | **FAIL** |
| Full-suite killed | 101/240 | **128/240** | ≥100 | **PASS** |
| Scorable mutants | 240 | 240 | ≥145 | **PASS** |
| Invalid / timeout | 0 / 0 | 0 / 0 | ≤1 / ≤1 | **PASS** |
| File clusters | 26 | 26 | ≥20 | **PASS** |
| Non-exception kills | 82 | **104** | ≥70 | **PASS** |
| File kill recall | 1.000 | **1.000** | ≥0.95 | **PASS** |
| Hunk kill recall | 0.891 | **0.719** | ≥0.90 | **FAIL** |
| Hunk score deficit vs file | 0.046 | **0.150** | ≤0.05 | **FAIL** |
| Hunk reduction gain | +3.11 pp | **+3.90 pp** | ≥5 pp | **FAIL** |
| Hunk-minus-file lower CI | −0.0819 | **−0.2133** | ≥−0.05 | **FAIL** |
| Projection audit mismatches | 0 | 0 | 0 | **PASS** |

| Operator | v2 killed | v3 killed | v3 score |
|---|---:|---:|---:|
| `CMP_BOUNDARY` | 3/30 | **21/30** | 0.700 |
| `ARITH_SIGN` | 5/25 | 8/25 | 0.320 |
| `BOOL_NOT_DROP` | 17/28 | 18/28 | 0.643 |
| `ARITH_SCALE` | 14/25 | 16/25 | 0.640 |
| `CMP_EQUALITY` | 15/30 | 17/30 | 0.567 |
| `IFEXP_SWAP` | 6/10 | 6/10 | 0.600 |
| `CMP_MEMBERSHIP` | 10/15 | 10/15 | 0.667 |

**Verdict: `FAIL`.** Measured mutation score rose `0.4208 → 0.5333` (+0.1125) and kills rose `101 → 128` (+27). No previously killed mutant regressed to survived. The 95% bootstrap CI for the full score is `[0.453, 0.616]`, which does not reach the pre-registered `0.70` gate. `CMP_BOUNDARY` went from the worst operator in the population (0.100) to the strongest (0.700), which localises the original deficit exactly where the boundary tests were written.

**The hunk trade-off, reported rather than hidden.** All 27 new kills were produced by `tests/unit/test_boundary_semantics.py`. The file selector caught **27/27** of them; the hunk selector caught only **2/27**, so hunk recall fell `0.891 → 0.719`. The cause is data staleness, not a selector bug: hunk selection reads `data/coverage_contexts.json`, which was generated before `test_boundary_semantics.py` existed, so it has no line-level mapping for those tests. File selection still sees them through the AST import graph, which is why file recall stayed at `1.000`. Regenerating coverage contexts would change the manifest's coverage hash and therefore invalidate the frozen population, so it is a documented follow-up rather than a silent fix.

### Assertion-gap work — boundary semantics (2026-12-15)

The `CMP_BOUNDARY` and `ARITH_SIGN` survivors were treated as assertion gaps, not as population problems. ``tests/unit/test_boundary_semantics.py`` pins exact-boundary contracts in 15 modules (`>` vs `>=`, `<` vs `<=`, inclusive limits, window edges, measured elapsed time), and ``scripts/verify_test_kills_mutants.py`` verifies each new test against the exact frozen mutant it was written for.

Verification run (24 mutant/test pairs from `mutation_manifest_v2.json`, artifact `benchmark-results/mutation-kill-verification.json`):

| Outcome | Count | Notes |
|---|---:|---|
| Killed by the new test | **23** | Includes mutants that previously survived in the full run |
| Survived | **1** | `infra/engineering/ci_bridge.py:43` `len(parts) > 2` → `>= 2` |

The single survivor is a genuine equivalent mutant, not an assertion gap: `get_git_state()` wraps the whole parse in `try/except Exception`, so a two-field git log raises an `IndexError` that is swallowed and the timestamp falls back to the dataclass default — exactly the value the `len(parts) > 2` guard would have produced. The guard is redundant, and no observable behaviour distinguishes it.

Two operator facts recorded from the verification, because they change where effort should go:

- Selecting a mutant by line+operator is ambiguous when one line holds several same-operator mutants (`test_selector.py:204` holds three). The verifier accepts a mutant id for that case, and the documented workflow is to select by id whenever a line carries more than one candidate.
- `infra/ladybug/blue_green.py:158` has two mutants: the `ARITH_SIGN` flip (`perf_counter() - copy_started` → `+`) is killed by a duration-plausibility bound, but the `ARITH_SCALE` mutant (`* 1000.0` → `/ 1000.0`) is only killed by a test that makes the copy itself measurably slow, so the reported milliseconds are checked against the time the copy actually took.

### Second assertion pass — 2026-12-16

The 112 remaining survivors were triaged by operator into reachable assertion gaps and equivalent mutants. ``tests/unit/test_operator_semantics.py`` adds **47 tests** covering 21 verified target mutants across `graph_invariants`, `structural_invariants`, `benchmarks`, `impact_analyzer`, `claim_verifier`, `ontology_builder`, `coverage_analyzer`, `confidence_calibrator`, `contradiction_policy`, `writer_bus`, `semantic_cache`, `token_counter`, `degradation` and `ci_bridge`.

Verification outcome (artifact `benchmark-results/mutation-kill-verification-pass2.json`): **21 of 21 target mutants killed** by their test.

Two mutants were dropped as *practically equivalent* rather than left unproven, and are recorded here instead of being quietly omitted:

- `coverage_analyzer.py:70` (`"Stmts" in line and "Miss" in line and "Cover" in line` → `or`): a prose line carrying one keyword only causes the table to open one row early. The real header row is then consumed by the `int()` parse guard and dropped, so the resulting file set is identical either way. No input found in the coverage format separates the branches.
- `coverage_analyzer.py:84` (`cov_str != "-"` → `==`): unreachable in practice, because a dash in the `Miss` column fails `int(parts[2])` before the `Cover` column is evaluated.

These survive the full pytest oracle too, so the honest count of *reachable* survivors in this stratum is lower than 112. The full-suite re-run required to convert these verified kills into a measured score has not been executed yet.

### Honest projection after the two assertion passes — 2026-12-16

Measured score after pass 1 (v3, `mutation-testing-v3.json`): **`0.5333`** (128/240, verdict `FAIL`, gate `≥ 0.70`). The 21 pass-2 kills are individually verified against their exact frozen mutants (`mutation-kill-verification-pass2.json`), so the *expected* value after a full re-run is `128 + 21 ≈ 149/240 ≈ 0.62`. That is a **projection from verified kills, not a measured score**; the verdict remains `FAIL` until the complete 240-mutant run is executed on a stable tree. No threshold was moved to reach it.

### Working-tree restore and CI repair — 2026-12-16

`master` was restored to `19d7b71` after an in-flight restructuring by a second agent had left 151 staged deletions in the index; that work is preserved unmerged in a separate WIP branch (`671d44e`, not part of this product tree) and all published evidence (manifests, ADRs, `benchmark-results/`, coverage snapshot) is intact in git. Two CI defects found and fixed while doing it:

1. `tests/test_benchmark_scale.py::test_scale_dry_run_reports_current_target` resolved every manifest target, including the workstation-pinned external target `E:/lob-core`, so it failed with `FileNotFoundError` on `ubuntu-latest` — the sole failure (1 of 714) reddening CI since 2026-12-15. It now scopes to `only=["colmena-mcp"]`.
2. The mutation job verified `benchmarks/mutation_manifest.json` (v1, 150 mutants) by default, pinned coverage by an absolute workstation path that cannot resolve on Linux, and ran 15 sequential shards that would exceed the job timeout at 240 mutants. It now verifies `mutation_manifest_v2.json` against the **committed frozen snapshot** (`benchmarks/mutation_coverage_v2.json.gz`, byte-exact, SHA `3d6bd08d…`), runs 20 parallel matrix shards, and aggregates with `--require-complete`. Publication policy per [ADR-004](docs/adr/ADR-004-deterministic-mutation-testing.md): incomplete or errored evidence fails the job; a low score verdict is published as an artifact, not hidden and not a gate.

Local acceptance after the restore: ruff PASS, mypy PASS (128 files), **714 tests PASS**, `--verify-only` VERIFIED at population `175a2c35…` (240 mutants, 26 file clusters), LadybugDB rebuilt for `master` (2,436 nodes / 5,004 edges, invariant gate PASSED, Blue-Green published).

---

## Scale Matrix (Phase 4) — Pinned Multi-Repo System Efficiency

Implemented by ``scripts/benchmark_scale.py`` and ``benchmarks/scale_manifest.json``. Each target runs as an isolated child process, can be pinned to an exact commit, and inherits the same system-efficiency measurement contract. Sources are never mixed inside one result: complexity, latency, RSS, disk, and parity are attached per target.

The initial manifest intentionally disables coverage and co-change for the matrix, so current and future external targets are comparable without requiring a coverage artifact for every repository. Hunk file-level coverage KPIs remain in the Phase-1/5 system-efficiency runs.

```bash
python scripts/benchmark_scale.py --manifest benchmarks/scale_manifest.json --dry-run
python scripts/benchmark_scale.py --manifest benchmarks/scale_manifest.json --out benchmark-results/scale_matrix_current.json
```

### Pinned cross-repo run — 2026-12-15, `colmena-mcp` + `lob-core`

A second matrix ran with `lob-core` pinned at `4c983f4c7c18ef3401a2071a85a930cf9d771b65`.

| Target | Files | Nodes | Relations | Cold ontology p95 | Cold DB p95 | Incremental p95 | Blue-Green p95 | Parity |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `colmena-mcp` | 246 | 2,325 | 4,742 | 0.898 s | 19.218 s | 0.567 s | 0.687 s | cold/incremental/Blue-Green PASS |
| `lob-core` pre-fix | 444 | 4,191 | 7,918 | 2.736 s | 37.754 s | **1.021 s** | 0.935 s | cold/incremental/Blue-Green PASS |
| `lob-core` optimized | 444 | 4,191 | 7,918 | 2.318 s | 86.478 s | **0.880 s** | 0.934 s | cold/incremental/Blue-Green PASS |

KPIs:

| Target | `CODE_ONTOLOGY_REBUILD` | `RANK_FILE_IMPACT_P95` | `SELECT_TESTS_P95` | `ONTOLOGY_INCREMENTAL_REINDEX_P95` | Verdict |
|---|---:|---:|---:|---:|---|
| `colmena-mcp` | 0.898 s PASS | 10.414 ms PASS | 8.900 ms PASS | 0.567 s PASS | PASS |
| `lob-core` pre-fix | 2.736 s PASS | 62.277 ms PASS | 58.024 ms PASS | **1.021 s FAIL** | **FAIL** |
| `lob-core` optimized | 2.318 s PASS | 53.510 ms PASS | 52.128 ms PASS | **0.880 s PASS** | **PASS** |

This was a real cross-repo regression finding, not a mergeable metric: parity stayed clean on `lob-core`, but the incremental p95 crossed the 1 s target. The dominant target file was `strategies/router.py` around ~1.02 s per reindex.

Profiling found two avoidable costs: the target file was parsed twice per reindex, and every parameterized Cypher call re-prepared its statement. After caching statements per connection and removing the duplicate parse, incremental p95 moved from 1.021 s to **0.880 s** while parity stayed green. A third fix reduced the RSS sampler interval from 2 ms to 20 ms because the sampler itself added significant GIL contention for in-process reindex measurements.

The optimized cold DB p95 initially looked worse (86.478 s vs 37.754 s). A subsequent controlled 5-repeat run on `lob-core` resolved that as host noise:

| Cold DB repeats | p50 | p95 | p99 | max | Mean |
|---|---:|---:|---:|---:|---:|
| 5 | **36.496 s** | **43.909 s** | **43.909 s** | **43.909 s** | **37.712 s** |

So the isolated 86.478 s sample is not treated as an optimization regression. The cold DB timing remains host-sensitive and requires repeated runs before any claim.

The same 5-repeat targeted run used only one incremental sample per target, so its `ONTOLOGY_INCREMENTAL_REINDEX_P95 = 1.100 s` is not comparable to the 10-repeat optimized scale result and must not be read as a regression; the replicated optimization KPI remains `0.880 s PASS`.

`quant-harness` was also used as a small smoke target (6 Python files) and then replaced in the manifest by the more representative `lob-core` target.

### Operational graph freshness

MCP tools read the active LadybugDB pointer, while ontology tools build in memory. They can diverge if `core.active` points to a stale version. The reliable check is `get_system_health`: `ladybug_nodes` should equal the fresh ontology node count. `scripts/refresh_code_graph.py` now publishes a fresh cold graph to a new `core_v*.lbug`, checks it, atomically swaps `core.active`, and keeps old versions for rollback.

### Current pinned run — 2026-12-15, commit `5c72657`

Clean tree, repo `colmena-mcp`, no coverage/co-change parameters.

| Complexity / resource | Value |
|---|---:|
| Python files | 246 |
| Source / test files | 163 / 83 |
| Total LOC | 32,686 |
| Nodes / unique relations | 2,325 / 4,742 |
| Functions / classes / modules | 1,734 / 339 / 6 |
| Edges per file | 19.28 |
| LOC per file | 132.87 |
| Fresh `build_ontology()` p50 / p95 | 906.0 / 1,002.7 ms |
| Fresh LadybugDB p50 / p95 | 22,439.5 / 51,595.0 ms |
| Incremental `reindex_file()` p50 / p95 | 510.4 / 565.1 ms |
| Blue-Green p50 / p95 | 660.7 / 710.5 ms |
| Cold DB peak RSS | 733.0 MiB |
| Cold DB disk | 9.4 MiB |

Parity: cold DB, restored incremental, and Blue-Green all PASS. Blue-Green copied the full active baseline. KPIs `CODE_ONTOLOGY_REBUILD`, `RANK_FILE_IMPACT_P95`, `SELECT_TESTS_P95`, and `ONTOLOGY_INCREMENTAL_REINDEX_P95` all PASS. The file/hunk selector KPI is not part of this no-coverage matrix by design.

**Important host caveat:** cold LadybugDB p95 moved from ~20.5 s in the 2026-12-15 quiet rerun to ~51.6 s in this matrix. The code was clean in both runs, so the difference is not explained by a source change. This is why cold DB timing must not be treated as a stable OS-cache-controlled measurement, and why external Phase-4 comparisons should be made on repeated matrix runs, not on one local sample.

### Adding the next scale target

To add another repository, pin it and record its commit:

```json
{
  "name": "fastapi/typer",
  "kind": "external",
  "path": "infra/repositories/typer",
  "commit": "<exact-sha>",
  "coverage_json": ""
}
```

The manifest verifies that the repository HEAD equals the pinned commit before running. External targets still need their own pinned checkout; the repository currently has no external OSS checkout, so the published Phase-4 matrix remains current-repo only until another pinned target is added.

---

## Level-4 Longitudinal Memory Benchmark (RSPM — Experimental, [`ADR-002`](docs/adr/ADR-002-rspm-experimental-optional.md))

   - **Stage 1 — Deterministic Walk-Forward Replay (`scripts/benchmark_rspm_replay.py`, \$0 LLM, zero future leakage):**
     Replays real chronological `fix:` commits (`t_1 ... t_n`) comparing `no_memory` vs `flat_rag_memory` (raw Top-5 retrieval) vs `rspm_sleep` (`RSPMSleepEngine`, `min_occurrences=2`, `sleep_every=5`, AST `reconcile_with_core`):

     | Repo | Episodes | Arm | Recurrence Hit Rate | Mean Injected Tokens | Final Active Items | Stale Injection Rate |
     |---|---:|---|---:|---:|---:|---:|
     | `colmena-mcp` | 50 | `flat_rag_memory` | 100.0% | 53.66 | 50 | 0.00% |
     | | | **`rspm_sleep`** | 40.0% | **4.40 (-92%)** | **12 (-76%)** | **0.00%** |
     | `lob-core` | 120 | `flat_rag_memory` | 100.0% | 59.90 | 120 | 0.44% |
     | | | **`rspm_sleep`** | 59.3% | **7.07 (-88%)** | **19 (-84%)** | **0.00%** |
     | `lob_navigator` | 120 | `flat_rag_memory` | 100.0% | 51.46 | 120 | 0.00% |
     | | | **`rspm_sleep`** | 59.3% | **7.59 (-85%)** | **23 (-81%)** | **0.00%** |

     *Stage-1 takeaway:* `rspm_sleep` cuts injected context tokens by **85%–92%** and active store footprint by **76%–84%** with **0% stale injections**, at the deliberate cost of not warning on the 2nd occurrence (`min_occurrences=2` fires from occurrence 3+).

   - **Stage 2 — Live LLM Agent 3-Arm Replay with Real Contract Churn (`scripts/benchmark_rspm_stage2_llm.py`, `gemini-3.1-flash-lite`, `temperature=0.0`, N = 30 episodes, `max_steps=2`):**
     Tested Hybrid RSPM (`get_memory_context`: 7-day Working Memory buffer + Sleep distillation + AST `reconcile_with_core`) across 30 chronological episodes where 2 of 5 internal contracts mutate/rename at Round 4:

     | Arm | Pass Rate | Mean Retry Loops | Recurrence Rate | Mean Total Tokens | Total Tokens | Demotion/Stale |
     |---|---:|---:|---:|---:|---:|---:|
     | `no_memory` *(Control 0)* | 66.7% | 1.333 | 76.7% | 596.6 | 17,898 | — |
     | `flat_rag_memory` *(Control 1)* | **76.7%** | **0.633** | **20.0%** | 531.7 | 15,952 | — |
     | **`rspm_hybrid`** *(Working Memory + Sleep + AST)* | 73.3% | 0.700 | **20.0%** | **494.7 (-7% vs RAG)** | **14,841** | **13.0%** |

     - **Paired Bootstrap $\Delta$ (`rspm_hybrid` − `no_memory`):** Retries `−0.633` (`[-0.867, -0.433]`, **−47.5%, significant**), Recurrence `−0.567` (`[-0.733, -0.367]`, **−73.9%, significant**).
     - **Paired Bootstrap $\Delta$ (`rspm_hybrid` − `flat_rag_memory`):** Retries `+0.067` (`[0.000, +0.200]`, did not beat `flat_rag_memory` on retries despite saving **−7.0% total tokens**).
     - **Official Pre-Registered `ADR-002` Verdict: `KILL` (Do Not Promote to Core).** We strictly honor our pre-registered kill rule without moving goalposts: while Hybrid RSPM closed the 2nd-occurrence gap (`recurrence 20.0%`, tied with `flat_rag_memory`, and lowest total token cost at `14,841`), it did not beat `flat_rag_memory` on retry loops (`0.700` vs `0.633`). **RSPM remains permanently Optional/Experimental and decoupled from Layer 1.**

---

## 2026-12-17 Extended Validation Addendum (current product)

This addendum records new reproducible comparisons run with the current
product harnesses; it does not modify the historical lab numbers above.
Raw JSON evidence lives in `docs/validation/`.

### PageRank walk-forward, N >= 35 evaluated commits (Top-8)

Reproduced with `scripts/benchmark_e2e.py --commits 50 --scan-commits 4000
--top-k 8 --bootstrap-resamples 1000` on full-history clones (click N=49,
zod N=50, gin N=50, trpc N=44, fastapi N=41, axum N=44). Raw:
`docs/validation/page_rank_6repos_2026-12-17.json`.

| Repo | Colmena MRR / R@8 | AST-only MRR / R@8 | PageRank MRR / R@8 | ΔMRR Colmena−PageRank [95% CI] |
|---|---:|---:|---:|---:|
| click | .362 / .411 | .334 / .384 | .302 / .440 | +.074 [-.013, .162] |
| zod | .243 / .286 | .138 / .154 | .174 / .166 | **+.080 [.017, .151]** |
| gin | .540 / .613 | .541 / .614 | .325 / .282 | **+.274 [.101, .436]** |
| trpc | .273 / .280 | .226 / .256 | .236 / .349 | +.036 [-.039, .112] |
| fastapi | .227 / .303 | .210 / .263 | .103 / .194 | **+.109 [.054, .174]** |
| axum | .240 / .261 | .239 / .257 | .232 / .268 | +.018 [-.075, .110] |

Colmena wins or ties PageRank on MRR in 6/6 repos (3 significant gains) and
PageRank wins none on MRR. `trpc` Recall@8 significantly favors PageRank
(-.088 [-.177, -.005]) — reported as a limitation, not hidden. No hybrid was
merged. Co-change ablation vs AST-only is positive significant in 5/6 repos and
neutral in gin; AST-only itself beats PageRank MRR in gin/fastapi.

### Aider RepoMap baseline for `pack_context` (pilot)

Real `aider.repomap.RepoMap` in isolated Python 3.12, 5 commits/repo, 2
seeds/commit, budgets 2k/4k (`scripts/benchmark_repomap.py`; raw:
`docs/validation/repomap_4repos_2026-12-17.json`).

| Repo | Colmena recall 2k/4k | RepoMap recall 2k/4k | Colmena touched-token prec. 2k/4k | RepoMap touched-token prec. 2k/4k |
|---|---:|---:|---:|---:|
| click | .507 / .569 | .251 / .402 | .482 / .445 | .067 / .127 |
| zod | .376 / .463 | .338 / .418 | .380 / .410 | .017 / .009 |
| gin | .340 / .572 | .396 / .509 | .651 / .502 | .171 / .152 |
| axum | .717 / .871 | .483 / .544 | .349 / .331 | .115 / .091 |

Colmena wins symbol recall in 7/8 cells and touched-token precision in 8/8.
Caveat: RepoMap token attribution is parsed from per-file map blocks; pilot N=5.

### GitNexus 1.6.12 comparison (cold index + impact pilot)

`scripts/benchmark_gitnexus.py`; raw:
`docs/validation/gitnexus_cold_2026-12-17.json`,
`docs/validation/gitnexus_impact_pilot_2026-12-17.json`. GitNexus 1.6.3
crashed natively on Windows; 1.6.12 worked with FTS extension unavailable
(Windows extension 404). Cold-index timings (same host, concurrent benchmark
load; upper bounds):

| Repo | Analyze s | Peak RSS MB | `.gitnexus` MB | Files | Nodes | Edges | IMPORTS | CALLS |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| click | 249.1 | 1,022.2 | 37.2 | 155 | 3,345 | 6,209 | 134 | 726 |
| zod | 151.8 | 1,271.0 | 121.1 | 604 | 14,547 | 43,879 | 964 | 17,588 |
| gin | 37.2 | 1,095.6 | 42.7 | 111 | 2,900 | 8,114 | 232 | 1,912 |
| fastapi | 43.6 | 1,287.4 | 140.0 | 3,012 | 30,676 | 44,204 | 3,660 | 5,357 |

Impact pilot (1–2 commits/repo, not statistically powered): Colmena ahead in
click/zod/gin with far fewer output tokens; one FastAPI commit favors GitNexus.
Full 30-commit GitNexus walk-forward was not completed because every snapshot
requires a full GitNexus re-analysis (37–249 s here); the harness supports
`--commits 30` for a clean dedicated run.

### External baselines follow-up (2026-12-17)

The original pending items are now measured and folded into the addendum:

- **pytest-testmon (`click`, 10 recent commits):** 43.5% mean reduction,
  100% changed-test-file recall on the 9 commits that changed tests;
  `docs/validation/testmon_click_2026-12-17.json`. Not run on `httpx` because
  its upstream baseline suite had failing tests under the pinned dependencies.
- **codebase-memory-mcp 0.13.0 (WSL2/Linux, `click`):** 2.11 s cold full
  index, 27.5 MB peak RSS, 2.57 MiB persisted index, 17-tool MCP schema
  (6,364 `cl100k` tokens), 0.69 s MCP startup;
  `docs/validation/codebase_memory_mcp_wsl_2026-12-17.json`.
- **SCIP ground truth (`zod` pilot):** 67.0% of mapped Colmena call edges are
  corroborated by type-aware SCIP references (96.1% same-file, 54.2%
  cross-file; 82.7% recall); `docs/validation/scip_call_precision_zod_2026-12-17.json`.
- **Zod RTS depth curve:** depth 3 = 6/12 hits (78.1% reduction), depth 4 =
  12/12 (35.3% reduction); `docs/validation/rts_depth_curve_2026-12-17.json`.
- **Bounded bulk-index memory:** click peak 545–561 MB → 133.5 MB, six-repo
  end-to-end 133–166 MB; `docs/validation/memory_profile_bulk_bounded_2026-12-17.json`.
- **10-task LLM lookup smoke (NVIDIA Step-5 preview, `click`):** baseline
  10/10, 2,140 mean tokens, 64 s; MCP arm 10/10, 8,536 mean tokens (~4×),
  88 s; tasks/results in
  `docs/validation/llm_lookup10_tasks_2026-12-17.json` and
  `docs/validation/llm_e2e_lookup10_2026-12-17.json`; see `docs/VALIDATION.md`
  §3.5.

Serena remains a single-repo `click` pilot; a multi-language Serena/LSP
comparison was not run.
