"""LadybugDB Infrastructure Module — Code Graph Schema & Indexes.

Usage:
    from infra.ladybug import initialize_schema, create_indexes

    await initialize_schema(ladybug_adapter)
    await create_indexes(ladybug_adapter)
"""

from __future__ import annotations

from typing import Any

import structlog

from infra.ladybug.schema_ddl import CORE_NODES, CORE_RELS, initialize_schema

log = structlog.get_logger()

__all__ = [
    "initialize_schema",
    "create_indexes",
    "CORE_NODES",
    "CORE_RELS",
]


async def create_indexes(
    ladybug_adapter: Any,
    mu: int = 30,
    ml: int = 60,
    efc: int = 200,
    metric: str = "cosine",
) -> None:
    """Code-graph schema has no vector columns; retained as a no-op hook."""
    log.info("ladybug.indexes.skipped", reason="code graph has no vector indexes")


async def initialize_all(ladybug_adapter: Any) -> None:
    """Initialize complete schema for the code graph."""
    log.info("ladybug.initializing_all")
    await initialize_schema(ladybug_adapter)
    await create_indexes(ladybug_adapter)
    log.info("ladybug.initialization_completed")


if __name__ == "__main__":
    print("LadybugDB Infrastructure Module - Code Graph")
    print(f"Total nodes: {len(CORE_NODES)}")
    print(f"Total relationships: {len(CORE_RELS)}")
    print("\nTo initialize: await initialize_schema(ladybug_adapter)")
