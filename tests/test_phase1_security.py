import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools.coding  # noqa: F401
import tools.desktop  # noqa: F401
import tools.smarthome  # noqa: F401
import tools.system  # noqa: F401
from tools.base import get_tool


class TestPhase1Security(unittest.TestCase):
    def test_coding_blocks_path_outside_authorized_roots(self) -> None:
        tool = get_tool("code_parse_symbols")
        out = tool.execute(filepath="C:/Windows/win.ini")
        self.assertIn("Access denied", out)

    def test_shell_blocks_dangerous_patterns(self) -> None:
        tool = get_tool("run_shell_command")
        for cmd in ["rm -rf /tmp", "del /s /q C:\\*", "Invoke-Expression (New-Object Net.WebClient)", "powershell -enc AAA"]:
            out = tool.execute(command=cmd)
            self.assertIn("Blocked:", out)

    def test_desktop_and_smarthome_risk_levels(self) -> None:
        self.assertEqual(get_tool("type_text").risk_level, "confirm-required")
        self.assertEqual(get_tool("press_key").risk_level, "confirm-required")
        self.assertEqual(get_tool("control_home_assistant_device").risk_level, "confirm-required")

    def test_confirmation_expiry_and_duplicate_rejection(self) -> None:
        import api_server

        evt = threading.Event()
        expired_id = "expired-req-1"
        with api_server._confirm_lock:
            api_server._pending_confirmations[expired_id] = {
                "event": evt,
                "approved": False,
                "resolved": False,
                "expires_at": time.time() - 5.0,
            }
        with self.assertRaises(HTTPException) as ctx:
            api_server.api_tools_confirm(api_server.ToolConfirmRequest(request_id=expired_id, approved=True))
        self.assertEqual(ctx.exception.status_code, 410)

        dup_id = "dup-req-2"
        with api_server._confirm_lock:
            api_server._pending_confirmations[dup_id] = {
                "event": threading.Event(),
                "approved": False,
                "resolved": False,
                "expires_at": time.time() + 30.0,
            }
        api_server.api_tools_confirm(api_server.ToolConfirmRequest(request_id=dup_id, approved=True))
        with self.assertRaises(HTTPException) as ctx2:
            api_server.api_tools_confirm(api_server.ToolConfirmRequest(request_id=dup_id, approved=False))
        self.assertEqual(ctx2.exception.status_code, 409)
        with api_server._confirm_lock:
            api_server._pending_confirmations.pop(dup_id, None)

    def test_tool_audit_log_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("tools.base.config.WORKSPACE_DIR", Path(tmpdir)):
                get_tool("get_current_time").execute()
                audit_file = Path(tmpdir) / "tool_audit.jsonl"
                self.assertTrue(audit_file.exists())
                record = json.loads(audit_file.read_text(encoding="utf-8").strip().splitlines()[-1])
                self.assertEqual(record["tool"], "get_current_time")
                self.assertEqual(record["status"], "executed")


if __name__ == "__main__":
    unittest.main()
