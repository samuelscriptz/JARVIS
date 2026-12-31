import math
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools.phone  # noqa: F401
from tools.base import get_tool
from voice.speaker_verify import enroll_speaker, verify_speaker


def _write_synth_wav(path: Path, freqs: list[float], duration_sec: float = 0.6, rate: int = 16000) -> None:
    t = np.linspace(0, duration_sec, int(rate * duration_sec), endpoint=False)
    sig = sum(0.25 * np.sin(2.0 * math.pi * f * t) for f in freqs)
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())


class TestVoiceCallAndTodo(unittest.TestCase):
    def test_phone_find_is_safe_and_phone_call_dispatches(self) -> None:
        find_tool = get_tool("phone_find")
        self.assertEqual(find_tool.risk_level, "safe")

        call_tool = get_tool("phone_call")
        self.assertEqual(call_tool.risk_level, "confirm-required")

        class _FakeDev:
            device_id = "dev_test"
            device_name = "Samsung S24"
            revoked = False

        class _FakeTransport:
            def __init__(self) -> None:
                self.sent = []

            def dispatch_command(self, device_id: str, action: str, params: dict) -> dict:
                self.sent.append((device_id, action, params))
                return {"delivered": True}

        fake_transport = _FakeTransport()
        with patch("tools.phone._resolve_device", return_value=(_FakeDev(), fake_transport, "")):
            out = call_tool.execute(target="Mom")
            self.assertIn("Dispatched call to 'Mom'", out)
            self.assertEqual(fake_transport.sent, [("dev_test", "place_call", {"target": "Mom"})])

    def test_speaker_verification_distinguishes_voices(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vp = tmp / "voiceprint.npy"
            user_wav_1 = tmp / "user1.wav"
            user_wav_2 = tmp / "user2.wav"
            other_wav = tmp / "other.wav"

            _write_synth_wav(user_wav_1, [140.0, 420.0, 980.0])
            _write_synth_wav(user_wav_2, [142.0, 425.0, 975.0])
            _write_synth_wav(other_wav, [260.0, 1400.0, 3200.0])

            enroll_speaker(user_wav_1, voiceprint_path=vp)
            ok_same, score_same = verify_speaker(user_wav_2, threshold=0.85, voiceprint_path=vp)
            ok_other, score_other = verify_speaker(other_wav, threshold=0.85, voiceprint_path=vp)

            self.assertTrue(ok_same)
            self.assertGreater(score_same, score_other)
            self.assertFalse(ok_other)

    def test_tasks_complete_and_speaker_status_endpoints(self) -> None:
        import api_server

        client = TestClient(api_server.app)
        res_spk = client.get("/api/voice/speaker")
        self.assertEqual(res_spk.status_code, 200)
        self.assertIn("enrolled", res_spk.json())

        with patch("tools.tasks.complete_task", return_value="Completed task 'Call Mom'"):
            res_task = client.post("/api/tasks/complete", json={"title": "Call Mom"})
            self.assertEqual(res_task.status_code, 200)
            self.assertIn("Completed", res_task.json()["message"])


if __name__ == "__main__":
    unittest.main()
