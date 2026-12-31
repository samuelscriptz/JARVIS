import io
import os
import sys
import unittest
import wave
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)
    return buf.getvalue()


class TestWakeAndClap(unittest.TestCase):
    def test_matches_wake_phrase(self) -> None:
        import api_server

        self.assertTrue(api_server.matches_wake_phrase("hey jarvis"))
        self.assertTrue(api_server.matches_wake_phrase("Jarvis"))
        self.assertTrue(api_server.matches_wake_phrase("Hey Jarvis what time is it"))
        self.assertFalse(api_server.matches_wake_phrase("harvest season"))
        self.assertFalse(api_server.matches_wake_phrase(""))

    def test_wake_detect_endpoint(self) -> None:
        import api_server

        client = TestClient(api_server.app)
        wav_bytes = _make_wav_bytes()

        with patch("voice.live_stt.transcribe_file", return_value=""), \
             patch("speech_recognition.Recognizer.record", return_value=object()), \
             patch("speech_recognition.Recognizer.recognize_google", return_value="hey jarvis"):
            res = client.post("/api/wake-detect", files={"audio": ("wake.wav", wav_bytes, "audio/wav")})
            self.assertEqual(res.status_code, 200)
            self.assertTrue(res.json()["detected"])

        with patch("voice.live_stt.transcribe_file", return_value=""), \
             patch("speech_recognition.Recognizer.record", return_value=object()), \
             patch("speech_recognition.Recognizer.recognize_google", return_value="open the window"):
            res2 = client.post("/api/wake-detect", files={"audio": ("wake.wav", wav_bytes, "audio/wav")})
            self.assertEqual(res2.status_code, 200)
            self.assertFalse(res2.json()["detected"])


if __name__ == "__main__":
    unittest.main()
