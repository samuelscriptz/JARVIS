import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from llm.base import ProviderTelemetry
from llm.gemini_client import GeminiClient
from llm.router import ProviderRouter
from services.device_security import SlidingWindowRateLimiter, detect_network_urls, ensure_tls_certificate


class TestSecurityHardeningSix(unittest.TestCase):
    def test_desktop_token_enforced_on_loopback_when_set(self) -> None:
        import api_server

        client = TestClient(api_server.app)
        secret = "test-desktop-secret-token-123"
        with patch.dict(os.environ, {"JARVIS_DESKTOP_TOKEN": secret}):
            # Public health stays accessible without token
            self.assertEqual(client.get("/api/health").status_code, 200)

            # Loopback /api/status without token is rejected with 401
            unauth = client.get("/api/status")
            self.assertEqual(unauth.status_code, 401)

            # Loopback /api/status with wrong token is rejected
            wrong = client.get("/api/status", headers={"Authorization": "Bearer wrong-token"})
            self.assertEqual(wrong.status_code, 401)

            # Loopback /api/status with matching Bearer token succeeds
            authed = client.get("/api/status", headers={"Authorization": f"Bearer {secret}"})
            self.assertEqual(authed.status_code, 200)

            # SSE ?token= accepted specifically for /api/autonomous/stream
            ok_sse, role = api_server.verify_remote_access("127.0.0.1", "/api/autonomous/stream", "", query_token=secret)
            self.assertTrue(ok_sse)
            self.assertEqual(role, "desktop")

            # Query token NOT accepted on other API paths
            ok_other, _ = api_server.verify_remote_access("127.0.0.1", "/api/status", "", query_token=secret)
            self.assertFalse(ok_other)

    def test_security_headers_present_on_responses(self) -> None:
        import api_server

        client = TestClient(api_server.app)
        res = client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(res.headers.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(res.headers.get("Cache-Control"), "no-store")
        self.assertIn("geolocation=()", res.headers.get("Permissions-Policy", ""))

    def test_http_rate_limiting_returns_429(self) -> None:
        import api_server

        client = TestClient(api_server.app)
        tight_limiter = SlidingWindowRateLimiter(max_attempts=2, window_sec=60.0)
        with patch.object(api_server, "_briefing_limiter", tight_limiter), \
             patch.object(api_server.autonomous_engine, "run_morning_briefing", return_value={"status": "ok"}):
            self.assertEqual(client.post("/api/autonomous/briefing").status_code, 200)
            self.assertEqual(client.post("/api/autonomous/briefing").status_code, 200)
            blocked = client.post("/api/autonomous/briefing")
            self.assertEqual(blocked.status_code, 429)

    def test_daily_cloud_token_spend_cap_and_rollover(self) -> None:
        telemetry = ProviderTelemetry()
        # Local Ollama tokens do not consume cloud cap
        telemetry.record_success("ollama", 10.0, prompt_tokens=5000, completion_tokens=5000)
        self.assertEqual(telemetry.get_daily_cloud_tokens(), 0)
        self.assertFalse(telemetry.is_spend_cap_exceeded(1000))

        # Cloud tokens count toward cap
        telemetry.record_success("gemini", 25.0, prompt_tokens=600, completion_tokens=500)
        self.assertEqual(telemetry.get_daily_cloud_tokens(), 1100)
        self.assertTrue(telemetry.is_spend_cap_exceeded(1000))
        self.assertFalse(telemetry.is_spend_cap_exceeded(0))  # 0 = unlimited

        # UTC day rollover resets counter
        telemetry._budget_date = "2000-01-01"
        self.assertEqual(telemetry.get_daily_cloud_tokens(), 0)
        self.assertFalse(telemetry.is_spend_cap_exceeded(1000))

        # GeminiClient.send blocks cloud calls once cap is reached
        client = GeminiClient.__new__(GeminiClient)
        client._system_instruction = "Test"
        client._history = []
        client._messages = []
        client._router = ProviderRouter()
        client._telemetry = ProviderTelemetry()
        client._telemetry.record_success("gemini", 10.0, prompt_tokens=900, completion_tokens=200)
        client.last_provider_used = "gemini"

        with patch("llm.gemini_client.config.DAILY_TOKEN_CAP", 1000), \
             patch.object(client, "_try_ollama_once", side_effect=RuntimeError("Ollama offline")), \
             patch.object(client, "_generate_with_retries") as mock_gemini:
            output = "".join(client.send("hello"))
            self.assertIn("Daily cloud token cap", output)
            mock_gemini.assert_not_called()

    def test_tls_certificate_generation_and_https_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cert_path, key_path, fingerprint = ensure_tls_certificate(Path(tmpdir))
            self.assertTrue(Path(cert_path).is_file())
            self.assertTrue(Path(key_path).is_file())
            self.assertEqual(len(fingerprint), 64)

            # Reusing existing cert returns identical fingerprint
            _, _, fp2 = ensure_tls_certificate(Path(tmpdir))
            self.assertEqual(fp2, fingerprint)

        with patch("config.TLS_ENABLED", True):
            net = detect_network_urls(port=8899)
            self.assertEqual(net["scheme"], "https")
            if net["preferred_url"]:
                self.assertTrue(net["preferred_url"].startswith("https://"))

    def test_production_mode_disables_docs_and_hides_stt_exception(self) -> None:
        import api_server

        try:
            with patch.dict(os.environ, {"JARVIS_ENV": "production"}):
                import config
                importlib.reload(config)
                importlib.reload(api_server)

                prod_client = TestClient(api_server.app)
                self.assertEqual(prod_client.get("/docs").status_code, 404)
                self.assertEqual(prod_client.get("/openapi.json").status_code, 404)

                with patch("voice.live_stt.transcribe_file", return_value=""), \
                     patch("speech_recognition.AudioFile", side_effect=RuntimeError("SENSITIVE_INTERNAL_TRACE")):
                    res = prod_client.post(
                        "/api/stt",
                        files={"audio": ("clip.wav", b"RIFF0000WAVEfmt ", "audio/wav")},
                    )
                    self.assertEqual(res.status_code, 500)
                    self.assertNotIn("SENSITIVE_INTERNAL_TRACE", res.json()["detail"])
        finally:
            import config
            importlib.reload(config)
            importlib.reload(api_server)


if __name__ == "__main__":
    unittest.main()
