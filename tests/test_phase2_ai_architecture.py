import os
import sys
import unittest
from typing import Generator
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.orchestrator import Orchestrator
from llm.base import LLMProvider, NormalizedMessage, NormalizedToolCall, ProviderTelemetry
from llm.gemini_client import GeminiClient


class _MockLLMProvider(LLMProvider):
    def __init__(self) -> None:
        self.system_instruction = ""
        self.history: list[tuple[str, str]] = []
        self.last_provider_used = "mock"

    def send(self, user_text: str) -> Generator[str, None, None]:
        self.history.append(("user", user_text))
        yield f"mock:{user_text}"

    def update_system_instruction(self, instruction: str) -> None:
        self.system_instruction = instruction

    def reset_history(self) -> None:
        self.history.clear()

    @property
    def history_length(self) -> int:
        return len(self.history)

    def trim_history(self, keep_last: int = 20) -> None:
        self.history = self.history[-keep_last:]

    def inject_history(self, role: str, text: str) -> None:
        self.history.append((role, text))

    def get_telemetry(self) -> dict:
        return {"last_provider_used": self.last_provider_used, "providers": {}}


class TestPhase2AIArchitecture(unittest.TestCase):
    def test_orchestrator_accepts_custom_llm_provider(self) -> None:
        mock_llm = _MockLLMProvider()
        orch = Orchestrator(llm_client=mock_llm)
        out = "".join(orch.chat("hello"))
        self.assertEqual(out, "mock:hello")
        self.assertIn("Normal Mode", mock_llm.system_instruction)

    def test_normalized_history_preserved_across_provider_switch(self) -> None:
        client = GeminiClient.__new__(GeminiClient)
        client._system_instruction = "Sys"
        client._history = []
        client._messages = [
            NormalizedMessage(role="user", text="check time"),
            NormalizedMessage(
                role="assistant",
                tool_calls=[NormalizedToolCall(id="tc_1", name="get_current_time", arguments={})],
            ),
            NormalizedMessage(role="tool", text="10:00 AM", tool_call_id="tc_1", tool_name="get_current_time"),
        ]

        openai_msgs = client._build_openai_messages()
        self.assertEqual(openai_msgs[0]["role"], "system")
        self.assertEqual(openai_msgs[1]["content"], "check time")
        self.assertEqual(openai_msgs[2]["tool_calls"][0]["function"]["name"], "get_current_time")
        self.assertEqual(openai_msgs[3]["tool_call_id"], "tc_1")
        self.assertEqual(openai_msgs[3]["content"], "10:00 AM")

    def test_tool_deduplication_prevents_duplicate_execution_in_same_turn(self) -> None:
        client = GeminiClient.__new__(GeminiClient)
        turn_cache: dict[str, str] = {}
        fake_tool = MagicMock()
        fake_tool.execute.return_value = "created #42"

        with patch("llm.gemini_client.get_tool", return_value=fake_tool):
            res1, cached1 = client._execute_tool_dedup("create_github_issue", {"title": "Bug"}, turn_cache)
            res2, cached2 = client._execute_tool_dedup("create_github_issue", {"title": "Bug"}, turn_cache)

        self.assertEqual(res1, "created #42")
        self.assertEqual(res2, "created #42")
        self.assertFalse(cached1)
        self.assertTrue(cached2)
        fake_tool.execute.assert_called_once()

    def test_provider_telemetry_records_latency_tokens_and_failures(self) -> None:
        tel = ProviderTelemetry()
        tel.record_success("gemini", latency_ms=120.5, prompt_tokens=100, completion_tokens=40)
        tel.record_failure("groq", latency_ms=50.0, error="429 rate limit")
        snap = tel.snapshot()
        self.assertEqual(snap["gemini"]["successes"], 1)
        self.assertEqual(snap["gemini"]["prompt_tokens"], 100)
        self.assertEqual(snap["gemini"]["avg_latency_ms"], 120.5)
        self.assertEqual(snap["groq"]["failures"], 1)
        self.assertIn("429", snap["groq"]["last_error"])

    def test_api_llm_telemetry_endpoint(self) -> None:
        import api_server
        res = api_server.get_llm_telemetry()
        self.assertIn("last_provider_used", res)
        self.assertIn("providers", res)


if __name__ == "__main__":
    unittest.main()
