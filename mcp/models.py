"""Data models for the J.A.R.V.I.S. MCP (Model Context Protocol) Client Bridge."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class MCPServerConfig:
    """Configuration for an external stdio MCP server."""
    name: str
    command: str
    args: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    cwd: Optional[str] = None
    enabled: bool = True
    timeout_sec: float = 30.0


@dataclass
class MCPToolDefinition:
    """Metadata for a tool discovered from an MCP server."""
    server_name: str
    name: str
    description: str
    input_schema: Dict[str, Any] = field(default_factory=dict)
    jarvis_tool_name: str = ""


@dataclass
class MCPServerStatus:
    """Runtime status of a configured MCP server."""
    name: str
    connected: bool
    tool_count: int = 0
    tools: List[str] = field(default_factory=list)
    error: Optional[str] = None
