import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools.files  # noqa: F401
import tools.github  # noqa: F401
import tools.system  # noqa: F401
from tools.base import get_tool, set_confirmation_handler


class TestConfirmationGuardrails(unittest.TestCase):
    def tearDown(self) -> None:
        set_confirmation_handler(None)

    def test_risk_levels_assigned(self) -> None:
        self.assertEqual(get_tool("get_current_time").risk_level, "safe")
        self.assertEqual(get_tool("run_shell_command").risk_level, "destructive")
        self.assertEqual(get_tool("write_file").risk_level, "confirm-required")
        self.assertEqual(get_tool("create_github_issue").risk_level, "confirm-required")
        self.assertEqual(get_tool("create_github_pr").risk_level, "confirm-required")

    def test_confirmation_handler_blocks_and_allows(self) -> None:
        tool = get_tool("run_shell_command")

        set_confirmation_handler(lambda name, args, risk: False)
        denied = tool.execute(command="echo should_not_run")
        self.assertIn("Action cancelled by user", denied)

        set_confirmation_handler(lambda name, args, risk: True)
        allowed = tool.execute(command="echo jarvis_confirmed")
        self.assertIn("jarvis_confirmed", allowed)

    def test_api_tools_confirm_unblocks_event(self) -> None:
        import time
        import api_server

        evt = threading.Event()
        req_id = "test-req-123"
        with api_server._confirm_lock:
            api_server._pending_confirmations[req_id] = {
                "event": evt,
                "approved": False,
                "resolved": False,
                "expires_at": time.time() + 30.0,
            }

        res = api_server.api_tools_confirm(
            api_server.ToolConfirmRequest(request_id=req_id, approved=True)
        )
        self.assertTrue(evt.is_set())
        self.assertTrue(res["approved"])
        with api_server._confirm_lock:
            entry = api_server._pending_confirmations.pop(req_id, None)
        self.assertTrue(entry["approved"])


if __name__ == "__main__":
    unittest.main()
