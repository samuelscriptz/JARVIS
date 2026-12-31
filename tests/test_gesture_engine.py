import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gesture_engine.gesture_classifier import (
    GesturePrediction,
    GestureStabilizer,
    classify_landmarks,
)
from gesture_engine.gesture_controller import GestureController, OneEuroFilter2D
from gesture_engine import gesture_config
from gesture_engine.hand_detector import HandDetection
from tools.base import get_tool


def _base_hand() -> list[tuple[float, float, float]]:
    """Build a neutral palm-normalized 21-landmark hand (wrist at 0.5, 0.8; middle MCP at 0.5, 0.5)."""
    lm = [(0.5, 0.8, 0.0)] * 21
    # Wrist
    lm[0] = (0.50, 0.80, 0.0)
    # Thumb base (curled inward by default)
    lm[1] = (0.44, 0.74, 0.0)
    lm[2] = (0.42, 0.65, 0.0)
    lm[3] = (0.45, 0.61, 0.0)
    lm[4] = (0.48, 0.59, 0.0)
    # MCP knuckles (palm_scale wrist->9 = 0.30)
    lm[5] = (0.43, 0.52, 0.0)
    lm[9] = (0.50, 0.50, 0.0)
    lm[13] = (0.57, 0.52, 0.0)
    lm[17] = (0.63, 0.56, 0.0)
    # Default: all 4 non-thumb fingers curled tightly
    _curl_finger(lm, 5, 6, 7, 8, x=0.43)
    _curl_finger(lm, 9, 10, 11, 12, x=0.50)
    _curl_finger(lm, 13, 14, 15, 16, x=0.57)
    _curl_finger(lm, 17, 18, 19, 20, x=0.63)
    return lm


def _extend_finger(lm, mcp, pip, dip, tip, x):
    my = lm[mcp][1]
    lm[pip] = (x, my - 0.10, 0.0)
    lm[dip] = (x, my - 0.18, 0.0)
    lm[tip] = (x, my - 0.25, 0.0)


def _curl_finger(lm, mcp, pip, dip, tip, x):
    my = lm[mcp][1]
    lm[pip] = (x, my - 0.05, 0.0)
    lm[dip] = (x, my + 0.02, 0.0)
    lm[tip] = (x, my + 0.06, 0.0)


