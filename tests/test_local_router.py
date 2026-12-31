import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from llm.gemini_client import GeminiClient
from llm.router import ProviderRouter


class TestProviderRouter(unittest.TestCase):
    def test_simple_vs_complex_routing_decisions(self) -> None:
        router = ProviderRouter(health_ttl_sec=60.0)
        with patch.object(router, "is_ollama_available", return_value=True):
            self.assertTrue(router.should_route_locally("what time is it?"))
            self.assertTrue(router.should_route_locally("hey jarvis"))
            self.assertFalse(router.should_route_locally("refactor my github PR code"))
            self.assertFalse(router.should_route_locally("analyze screen error"))
            self.assertFalse(router.should_route_locally("x" * 250))

    def test_gemini_client_routes_locally_then_fails_over(self) -> None:
        client = GeminiClient.__new__(GeminiClient)
        client._system_instruction = "Test"
        client._history = []
        client._router = ProviderRouter()
        client.last_provider_used = "gemini"

        with patch.object(client._router, "should_route_locally", return_value=True), \
             patch.object(client, "_try_ollama_once", return_value=iter(["Local reply"])):
            chunks = list(client.send("hi"))
            self.assertEqual("".join(chunks), "Local reply")
            self.assertEqual(client.last_provider_used, "ollama")


if __name__ == "__main__":
    unittest.main()
