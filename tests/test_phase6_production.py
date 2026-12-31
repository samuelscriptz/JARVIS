import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools.desktop  # noqa: F401
import tools.files  # noqa: F401
from llm.gemini_client import GeminiClient
from tools.base import get_tool


class TestPhase6Production(unittest.TestCase):
    def test_files_prefix_bypass_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir) / "workspace"
            sibling = Path(tmpdir) / "workspace_secret"
            sibling.mkdir(parents=True)
            (sibling / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")

            with patch("tools.files.config.WORKSPACE_DIR", ws):
                out = get_tool("read_file").execute(filepath="../workspace_secret/secret.txt")
                self.assertIn("Access denied", out)
                self.assertNotIn("TOP_SECRET", out)

    def test_desktop_open_application_blocks_shell_injection(self) -> None:
        tool = get_tool("open_application")
        self.assertEqual(tool.risk_level, "confirm-required")
        for payload in ["notepad & calc", "calc; whoami", "notepad | powershell"]:
            out = tool.execute(app_name=payload)
            self.assertIn("Blocked:", out)

    def test_fastapi_endpoints_and_remote_auth_integration(self) -> None:
        import api_server

        client = TestClient(api_server.app)
        self.assertEqual(client.get("/api/health").status_code, 200)
        status_res = client.get("/api/status")
        self.assertEqual(status_res.status_code, 200)
        self.assertIn("llm_telemetry", status_res.json())

        self.assertEqual(client.get("/api/modes").status_code, 200)
        self.assertEqual(client.get("/api/mcp/servers").status_code, 200)
        self.assertEqual(client.get("/api/autonomous/status").status_code, 200)

        # Tampered Bearer token from remote IP is rejected
        ok, _ = api_server.verify_remote_access("100.64.99.99", "/api/status", "Bearer invalid.token.1.2")
        self.assertFalse(ok)

    def test_all_providers_outage_degrades_gracefully(self) -> None:
        client = GeminiClient.__new__(GeminiClient)
        client._system_instruction = "Test"
        client._history = []
        client._messages = []
        from llm.router import ProviderRouter
        client._router = ProviderRouter()
        client.last_provider_used = "gemini"

        with patch.object(client._router, "should_route_locally", return_value=False), \
             patch.object(client, "_generate_with_retries", side_effect=RuntimeError("503 Gemini down")), \
             patch("llm.gemini_client.config.GROQ_API_KEY", ""), \
             patch("llm.gemini_client.requests.post", side_effect=RuntimeError("Ollama offline")):
            chunks = list(client.send("hello"))
            joined = "".join(chunks)
            self.assertIn("Ollama", joined)
            self.assertIn("failed", joined.lower())


if __name__ == "__main__":
    unittest.main()
