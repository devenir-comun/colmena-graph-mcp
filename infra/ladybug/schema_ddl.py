"""LadybugDB schema DDL — Colmena code graph.

NODE tables first, then REL tables. All use IF NOT EXISTS for idempotency.
Only code-intelligence entities belong here; experimental memory/RSPM tables
live on the ``lab/experiments`` branch.
"""

from __future__ import annotations

import structlog

log = structlog.get_logger()

# ── NODE TABLES ──────────────────────────────────────────────────────────────

CORE_NODES = [
    """
    CREATE NODE TABLE IF NOT EXISTS CodeState (
        id STRING PRIMARY KEY, timestamp DOUBLE,
        commit_hash STRING, branch STRING,
        is_dirty BOOLEAN, active_modules STRING,
        version STRING, created_at DOUBLE
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS CodeFile (
        id STRING PRIMARY KEY, path STRING,
        name STRING, extension STRING,
        language STRING, loc INT64 DEFAULT 0,
        module STRING DEFAULT '',
        coverage_pct DOUBLE DEFAULT 0.0,
        complexity DOUBLE DEFAULT 0.0,
        created_at DOUBLE
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS CodeFunction (
        id STRING PRIMARY KEY, name STRING,
        file_id STRING, line_start INT64,
        line_end INT64, complexity DOUBLE DEFAULT 0.0,
        docstring STRING DEFAULT '',
        module STRING DEFAULT '',
        created_at DOUBLE
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS CodeClass (
        id STRING PRIMARY KEY, name STRING,
        file_id STRING, line_start INT64,
        line_end INT64, bases STRING DEFAULT '',
        methods STRING DEFAULT '',
        module STRING DEFAULT '',
        created_at DOUBLE
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS CodeModule (
        id STRING PRIMARY KEY, name STRING,
        path STRING, language STRING DEFAULT 'python',
        file_count INT64 DEFAULT 0,
        created_at DOUBLE
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS ADR (
        id STRING PRIMARY KEY, name STRING,
        title STRING, status STRING,
        category STRING DEFAULT '',
        superseded_by STRING DEFAULT '',
        created_at DOUBLE
    )
    """,
]

# ── RELATIONSHIP TABLES ──────────────────────────────────────────────────────

CORE_RELS = [
    """
    CREATE REL TABLE IF NOT EXISTS STATE_OF (
        FROM CodeState TO CodeFile,
        is_modified BOOLEAN DEFAULT false
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS BELONGS_TO_MODULE (
        FROM CodeFile TO CodeModule
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS CONTAINS_FUNCTION (
        FROM CodeFile TO CodeFunction
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS CONTAINS_CLASS (
        FROM CodeFile TO CodeClass
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS FUNCTION_CALLS (
        FROM CodeFunction TO CodeFunction,
        call_count INT64 DEFAULT 1
    )
    """,
    # FUNCTION_CALLS is a canonical relation set; call_count is legacy and always 1.
    """
    CREATE REL TABLE IF NOT EXISTS IMPORTS_FILE (
        FROM CodeFile TO CodeFile
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS DEPENDS_ON (
        FROM CodeFile TO CodeModule,
        weight DOUBLE DEFAULT 1.0
    )
    """,
]


PROFILE_NODES = [
    """
    CREATE NODE TABLE IF NOT EXISTS CodeBoundary (
        id STRING PRIMARY KEY, kind STRING, boundary_key STRING,
        profile_name STRING, file STRING, symbol STRING, method STRING,
        path STRING, detail STRING, confidence DOUBLE
    )
    """,
]

PROFILE_RELS = [
    """
    CREATE REL TABLE IF NOT EXISTS DEFINES_BOUNDARY (
        FROM CodeFile TO CodeBoundary,
        profile_name STRING, confidence DOUBLE, evidence STRING
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS CALLS_BOUNDARY (
        FROM CodeFile TO CodeBoundary,
        profile_name STRING, confidence DOUBLE, evidence STRING
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS USES_BOUNDARY (
        FROM CodeFile TO CodeBoundary,
        profile_name STRING, confidence DOUBLE, evidence STRING
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS PUBLISHES_BOUNDARY (
        FROM CodeFile TO CodeBoundary,
        profile_name STRING, confidence DOUBLE, evidence STRING
    )
    """,
    """
    CREATE REL TABLE IF NOT EXISTS SUBSCRIBES_BOUNDARY (
        FROM CodeFile TO CodeBoundary,
        profile_name STRING, confidence DOUBLE, evidence STRING
    )
    """,
]


async def initialize_schema(ladybug_adapter, mu=30, ml=60, efc=200, metric="cosine"):
    for ddl in CORE_NODES:
        try:
            await ladybug_adapter._execute(ddl)
        except Exception as e:
            log.warning("ladybug.schema.node_failed", error=str(e)[:80])
    for ddl in CORE_RELS:
        try:
            await ladybug_adapter._execute(ddl)
        except Exception as e:
            log.warning("ladybug.schema.rel_failed", error=str(e)[:80])
    log.info(
        "ladybug.schema.completed",
        graph="code",
        node_count=len(CORE_NODES),
        rel_queries=len(CORE_RELS),
    )
