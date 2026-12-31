import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gesture_engine.gesture_controller import GestureController
from gesture_engine.hand_detector import HandDetection
from llm.ollama_client import OllamaProvider


def _make_pinch_hand(pinch_gap: float) -> list[tuple[float, float, float]]:
    lm = [(0.50, 0.80, 0.0)] * 21
    lm[0] = (0.50, 0.80, 0.0)
    lm[5] = (0.43, 0.52, 0.0)
    lm[9] = (0.50, 0.50, 0.0)
    lm[13] = (0.57, 0.52, 0.0)
    lm[17] = (0.63, 0.56, 0.0)
    # Curl middle/ring/pinky
    for mcp, pip, dip, tip, x in (
        (9, 10, 11, 12, 0.50),
        (13, 14, 15, 16, 0.57),
        (17, 18, 19, 20, 0.63),
    ):
        lm[pip] = (x, 0.47, 0.0)
        lm[dip] = (x, 0.54, 0.0)
        lm[tip] = (x, 0.58, 0.0)
    # Place thumb tip & index tip separated by pinch_gap (palm_scale = 0.30)
    lm[2] = (0.42, 0.65, 0.0)
    lm[3] = (0.43, 0.58, 0.0)
    lm[4] = (0.43, 0.44, 0.0)
    lm[6] = (0.43, 0.47, 0.0)
    lm[7] = (0.43, 0.45, 0.0)
    lm[8] = (0.43 + pinch_gap * 0.30, 0.44, 0.0)
    return lm


class TestLocalAIStack(unittest.TestCase):
    def test_ollama_provider_executes_tool_loop_locally(self) -> None:
        prov = OllamaProvider(system_instruction="Test", model="qwen2.5:7b")

        r1 = MagicMock(status_code=200)
        r1.json.return_value = {
            "prompt_eval_count": 20,
            "eval_count": 10,
            "message": {
                "content": "",
                "tool_calls": [{"id": "c1", "function": {"name": "get_current_time", "arguments": {}}}],
            },
        }
        r2 = MagicMock(status_code=200)
        r2.json.return_value = {
            "prompt_eval_count": 30,
            "eval_count": 12,
            "message": {"content": "It is noon."},
        }

        fake_tool = MagicMock()
        fake_tool.execute.return_value = "12:00 PM"
        with patch("llm.ollama_client.requests.post", side_effect=[r1, r2]) as mock_post, \
             patch("llm.ollama_client.get_tool", return_value=fake_tool):
            out = "".join(prov.send("what time is it?"))
            self.assertIn("[Tool: get_current_time]", out)
            self.assertIn("It is noon.", out)
            self.assertEqual(prov.get_telemetry()["local_only"], True)
            self.assertEqual(prov.get_telemetry()["model"], "qwen2.5:7b")
            sent_payload = mock_post.call_args_list[0].kwargs["json"]
            self.assertEqual(sent_payload["keep_alive"], "60s")
            self.assertEqual(sent_payload["options"]["num_ctx"], 2048)

    def test_ollama_models_sorted_low_to_high_and_switch_unloads_previous(self) -> None:
        import api_server

        fake_tags = [
            {"name": "qwen2.5:7b", "size": 4_683_087_332, "details": {"parameter_size": "7.6B"}, "capabilities": ["completion", "tools"]},
            {"name": "qwen2.5:1.5b", "size": 986_061_892, "details": {"parameter_size": "1.5B"}, "capabilities": ["completion", "tools"]},
            {"name": "qwen2.5:3b", "size": 1_929_900_000, "details": {"parameter_size": "3.1B"}, "capabilities": ["completion", "tools"]},
        ]
        mock_tags_resp = MagicMock(status_code=200)
        mock_tags_resp.json.return_value = {"models": fake_tags}
        mock_tags_resp.raise_for_status.return_value = None

        mock_unload_resp = MagicMock(status_code=200)
        client = TestClient(api_server.app)

        orig_model = api_server.orchestrator.llm.model
        try:
            with patch("llm.ollama_client.requests.get", return_value=mock_tags_resp):
                res = client.get("/api/llm/models")
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertEqual(
                [m["name"] for m in body["models"]],
                ["qwen2.5:1.5b", "qwen2.5:3b", "qwen2.5:7b"],
            )
            self.assertEqual(body["keep_alive"], "60s")
            self.assertEqual(body["num_ctx"], 2048)

            with patch("llm.ollama_client.requests.post", return_value=mock_unload_resp) as mock_post, \
                 patch.object(api_server, "_save_settings"):
                sw = client.post("/api/llm/model", json={"model": "qwen2.5:3b"})
            self.assertEqual(sw.status_code, 200)
            sw_body = sw.json()
            self.assertEqual(sw_body["active_model"], "qwen2.5:3b")
            if orig_model != "qwen2.5:3b":
                self.assertTrue(sw_body["previous_unloaded"])
                unload_payload = mock_post.call_args.kwargs["json"]
                self.assertEqual(unload_payload["model"], orig_model)
                self.assertEqual(unload_payload["keep_alive"], 0)
        finally:
            api_server.orchestrator.llm.set_model(orig_model, unload_previous=False)

    def test_schmitt_trigger_pinch_clicks_immediately_and_hysteresis_releases(self) -> None:
        ctrl = GestureController()
        ctrl.config["cursor_enabled"] = True

        with patch("pyautogui.size", return_value=(1920, 1080)), \
             patch("pyautogui.moveTo"), \
             patch("pyautogui.click") as mock_click:
            # Frame 1: sharp pinch (<0.38) triggers click immediately without 4-of-6 wait
            ctrl.process_detections([HandDetection(landmarks=_make_pinch_hand(0.20))], now_sec=10.0)
            self.assertEqual(mock_click.call_count, 1)

            # Frame 2: holding pinch (even past debounce) MUST NOT re-click
            ctrl.process_detections([HandDetection(landmarks=_make_pinch_hand(0.20))], now_sec=11.0)
            self.assertEqual(mock_click.call_count, 1)

            # Frame 3: mid-gap (0.45, inside hysteresis deadband) stays latched
            ctrl.process_detections([HandDetection(landmarks=_make_pinch_hand(0.45))], now_sec=11.5)
            ctrl.process_detections([HandDetection(landmarks=_make_pinch_hand(0.20))], now_sec=12.0)
            self.assertEqual(mock_click.call_count, 1)

            # Frame 4: release wide (>0.50), then pinch again -> triggers 2nd click
            ctrl.process_detections([HandDetection(landmarks=_make_pinch_hand(0.70))], now_sec=12.5)
            ctrl.process_detections([HandDetection(landmarks=_make_pinch_hand(0.20))], now_sec=13.0)
            self.assertEqual(mock_click.call_count, 2)

    def test_local_tts_and_status_endpoints(self) -> None:
        import api_server

        client = TestClient(api_server.app)
        st = client.get("/api/voice/local-status")
        self.assertEqual(st.status_code, 200)
        body = st.json()
        self.assertEqual(body["llm_backend"], "ollama")
        self.assertEqual(body["ollama_model"], "qwen2.5:7b")
        self.assertEqual(body["kokoro_voice"], "am_adam")

        with patch("voice.kokoro_tts.synthesize_wav_bytes", return_value=b"RIFF0000WAVEfmt "):
            res = client.post("/api/tts", json={"text": "Hello sir", "voice": "am_adam"})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.headers["content-type"], "audio/wav")


if __name__ == "__main__":
    unittest.main()
