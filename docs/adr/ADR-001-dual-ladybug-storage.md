# ADR-001: Dual LadybugDB Storage & Concurrency Contract

- **Status:** Superseded for the MVP tree (historical record; archived platform modules belong to the historical `lab/experiments` archive)
- **Date:** 2026-12-06 (Amended: 2026-12-13)

> **MVP note:** the product package keeps only the reconstructible in-memory code graph and optional local LadybugDB code-graph storage (`[storage]`). The single-writer NATS bus / semantic-memory database described below is archived in the historical `lab/experiments` archive; paths such as `app/main.py` or `infra/ladybug/writer_bus.py` are historical.

## Context
`real_ladybug 0.15.3` (Kuzu engine) is embedded and enforces an exclusive OS file lock when opened in `READ_WRITE` mode. Empirical testing on Windows confirmed that opening `Database(path, read_only=False)` in one process and `Database(path, read_only=True)` in another process on the same `.lbug` file fails with `IO exception: Could not set lock on file`.

Mixing ephemeral, high-churn code AST graphs with precious, irreplaceable semantic memory in a single file creates lock contention and corruption risk.

## Decision
Separate persistence into two distinct LadybugDB databases with different operational contracts:

1. **`data/core.lbug` (`LADYBUG_DB`) — Ephemeral / Reconstruible Code Graph (Blue-Green)**
   - Deterministic AST projection (`CodeModule`, `CodeFile`, `CodeFunction`, `CodeClass`, `CONTAINS_*`, `FUNCTION_CALLS`, `DEPENDS_ON`, `IMPORTS_FILE`).
   - Updated via batched transactions (`scripts/initialize_and_index.py`) or Blue-Green versioned snapshots (`infra/ladybug/blue_green.py` → `core_v<ts>.lbug`, serialized with cross-platform `.publish.lock`, explicit `CHECKPOINT`, and atomic `core.active` pointer via `os.replace`), always gated by `core/structural_invariants.py`.
   - Read-only MCP consumers (`app/mcp_server_full.py`) resolve `core.active` via `resolve_active_db()` and open strictly with `read_only=True`.
   - Can be rebuilt from source at any time.

2. **`data/ontology.lbug` (`LADYBUG_ONTOLOGY_DB`) & Distributed Writes — Single-Writer Process + NATS Bus**
   - Stores `Decision`, `PolicyRule`, `Pattern`, `Episode`, and Ontology v2 (`Test`, `Config`, `Rule`, `FailureEpisode`).
   - Owned by a **single writer process** (`app/main.py`) which runs `LadybugWriterService` (`infra/ladybug/writer_bus.py`) listening on NATS subject `colmena.ladybug.write`, serializing all mutating operations under an `asyncio.Lock` while allowing concurrent reads inside the owner process.
   - Distributed workers (`scripts/run_worker.py`) use `NatsLadybugWriterProxy` by default (`LADYBUG_WRITER_MODE=nats`) and never touch `.lbug` files directly.
   - Non-destructive WAL replay (`throw_on_wal_replay_failure=True` first, bounded backup restore on failure), explicit `CHECKPOINT` on graceful shutdown (after stopping `LadybugWriterService`), and **tombstones instead of hard deletes**.

## Multi-Repo Isolation
- **One engine, N isolated target repositories:** `app/mcp_server_full.py` accepts `COLMENA_TARGET_REPO` to serve any repository without mixing graphs.
- Each target repo stores its own `.colmena/` (or `data/`) directory containing `core.active`, versioned `core_v*.lbug` files (Blue-Green via `infra/ladybug/blue_green.py`), and its own `ontology.lbug`.
- Cross-repo knowledge sharing (if ever enabled) is restricted to promoted `universal` rules in a separate global ontology, never mixing AST graphs.

## Consequences
- Zero cross-process RW/RO lock collisions on Windows (Blue-Green for `core.active`, NATS single-writer bus for distributed workers).
- Clean separation between rebuildable projections and auditable history.
- Enforced hexagonal boundaries via `.importlinter` (`core` isolated from `infra/config/app`; `infra` isolated from `app`), with pure read-only guards (`core/cypher_guard.py`, `core/sql_guard.py`) protecting MCP/ACP entry points.
