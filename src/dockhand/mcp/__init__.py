"""Dockhand's MCP server (Phase 6, decision 0030): read-only tools that AI assistants such
as Claude Code call at /mcp, as the person whose personal access token they send.

- server.py: the tools, each with the description the assistant's model reads
- endpoint.py: the /mcp address: checks the token and where the request came from, then
  hands the request to the MCP library
"""