class TestGestureEngine(unittest.TestCase):
    def test_classify_all_nine_gestures(self) -> None:
        # 1. Closed fist
        fist = _base_hand()
        self.assertEqual(classify_landmarks(fist).name, "closed_fist")

        # 2. Open palm
        palm = _base_hand()
        for f in ((5, 6, 7, 8, 0.43), (9, 10, 11, 12, 0.50), (13, 14, 15, 16, 0.57), (17, 18, 19, 20, 0.63)):
            _extend_finger(palm, *f)
        palm[4] = (0.28, 0.56, 0.0)
        self.assertEqual(classify_landmarks(palm).name, "open_palm")

        # 3. Thumbs up
        tup = _base_hand()
        tup[2] = (0.42, 0.65, 0.0)
        tup[4] = (0.42, 0.42, 0.0)
        self.assertEqual(classify_landmarks(tup).name, "thumbs_up")

        # 4. Thumbs down
        tdown = _base_hand()
        tdown[2] = (0.42, 0.65, 0.0)
        tdown[4] = (0.42, 0.88, 0.0)
        self.assertEqual(classify_landmarks(tdown).name, "thumbs_down")

        # 5. Index up
        idx = _base_hand()
        _extend_finger(idx, 5, 6, 7, 8, 0.43)
        self.assertEqual(classify_landmarks(idx).name, "index_up")

        # 6. Peace sign
        peace = _base_hand()
        _extend_finger(peace, 5, 6, 7, 8, 0.43)
        _extend_finger(peace, 9, 10, 11, 12, 0.50)
        self.assertEqual(classify_landmarks(peace).name, "peace_sign")

        # 7. Rock sign
        rock = _base_hand()
        _extend_finger(rock, 5, 6, 7, 8, 0.43)
        _extend_finger(rock, 17, 18, 19, 20, 0.63)
        self.assertEqual(classify_landmarks(rock).name, "rock_sign")

        # 8. Pinch (thumb + index close, others curled)
        pinch = _base_hand()
        pinch[4] = (0.43, 0.45, 0.0)
        pinch[8] = (0.44, 0.46, 0.0)
        self.assertEqual(classify_landmarks(pinch).name, "pinch")

        # 9. OK sign (thumb + index close, middle/ring/pinky extended)
        ok_lm = _base_hand()
        for f in ((9, 10, 11, 12, 0.50), (13, 14, 15, 16, 0.57), (17, 18, 19, 20, 0.63)):
            _extend_finger(ok_lm, *f)
        ok_lm[4] = (0.43, 0.44, 0.0)
        ok_lm[8] = (0.44, 0.45, 0.0)
        self.assertEqual(classify_landmarks(ok_lm).name, "ok_sign")

    def test_stabilizer_requires_majority_and_edge_latches(self) -> None:
        stab = GestureStabilizer(window_size=6, min_votes=4, min_confidence=0.80)
        # Single noisy frame does not trigger
        self.assertEqual(stab.update(GesturePrediction("thumbs_up", 0.92)), ("none", False))
        self.assertEqual(stab.update(GesturePrediction("thumbs_up", 0.92)), ("none", False))
        self.assertEqual(stab.update(GesturePrediction("thumbs_up", 0.92)), ("none", False))
        # 4th vote triggers edge once
        self.assertEqual(stab.update(GesturePrediction("thumbs_up", 0.92)), ("thumbs_up", True))
        # Holding does NOT re-trigger
        self.assertEqual(stab.update(GesturePrediction("thumbs_up", 0.92)), ("thumbs_up", False))
        self.assertEqual(stab.update(GesturePrediction("thumbs_up", 0.92)), ("thumbs_up", False))

    def test_one_euro_filter_smooths_jitter(self) -> None:
        flt = OneEuroFilter2D(min_cutoff=1.0, beta=0.02)
        xs = [500.0 + (10.0 if i % 2 == 0 else -10.0) for i in range(12)]
        outs = [flt.filter(x, 300.0, i * 0.033)[0] for i, x in enumerate(xs)]
        raw_span = max(xs[-6:]) - min(xs[-6:])
        smooth_span = max(outs[-6:]) - min(outs[-6:])
        self.assertLess(smooth_span, raw_span)

    def test_controller_actions_cooldown_and_callbacks(self) -> None:
        calls = []
        ctrl = GestureController(
            on_approve_pending=lambda: (calls.append("approve") or True, "Approved"),
            on_deny_pending=lambda: (calls.append("deny") or True, "Denied"),
            on_take_screenshot=lambda: (calls.append("shot") or True, "Saved PNG"),
            on_activate_jarvis=lambda: (calls.append("wake") or True, "Activated"),
        )
        ctrl.config["gesture_cooldown_ms"] = 1000

        res1 = ctrl.execute_gesture_action("thumbs_up", 0.95, now_sec=10.0)
        self.assertTrue(res1["executed"])
        # Within cooldown -> blocked
        res2 = ctrl.execute_gesture_action("thumbs_up", 0.95, now_sec=10.2)
        self.assertFalse(res2["executed"])
        self.assertEqual(res2["reason"], "cooldown")

        ctrl.execute_gesture_action("thumbs_down", 0.95, now_sec=12.0)
        ctrl.execute_gesture_action("ok_sign", 0.95, now_sec=14.0)
        ctrl.execute_gesture_action("peace_sign", 0.95, now_sec=16.0)
        self.assertEqual(calls, ["approve", "deny", "shot", "wake"])

    def test_settings_merge_preserves_existing_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_settings = Path(tmpdir) / "settings.json"
            fake_settings.write_text(json.dumps({"speaking_speed": 240, "tts_enabled": False}), encoding="utf-8")
            with patch.object(gesture_config, "SETTINGS_PATH", fake_settings):
                gesture_config.save_gesture_config({"cursor_sensitivity": 1.6, "gesture_cooldown_ms": 800})
                saved = json.loads(fake_settings.read_text(encoding="utf-8"))
                self.assertEqual(saved["speaking_speed"], 240)
                self.assertFalse(saved["tts_enabled"])
                self.assertEqual(saved["gesture_control"]["cursor_sensitivity"], 1.6)
                self.assertEqual(saved["gesture_control"]["gesture_cooldown_ms"], 800)

    def test_fastapi_gesture_endpoints_and_voice_tool(self) -> None:
        import api_server
        import tools.gesture  # noqa: F401

        client = TestClient(api_server.app)
        st = client.get("/api/gesture/status")
        self.assertEqual(st.status_code, 200)
        self.assertIn("running", st.json())

        cfg = client.get("/api/gesture/config")
        self.assertEqual(cfg.status_code, 200)
        self.assertIn("mappings", cfg.json())

        tool = get_tool("gesture_control")
        self.assertEqual(tool.risk_level, "safe")
        out = tool.execute(action="status")
        self.assertIn("Running:", out)

    def test_index_up_keeps_cursor_enabled_and_safe_clamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_settings = Path(tmpdir) / "settings.json"
            fake_settings.write_text(json.dumps({}), encoding="utf-8")
            with patch.object(gesture_config, "SETTINGS_PATH", fake_settings):
                ctrl = GestureController()
                ctrl.config["cursor_enabled"] = False
                ctrl.execute_gesture_action("index_up", 0.95, now_sec=1.0)
                self.assertTrue(ctrl.config["cursor_enabled"])
                # Pointing again after cooldown MUST NOT toggle cursor off
                ctrl.execute_gesture_action("index_up", 0.95, now_sec=5.0)
                self.assertTrue(ctrl.config["cursor_enabled"])

                with patch("pyautogui.size", return_value=(1920, 1080)):
                    x0, y0 = ctrl._map_roi_to_screen(0.0, 0.0)
                    x1, y1 = ctrl._map_roi_to_screen(1.0, 1.0)
                    self.assertEqual((x0, y0), (4, 4))
                    self.assertEqual((x1, y1), (1915, 1075))

    def test_cursor_move_error_surfaced_and_cross_app_actions(self) -> None:
        ctrl = GestureController()
        ctrl.config["cursor_enabled"] = True
        idx = _base_hand()
        _extend_finger(idx, 5, 6, 7, 8, 0.43)
        det = HandDetection(landmarks=idx)

        with patch("pyautogui.size", return_value=(1920, 1080)), \
             patch("pyautogui.moveTo", side_effect=RuntimeError("UIPI blocked")):
            ctrl.process_detections([det], now_sec=10.0)
            self.assertIn("UIPI blocked", ctrl.last_error)

        with patch("pyautogui.hotkey") as mock_hotkey:
            ctrl.config["mappings"]["rock_sign"] = "switch_window"
            res = ctrl.execute_gesture_action("rock_sign", 0.95, now_sec=12.0)
            self.assertTrue(res["executed"])
            mock_hotkey.assert_called_once_with("alt", "tab", _pause=False)

        with patch("pyautogui.scroll") as mock_scroll:
            ctrl._stabilizer.reset()
            peace_1 = _base_hand()
            _extend_finger(peace_1, 5, 6, 7, 8, 0.43)
            _extend_finger(peace_1, 9, 10, 11, 12, 0.50)
            peace_2 = list(peace_1)
            peace_2[12] = (0.50, peace_1[12][1] - 0.08, 0.0)  # move finger up -> scroll up
            for i in range(5):
                ctrl.process_detections([HandDetection(landmarks=peace_1)], now_sec=20.0 + i * 0.03)
            ctrl.process_detections([HandDetection(landmarks=peace_2)], now_sec=20.3)
            self.assertTrue(mock_scroll.called)


if __name__ == "__main__":
    unittest.main()
