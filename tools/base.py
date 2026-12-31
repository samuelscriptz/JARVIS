"""
J.A.R.V.I.S. Tool Framework
Provides the base tool class, registry, and Gemini function-calling schema generation.
"""

from __future__ import annotations

import inspect
import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, get_type_hints

import config


# ── Tool Registry & Confirmation Hook ──────────────────────────

_REGISTRY: dict[str, "Tool"] = {}
_CONFIRM_LOCAL = threading.local()


def set_confirmation_handler(handler: Callable[[str, dict[str, Any], str], bool] | None) -> None:
    """Set a per-thread confirmation handler for confirm-required / destructive tools."""
    _CONFIRM_LOCAL.handler = handler


def get_confirmation_handler() -> Callable[[str, dict[str, Any], str], bool] | None:
    return getattr(_CONFIRM_LOCAL, "handler", None)


def _write_audit_log(tool_name: str, risk_level: str, status: str, duration_ms: float, error: str = "") -> None:
    """Append a structured tool execution audit record (never logging raw secrets)."""
    try:
        audit_path = config.WORKSPACE_DIR / "tool_audit.jsonl"
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool": tool_name,
            "risk_level": risk_level,
            "status": status,
            "duration_ms": round(duration_ms, 2),
        }
        if error:
            record["error"] = error[:300]
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


class Tool:
    """Wraps a callable with metadata for Gemini function calling."""

    def __init__(
        self,
        func: Callable,
        name: str,
        description: str,
        parameters: dict[str, dict],
        risk_level: str = "safe",
    ) -> None:
        self.func = func
        self.name = name
        self.description = description
        self.parameters = parameters  # {param_name: {"type": ..., "description": ...}}
        self.risk_level = risk_level

    def execute(self, **kwargs: Any) -> str:
        """Run the tool (enforcing confirmation for risky tools) and return a string result."""
        start = time.perf_counter()
        if self.risk_level in ("confirm-required", "destructive"):
            handler = get_confirmation_handler()
            if handler is not None:
                try:
                    approved = bool(handler(self.name, kwargs, self.risk_level))
                except Exception:
                    approved = False
                if not approved:
                    _write_audit_log(self.name, self.risk_level, "cancelled", (time.perf_counter() - start) * 1000)
                    return f"Action cancelled by user ({self.name})."
        try:
            result = self.func(**kwargs)
            _write_audit_log(self.name, self.risk_level, "executed", (time.perf_counter() - start) * 1000)
            return str(result) if result is not None else "Done."
        except Exception as exc:
            _write_audit_log(self.name, self.risk_level, "error", (time.perf_counter() - start) * 1000, error=str(exc))
            return f"Tool error ({self.name}): {exc}"

    def to_gemini_schema(self) -> dict:
        """Convert to Gemini function declaration format."""
        type_map = {"str": "STRING", "int": "INTEGER", "float": "NUMBER", "bool": "BOOLEAN"}
        properties = {}
        required = []
        for pname, pinfo in self.parameters.items():
            properties[pname] = {
                "type": type_map.get(pinfo.get("type", "str"), "STRING"),
                "description": pinfo.get("description", ""),
            }
            if pinfo.get("required", True):
                required.append(pname)

        schema: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "OBJECT",
                "properties": properties,
            },
        }
        if required:
            schema["parameters"]["required"] = required
        return schema

    def to_openai_schema(self) -> dict:
        """Convert to OpenAI-compatible function calling format (Groq / Ollama)."""
        type_map = {"str": "string", "int": "integer", "float": "number", "bool": "boolean"}
        properties = {}
        required = []
        for pname, pinfo in self.parameters.items():
            properties[pname] = {
                "type": type_map.get(pinfo.get("type", "str"), "string"),
                "description": pinfo.get("description", ""),
            }
            if pinfo.get("required", True):
                required.append(pname)

        params: dict[str, Any] = {
            "type": "object",
            "properties": properties,
        }
        if required:
            params["required"] = required

        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": params,
            },
        }


def register_tool(
    name: str,
    description: str,
    parameters: dict[str, dict],
    risk_level: str = "safe",
) -> Callable:
    """Decorator to register a function as a J.A.R.V.I.S. tool."""

    def decorator(func: Callable) -> Callable:
        tool = Tool(
            func=func,
            name=name,
            description=description,
            parameters=parameters,
            risk_level=risk_level,
        )
        _REGISTRY[name] = tool
        return func

    return decorator


def register_dynamic_tool(tool: Tool) -> None:
    """Register a dynamically constructed Tool instance (e.g. from MCP)."""
    _REGISTRY[tool.name] = tool


def get_all_tools() -> dict[str, Tool]:
    return dict(_REGISTRY)


def get_tool(name: str) -> Tool | None:
    return _REGISTRY.get(name)


def get_gemini_tool_declarations() -> list[dict]:
    """Return all tools as Gemini function declarations."""
    return [t.to_gemini_schema() for t in _REGISTRY.values()]


def get_openai_tool_declarations() -> list[dict]:
    """Return all tools as OpenAI-compatible tool declarations (Groq / Ollama)."""
    return [t.to_openai_schema() for t in _REGISTRY.values()]
