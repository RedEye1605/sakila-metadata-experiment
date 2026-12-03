"""Metadata component: business metadata rubric, DataHub catalog, MCP exports, and snapshots.

``catalog`` and ``mcp_export`` run in the separate metadata environment; everything else runs
in the main environment. Keep this package import free of third-party dependencies.
"""
