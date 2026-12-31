"""Stdio JSON-RPC 2.0 client session for Model Context Protocol (MCP) servers."""

import json
import os
import queue
import subprocess
import threading
from typing import Any, Dict, List, Optional

from mcp.models import MCPServerConfig, MCPToolDefinition


class MCPClientError(Exception):
    """Raised when an MCP protocol or transport operation fails."""


class MCPClientSession:
    """Manages a single stdio MCP server subprocess and JSON-RPC 2.0 messaging."""

    PROTOCOL_VERSION = "2024-11-05"

    def __init__(self, config: MCPServerConfig) -> None:
        self.config = config
        self._process: Optional[subprocess.Popen] = None
        self._connect_lock = threading.RLock()
        self._io_lock = threading.RLock()
        self._next_id = 1
        self._pending: Dict[int, queue.Queue] = {}
        self._reader_thread: Optional[threading.Thread] = None
        self._closed = False
        self._initialized = False

    @property
    def is_connected(self) -> bool:
        return (
            self._process is not None
            and self._process.poll() is None
            and self._initialized
            and not self._closed
        )

    def connect(self) -> None:
        """Start the MCP server subprocess and perform the MCP initialize handshake."""
        with self._connect_lock:
            if self.is_connected:
                return

            env = os.environ.copy()
            env.update(self.config.env)

            cmd = [self.config.command, *self.config.args]
            self._closed = False
            self._process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.config.cwd or None,
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )

            self._reader_thread = threading.Thread(
                target=self._read_loop,
                name=f"jarvis-mcp-{self.config.name}",
                daemon=True,
            )
            self._reader_thread.start()

            self._request(
                "initialize",
                {
                    "protocolVersion": self.PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "J.A.R.V.I.S.", "version": "2.0.0"},
                },
            )
            self._notify("notifications/initialized", {})
            self._initialized = True

    def list_tools(self) -> List[MCPToolDefinition]:
        """Query the MCP server for its available tools."""
        if not self.is_connected:
            self.connect()

        result = self._request("tools/list", {})
        raw_tools = result.get("tools", []) if isinstance(result, dict) else []

        tools: List[MCPToolDefinition] = []
        for item in raw_tools:
            name = item.get("name", "")
            if not name:
                continue
            tools.append(
                MCPToolDefinition(
                    server_name=self.config.name,
                    name=name,
                    description=item.get("description") or f"MCP tool '{name}' from server '{self.config.name}'.",
                    input_schema=item.get("inputSchema") or {"type": "object", "properties": {}},
                )
            )
        return tools

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> str:
        """Invoke a tool on the MCP server and return formatted text output."""
        if not self.is_connected:
            self.connect()

        result = self._request("tools/call", {"name": name, "arguments": arguments})
        if not isinstance(result, dict):
            return str(result)

        is_error = bool(result.get("isError", False))
        content = result.get("content", [])
        parts: List[str] = []

        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "text":
                        parts.append(str(block.get("text", "")))
                    else:
                        parts.append(json.dumps(block, ensure_ascii=False))
                else:
                    parts.append(str(block))
        else:
            parts.append(str(content))

        output = "\n".join(p for p in parts if p)
        if is_error:
            return f"MCP Tool Error ({name}): {output or 'Unknown error'}"
        return output or "(no output)"

    def close(self) -> None:
        """Terminate the MCP server subprocess cleanly."""
        with self._connect_lock:
            self._closed = True
            self._initialized = False
            if self._process is not None:
                for pipe in (self._process.stdin, self._process.stdout, self._process.stderr):
                    try:
                        if pipe:
                            pipe.close()
                    except Exception:
                        pass
                try:
                    self._process.terminate()
                    self._process.wait(timeout=3.0)
                except Exception:
                    try:
                        self._process.kill()
                    except Exception:
                        pass
                self._process = None

            with self._io_lock:
                for q in self._pending.values():
                    q.put(("error", MCPClientError("MCP session closed.")))
                self._pending.clear()

    def _next_request_id(self) -> int:
        with self._io_lock:
            req_id = self._next_id
            self._next_id += 1
            return req_id

    def _send_json(self, payload: Dict[str, Any]) -> None:
        if not self._process or not self._process.stdin:
            raise MCPClientError(f"MCP server '{self.config.name}' is not running.")
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._io_lock:
            self._process.stdin.write(line)
            self._process.stdin.flush()

    def _notify(self, method: str, params: Dict[str, Any]) -> None:
        self._send_json({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: Dict[str, Any]) -> Any:
        req_id = self._next_request_id()
        resp_queue: queue.Queue = queue.Queue(maxsize=1)
        with self._io_lock:
            self._pending[req_id] = resp_queue

        try:
            self._send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            kind, value = resp_queue.get(timeout=self.config.timeout_sec)
            if kind == "error":
                raise value
            return value
        except queue.Empty as exc:
            raise MCPClientError(
                f"MCP request '{method}' to '{self.config.name}' timed out after {self.config.timeout_sec}s."
            ) from exc
        finally:
            with self._io_lock:
                self._pending.pop(req_id, None)

    def _read_loop(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        try:
            for raw_line in self._process.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue

                req_id = msg.get("id")
                if req_id is None:
                    continue

                with self._io_lock:
                    resp_queue = self._pending.get(req_id)

                if resp_queue is not None:
                    if "error" in msg and msg["error"] is not None:
                        err = msg["error"]
                        err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                        resp_queue.put(("error", MCPClientError(err_msg)))
                    else:
                        resp_queue.put(("result", msg.get("result")))
        except Exception as exc:
            with self._io_lock:
                for q in self._pending.values():
                    q.put(("error", MCPClientError(f"MCP reader failed: {exc}")))
                self._pending.clear()
