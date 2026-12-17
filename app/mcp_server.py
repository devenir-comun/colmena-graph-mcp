"""Colmena MCP entry point (alias to the full implementation)."""

from app.mcp_server_full import _tool, main, mcp  # noqa: F401

__all__ = ["main", "mcp"]

if __name__ == "__main__":
    main()
