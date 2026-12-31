"""MCP management tools for J.A.R.V.I.S."""

from __future__ import annotations

from tools.base import register_tool


@register_tool(
    name="mcp_list_servers",
    description=(
        "List all configured external MCP (Model Context Protocol) servers, "
        "their connection status, and the tools registered from each server."
    ),
    parameters={},
)
def mcp_list_servers() -> str:
    """Return status and discovered tools for all configured MCP servers."""
    from mcp import get_mcp_manager

    manager = get_mcp_manager()
    statuses = manager.get_statuses()
    if not statuses:
        return (
            f"No MCP servers configured. Create '{manager.config_path}' "
            f"(see mcp_servers.example.json) to add external MCP servers."
        )

    lines = [f"MCP Servers ({len(statuses)} configured):"]
    for st in statuses:
        state = "CONNECTED" if st.connected else "DISCONNECTED"
        err = f" | Error: {st.error}" if st.error else ""
        lines.append(f"  - {st.name}: {state} ({st.tool_count} tools){err}")
        for t in st.tools[:20]:
            lines.append(f"      * {t}")
        if len(st.tools) > 20:
            lines.append(f"      ... and {len(st.tools) - 20} more")
    return "\n".join(lines)


@register_tool(
    name="mcp_connect",
    description=(
        "Connect to configured MCP server(s), discover their tools, and register them "
        "so J.A.R.V.I.S. can call them immediately."
    ),
    parameters={
        "server_name": {
            "type": "str",
            "description": "Optional specific server name from mcp_servers.json. Leave empty to connect all enabled servers.",
            "required": False,
        }
    },
)
def mcp_connect(server_name: str = "") -> str:
    """Connect to one or all enabled MCP servers from mcp_servers.json."""
    from mcp import get_mcp_manager

    manager = get_mcp_manager()
    target = (server_name or "").strip()
    if target:
        discovered = manager.connect_server(target, register=True)
        names = ", ".join(t.jarvis_tool_name for t in discovered) or "none"
        return f"Connected to MCP server '{target}'. Registered {len(discovered)} tool(s): {names}"

    statuses = manager.connect_all(register=True)
    if not statuses:
        return f"No MCP servers configured in '{manager.config_path}'."

    lines = []
    for name, st in statuses.items():
        if st.connected:
            lines.append(f"  - {name}: connected ({st.tool_count} tools)")
        else:
            lines.append(f"  - {name}: failed ({st.error})")
    return "MCP connection summary:\n" + "\n".join(lines)
