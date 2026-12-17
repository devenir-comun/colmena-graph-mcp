"""Tests for infra/ladybug/__init__.py — schema and index management."""

import sys
sys.path.insert(0, '.')
import pytest
from unittest.mock import AsyncMock


class TestCreateIndexes:
    @pytest.mark.asyncio
    async def test_create_indexes(self):
        from infra.ladybug import create_indexes
        mock_adapter = AsyncMock()
        mock_adapter._execute = AsyncMock()
        await create_indexes(mock_adapter)
        # Code-graph schema has no vector indexes: hook is an intentional no-op.
        mock_adapter._execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_create_indexes_ext_fails(self):
        from infra.ladybug import create_indexes
        mock_adapter = AsyncMock()
        mock_adapter._execute = AsyncMock(side_effect=[RuntimeError("fail"), None])
        await create_indexes(mock_adapter)


class TestInitializeAll:
    @pytest.mark.asyncio
    async def test_initialize_all(self):
        mock_adapter = AsyncMock()
        mock_adapter._execute = AsyncMock()
        from infra.ladybug import initialize_all
        await initialize_all(mock_adapter)


class TestModuleAttributes:
    def test_import(self):
        from infra.ladybug import CORE_NODES, CORE_RELS, initialize_schema
        assert len(CORE_NODES) > 0
        assert len(CORE_RELS) > 0
        assert initialize_schema is not None

    def test_all_exports(self):
        from infra.ladybug import __all__
        assert "initialize_schema" in __all__
        assert "create_indexes" in __all__
