"""MCPBridgeManager — discovers MCP server tools and registers them as JARVIS Tools."""

import json
import os
import re
import threading
from typing import Any, Dict, List, Optional

from mcp.client import MCPClientSession
from mcp.models import MCPServerConfig, MCPServerStatus, MCPToolDefinition
from tools.base import Tool, register_dynamic_tool

_JSON_TYPE_TO_JARVIS = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
}


def _sanitize_identifier(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", text.strip())
    if cleaned and cleaned[0].isdigit():
        cleaned = f"_{cleaned}"
    return cleaned or "unnamed"


def _build_jarvis_tool(session: MCPClientSession, tool_def: MCPToolDefinition) -> Tool:
    """Adapt an MCPToolDefinition into a J.A.R.V.I.S. Tool instance."""
    schema = tool_def.input_schema or {}
    properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
    required = set(schema.get("required", []) if isinstance(schema, dict) else [])

    parameters: Dict[str, dict] = {}
    for prop_name, prop_spec in properties.items():
        if not isinstance(prop_spec, dict):
            prop_spec = {}
        j_type = _JSON_TYPE_TO_JARVIS.get(prop_spec.get("type", "string"), "str")
        parameters[prop_name] = {
            "type": j_type,
            "description": prop_spec.get("description", ""),
            "required": prop_name in required,
        }

    mcp_name = tool_def.name

    def _mcp_caller(**kwargs: Any) -> str:
        filtered = {k: v for k, v in kwargs.items() if v is not None}
        return session.call_tool(mcp_name, filtered)

    return Tool(
        func=_mcp_caller,
        name=tool_def.jarvis_tool_name,
        description=tool_def.description,
        parameters=parameters,
        risk_level="confirm-required",
    )


class MCPBridgeManager:
    """Manages configured MCP servers and bridges their tools into tools.base._REGISTRY."""

    def __init__(self, config_path: Optional[str] = None) -> None:
        self._lock = threading.RLock()
        self.config_path = config_path or os.getenv("JARVIS_MCP_CONFIG") or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "mcp_servers.json",
        )
        self._configs: Dict[str, MCPServerConfig] = {}
        self._sessions: Dict[str, MCPClientSession] = {}
        self._tools: Dict[str, List[MCPToolDefinition]] = {}
        self._errors: Dict[str, str] = {}

    def load_config(self) -> Dict[str, MCPServerConfig]:
        """Load server definitions from mcp_servers.json if present."""
        with self._lock:
            self._configs.clear()
            if not os.path.exists(self.config_path):
                return {}

            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            servers = data.get("mcpServers", data.get("servers", {}))
            if not isinstance(servers, dict):
                return {}

            for name, raw in servers.items():
                if not isinstance(raw, dict):
                    continue
                self._configs[name] = MCPServerConfig(
                    name=name,
                    command=raw.get("command", ""),
                    args=list(raw.get("args", [])),
                    env=dict(raw.get("env", {})),
                    cwd=raw.get("cwd"),
                    enabled=bool(raw.get("enabled", True)),
                    timeout_sec=float(raw.get("timeout_sec", 30.0)),
                )
            return dict(self._configs)

    def connect_server(self, name: str, register: bool = True) -> List[MCPToolDefinition]:
        """Connect to a configured MCP server, discover tools, and optionally register them."""
        with self._lock:
            if name not in self._configs:
                self.load_config()
            if name not in self._configs:
                raise KeyError(f"MCP server '{name}' is not configured.")

            cfg = self._configs[name]
            if not cfg.enabled:
                raise ValueError(f"MCP server '{name}' is disabled in configuration.")

            if name in self._sessions:
                self._sessions[name].close()

            session = MCPClientSession(cfg)
            try:
                session.connect()
                discovered = session.list_tools()
                for tool_def in discovered:
                    tool_def.jarvis_tool_name = (
                        f"mcp_{_sanitize_identifier(name)}_{_sanitize_identifier(tool_def.name)}"
                    )
                    if register:
                        register_dynamic_tool(_build_jarvis_tool(session, tool_def))

                self._sessions[name] = session
                self._tools[name] = discovered
                self._errors.pop(name, None)
                return list(discovered)
            except Exception as exc:
                session.close()
                self._errors[name] = f"{type(exc).__name__}: {exc}"
                raise

    def connect_all(self, register: bool = True) -> Dict[str, MCPServerStatus]:
        """Connect to all enabled MCP servers from config."""
        with self._lock:
            self.load_config()
            statuses: Dict[str, MCPServerStatus] = {}
            for name, cfg in self._configs.items():
                if not cfg.enabled:
                    statuses[name] = MCPServerStatus(name=name, connected=False, error="Disabled")
                    continue
                try:
                    tools = self.connect_server(name, register=register)
                    statuses[name] = MCPServerStatus(
                        name=name,
                        connected=True,
                        tool_count=len(tools),
                        tools=[t.jarvis_tool_name for t in tools],
                    )
                except Exception as exc:
                    statuses[name] = MCPServerStatus(
                        name=name,
                        connected=False,
                        error=f"{type(exc).__name__}: {exc}",
                    )
            return statuses

    def get_statuses(self) -> List[MCPServerStatus]:
        """Return current status for all configured servers."""
        with self._lock:
            if not self._configs:
                self.load_config()
            result: List[MCPServerStatus] = []
            for name in self._configs:
                session = self._sessions.get(name)
                connected = bool(session and session.is_connected)
                tools = self._tools.get(name, [])
                result.append(
                    MCPServerStatus(
                        name=name,
                        connected=connected,
                        tool_count=len(tools),
                        tools=[t.jarvis_tool_name for t in tools],
                        error=self._errors.get(name),
                    )
                )
            return result

    def shutdown(self) -> None:
        """Close all active MCP server sessions."""
        with self._lock:
            for session in self._sessions.values():
                session.close()
            self._sessions.clear()


_global_manager: Optional[MCPBridgeManager] = None
_manager_lock = threading.RLock()


def get_mcp_manager() -> MCPBridgeManager:
    """Return the shared MCPBridgeManager singleton."""
    global _global_manager
    with _manager_lock:
        if _global_manager is None:
            _global_manager = MCPBridgeManager()
        return _global_manager
