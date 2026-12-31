import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools.mcp_tools  # noqa: F401
from mcp import MCPBridgeManager
from tools.base import get_gemini_tool_declarations, get_tool


_DUMMY_MCP_SERVER_CODE = '''
import json
import sys

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    req_id = msg.get("id")

    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "dummy-mcp", "version": "1.0.0"},
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echoes back the input message.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "message": {"type": "string", "description": "Text to echo"},
                                "repeat": {"type": "integer", "description": "Repeat count"},
                            },
                            "required": ["message"],
                        },
                    }
                ]
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "tools/call":
        params = msg.get("params", {})
        args = params.get("arguments", {})
        text = args.get("message", "")
        repeat = int(args.get("repeat", 1))
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": " ".join([text] * repeat)}],
                "isError": False,
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
'''


class TestMCPBridge(unittest.TestCase):
    def test_mcp_management_tools_registered(self) -> None:
        self.assertIsNotNone(get_tool("mcp_list_servers"))
        self.assertIsNotNone(get_tool("mcp_connect"))
        names = {d["name"] for d in get_gemini_tool_declarations()}
        self.assertIn("mcp_list_servers", names)
        self.assertIn("mcp_connect", names)

    def test_mcp_bridge_end_to_end_stdio_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            server_script = os.path.join(tmpdir, "dummy_mcp.py")
            with open(server_script, "w", encoding="utf-8") as f:
                f.write(_DUMMY_MCP_SERVER_CODE)

            config_path = os.path.join(tmpdir, "mcp_servers.json")
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "mcpServers": {
                            "demo": {
                                "command": sys.executable,
                                "args": [server_script],
                                "enabled": True,
                                "timeout_sec": 10,
                            }
                        }
                    },
                    f,
                )

            manager = MCPBridgeManager(config_path=config_path)
            try:
                statuses = manager.connect_all(register=True)
                self.assertIn("demo", statuses)
                self.assertTrue(statuses["demo"].connected)

                tool = get_tool("mcp_demo_echo")
                self.assertIsNotNone(tool)
                schema = tool.to_gemini_schema()
                self.assertEqual(schema["name"], "mcp_demo_echo")
                self.assertEqual(schema["parameters"]["required"], ["message"])
                self.assertEqual(schema["parameters"]["properties"]["repeat"]["type"], "INTEGER")

                output = tool.execute(message="jarvis", repeat=2)
                self.assertEqual(output, "jarvis jarvis")
            finally:
                manager.shutdown()


if __name__ == "__main__":
    unittest.main()
