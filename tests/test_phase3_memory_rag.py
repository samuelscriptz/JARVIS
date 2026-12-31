import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.orchestrator import Orchestrator
from llm.base import LLMProvider
from memory.local_memory import LocalMemory
from memory.rag import chunk_text, deterministic_point_id
from memory.vector_memory import VectorMemory


class _CapturingLLM(LLMProvider):
    def __init__(self) -> None:
        self.last_system_instruction = ""
        self.last_provider_used = "mock"

    def send(self, user_text: str):
        yield f"ok:{user_text}"

    def update_system_instruction(self, instruction: str) -> None:
        self.last_system_instruction = instruction

    def reset_history(self) -> None:
        pass

    @property
    def history_length(self) -> int:
        return 0

    def trim_history(self, keep_last: int = 20) -> None:
        pass

    def inject_history(self, role: str, text: str) -> None:
        pass


class TestPhase3MemoryRAG(unittest.TestCase):
    def test_chunk_text_and_deterministic_ids(self) -> None:
        text = " ".join(f"word{i}" for i in range(180))
        chunks = chunk_text(text, chunk_size=200, overlap=40)
        self.assertGreater(len(chunks), 2)
        for c in chunks:
            self.assertLessEqual(len(c), 200)

        id1 = deterministic_point_id("fact:preferences:theme")
        id2 = deterministic_point_id("fact:preferences:theme")
        id3 = deterministic_point_id("fact:preferences:font")
        self.assertEqual(id1, id2)
        self.assertNotEqual(id1, id3)

    def test_document_ingest_retrieve_and_orchestrator_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = Path(tmpdir) / "memory.json"
            with patch("memory.vector_memory.config.QDRANT_URL", ""), \
                 patch("memory.vector_memory.config.GEMINI_API_KEY", ""):
                local = LocalMemory(mem_path)
                vec = VectorMemory(local)

                local.remember("preferences", "editor", "VS Code")
                local.record_episode("Deployed MCP bridge successfully", source="system")
                res = vec.ingest_document(
                    doc_id="android_spec",
                    text=(
                        "The Samsung Android companion pairs via Bluetooth Low Energy for proximity "
                        "and uses TLS encrypted Wi-Fi WebSockets with BiometricPrompt authentication."
                    ),
                    source="master_prompt.md",
                )
                self.assertIn("Ingested", res)

                hits = vec.retrieve_relevant_context("Samsung BiometricPrompt Wi-Fi")
                self.assertTrue(len(hits) >= 1)
                self.assertIn("BiometricPrompt", hits[0]["text"])

                # Verify Orchestrator automatically injects RAG context for the query
                llm = _CapturingLLM()
                with patch("core.orchestrator.config.MEMORY_PATH", mem_path):
                    orch = Orchestrator(llm_client=llm)
                    orch.memory = vec
                    list(orch.chat("How does Samsung BiometricPrompt connect over Wi-Fi?"))
                    self.assertIn("Retrieved Relevant Context (RAG)", llm.last_system_instruction)
                    self.assertIn("BiometricPrompt", llm.last_system_instruction)

                # Verify deletion cleans up chunks
                removed = local.delete_document("android_spec")
                self.assertGreater(removed, 0)

    def test_qdrant_upsert_uses_deterministic_id_and_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = Path(tmpdir) / "memory.json"
            local = LocalMemory(mem_path)
            vec = VectorMemory.__new__(VectorMemory)
            vec.local = local
            vec._store = local
            vec.qclient = MagicMock()
            vec.gclient = MagicMock()

            with patch.object(vec, "_get_embedding", return_value=[0.1, 0.2, 0.3]):
                vec.remember("preferences", "language", "Python")
                first_id = vec.qclient.upsert.call_args.kwargs["points"][0].id
                vec.remember("preferences", "language", "Kotlin")
                second_id = vec.qclient.upsert.call_args.kwargs["points"][0].id
                self.assertEqual(first_id, second_id)

                # Test threshold filtering on Qdrant search hits
                low_hit = MagicMock(score=0.30, payload={"category": "facts", "full_text": "irrelevant"})
                high_hit = MagicMock(score=0.88, payload={"category": "facts", "full_text": "Kotlin Android BLE"})
                vec.qclient.search.return_value = [high_hit, low_hit]
                results = vec.retrieve_relevant_context("Kotlin BLE", min_score=0.55)
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0]["text"], "Kotlin Android BLE")


if __name__ == "__main__":
    unittest.main()
