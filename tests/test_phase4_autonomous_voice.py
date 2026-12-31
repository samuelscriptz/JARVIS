import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.autonomous_engine import AutonomousEngine
from voice import stt, tts


class TestPhase4AutonomousVoice(unittest.TestCase):
    def test_duplicate_alert_suppression_and_event_severity(self) -> None:
        captured = []
        engine = AutonomousEngine(
            orchestrator=MagicMock(),
            interval_seconds=60,
            event_callback=captured.append,
            alert_cooldown_sec=3600.0,
        )

        self.assertTrue(engine._should_emit_alert("ram_high"))
        self.assertFalse(engine._should_emit_alert("ram_high"))
        self.assertTrue(engine._should_emit_alert("battery_low"))

        with patch("core.autonomous_engine.append_autonomous_log"), \
             patch("core.autonomous_engine.get_pending_tasks", return_value=[]), \
             patch("core.autonomous_engine.get_overdue_and_today", return_value=[]), \
             patch("core.autonomous_engine._load_business_state", return_value={"primary_goals": []}):
            evt = engine.notify_event("GitHub Watcher", "New PR opened", severity="warning")

        self.assertEqual(evt["severity"], "warning")
        self.assertTrue(evt["speak_alert"])
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["trigger"], "GitHub Watcher")

    def test_tts_barge_in_and_api_interrupt(self) -> None:
        import api_server

        mock_engine = MagicMock()
        tts._engine = mock_engine
        tts._is_speaking = True
        try:
            res = api_server.api_voice_interrupt()
            self.assertTrue(res["interrupted"])
            self.assertFalse(tts.is_speaking())
            mock_engine.stop.assert_called_once()
        finally:
            tts._engine = None
            tts._is_speaking = False

    def test_stt_records_last_error_when_unavailable(self) -> None:
        with patch.object(stt, "_stt_available", False):
            out = stt.listen(interrupt_tts=False)
            self.assertIsNone(out)
            self.assertIn("not installed", stt.last_error())


if __name__ == "__main__":
    unittest.main()
