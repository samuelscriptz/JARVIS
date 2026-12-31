import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools.system  # noqa: F401
from llm.gemini_client import GeminiClient
from tools.base import get_openai_tool_declarations, get_tool


class TestFallbackAndAutonomous(unittest.TestCase):
    def test_openai_tool_schema_generation(self) -> None:
        decls = get_openai_tool_declarations()
        self.assertTrue(len(decls) > 0)
        sample = next(d for d in decls if d["function"]["name"] == "get_current_time")
        self.assertEqual(sample["type"], "function")
        self.assertIn("parameters", sample["function"])

    def test_openai_tool_loop_executes_tool_and_returns_answer(self) -> None:
        client = GeminiClient.__new__(GeminiClient)
        client._system_instruction = "Test system prompt"
        client._history = []

        calls = {"count": 0}

        def fake_request(messages, tools_list):
            calls["count"] += 1
            if calls["count"] == 1:
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_current_time",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                }
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Time checked successfully.",
                        }
                    }
                ]
            }

        chunks = list(client._run_openai_tool_loop([{"role": "user", "content": "time?"}], fake_request))
        joined = "".join(chunks)
        self.assertIn("get_current_time", joined)
        self.assertIn("Time checked successfully.", joined)
        self.assertEqual(calls["count"], 2)

    def test_autonomous_event_buffer_endpoint(self) -> None:
        import api_server

        api_server._on_autonomous_event({"trigger": "UnitTest", "actions": ["ok"]})
        res = api_server.api_autonomous_events()
        self.assertTrue(any(e.get("trigger") == "UnitTest" for e in res["events"]))

    def test_morning_briefing_emits_event(self) -> None:
        import api_server

        res = api_server.api_autonomous_briefing()
        self.assertEqual(res["trigger"], "Executive Briefing")
        self.assertTrue(res["speak_alert"])
        self.assertTrue(any("Pending tasks:" in a for a in res["actions"]))


if __name__ == "__main__":
    unittest.main()
