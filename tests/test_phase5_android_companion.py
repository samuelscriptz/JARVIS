import base64
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import api.devices as devices_api
import tools.phone  # noqa: F401
from services.device_manager import DeviceManager
from services.device_security import (
    DeviceSecurityError,
    DeviceSecurityManager,
    RateLimitExceededError,
    ReplayAttackError,
    dpapi_protect,
    dpapi_unprotect,
)
from services.device_transport import DeviceTransportManager
from tools.base import get_tool


def _generate_phone_keypair():
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_pem = priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv, pub_pem


def _sign_challenge(priv, device_id: str, nonce: str, ts: float) -> str:
    payload = f"{device_id}:{nonce}:{int(ts)}".encode("utf-8")
    sig = priv.sign(payload, ec.ECDSA(hashes.SHA256()))
    return base64.b64encode(sig).decode("utf-8")


class TestPhase5AndroidCompanion(unittest.TestCase):
    def test_dpapi_roundtrip(self) -> None:
        secret = b"jarvis-ecdsa-private-key-bytes"
        protected = dpapi_protect(secret)
        self.assertNotEqual(protected, secret)
        self.assertEqual(dpapi_unprotect(protected), secret)

    def test_pairing_challenge_replay_and_rate_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            sec = DeviceSecurityManager(storage_dir=Path(tmpdir))
            mgr = DeviceManager(storage_dir=Path(tmpdir), security=sec)
            priv, pub_pem = _generate_phone_keypair()

            sess = mgr.initiate_pairing(device_name_hint="Galaxy S24")
            # Wrong pairing code rejected
            with self.assertRaises(DeviceSecurityError):
                mgr.complete_pairing(
                    pairing_token=sess["pairing_token"],
                    pairing_code="000000" if sess["pairing_code"] != "000000" else "999999",
                    device_name="Galaxy S24",
                    device_public_key_pem=pub_pem,
                )

            # Correct pairing succeeds once
            dev = mgr.complete_pairing(
                pairing_token=sess["pairing_token"],
                pairing_code=sess["pairing_code"],
                device_name="Galaxy S24",
                device_public_key_pem=pub_pem,
            )
            self.assertEqual(dev.device_name, "Galaxy S24")

            # Reusing pairing token fails
            with self.assertRaises(DeviceSecurityError):
                mgr.complete_pairing(
                    pairing_token=sess["pairing_token"],
                    pairing_code=sess["pairing_code"],
                    device_name="Rogue",
                    device_public_key_pem=pub_pem,
                )

            # Valid challenge-response succeeds
            ch = sec.issue_challenge(dev.device_id)
            sig = _sign_challenge(priv, dev.device_id, ch["nonce"], ch["timestamp"])
            self.assertTrue(
                sec.verify_signed_challenge(dev.device_id, dev.public_key_pem, ch["nonce"], ch["timestamp"], sig)
            )

            # Replaying the exact same nonce is blocked
            with self.assertRaises(ReplayAttackError):
                sec.verify_signed_challenge(dev.device_id, dev.public_key_pem, ch["nonce"], ch["timestamp"], sig)

            # Stale timestamp outside clock skew is blocked
            ch2 = sec.issue_challenge(dev.device_id)
            stale_ts = time.time() - 300.0
            sig2 = _sign_challenge(priv, dev.device_id, ch2["nonce"], stale_ts)
            with self.assertRaises(ReplayAttackError):
                sec.verify_signed_challenge(dev.device_id, dev.public_key_pem, ch2["nonce"], stale_ts, sig2)

            # Rate limiting triggers after max_attempts
            sec.rate_limiter.max_attempts = 2
            sec.rate_limiter.check("flood_dev")
            sec.rate_limiter.check("flood_dev")
            with self.assertRaises(RateLimitExceededError):
                sec.rate_limiter.check("flood_dev")

    def test_api_pairing_websocket_auth_tools_and_revocation(self) -> None:
        import api_server

        with tempfile.TemporaryDirectory() as tmpdir:
            sec = DeviceSecurityManager(storage_dir=Path(tmpdir))
            mgr = DeviceManager(storage_dir=Path(tmpdir), security=sec)
            transport = DeviceTransportManager(mgr)
            priv, pub_pem = _generate_phone_keypair()

            with patch.object(devices_api, "_device_manager", mgr), \
                 patch.object(devices_api, "_device_transport", transport):
                client = TestClient(api_server.app)

                # 1. Initiate & Complete pairing via REST
                init_resp = client.post("/api/devices/pair/initiate", json={"device_name_hint": "Samsung S24"})
                self.assertEqual(init_resp.status_code, 200)
                init_data = init_resp.json()

                comp_resp = client.post(
                    "/api/devices/pair/complete",
                    json={
                        "pairing_token": init_data["pairing_token"],
                        "pairing_code": init_data["pairing_code"],
                        "device_name": "Samsung S24",
                        "device_public_key_pem": pub_pem,
                    },
                )
                self.assertEqual(comp_resp.status_code, 200)
                dev_id = comp_resp.json()["device"]["device_id"]

                # 2. Authenticate over WebSocket with challenge-response & push battery telemetry
                with client.websocket_connect(f"/ws/devices/{dev_id}") as ws:
                    ch_msg = json.loads(ws.receive_text())
                    self.assertEqual(ch_msg["type"], "challenge")
                    sig = _sign_challenge(priv, dev_id, ch_msg["nonce"], ch_msg["timestamp"])
                    ws.send_text(json.dumps({
                        "type": "challenge_response",
                        "nonce": ch_msg["nonce"],
                        "timestamp": ch_msg["timestamp"],
                        "signature": sig,
                    }))
                    auth_ok = json.loads(ws.receive_text())
                    self.assertEqual(auth_ok["type"], "auth_ok")
                    session_token = auth_ok["session_token"]
                    self.assertTrue(len(session_token.split(".")) == 4)

                    # Verify remote access control (Tailscale / LAN IP requires valid Bearer token)
                    ok_no_tok, _ = api_server.verify_remote_access("100.64.1.25", "/api/mobile/hud", "")
                    self.assertFalse(ok_no_tok)
                    ok_with_tok, auth_dev = api_server.verify_remote_access(
                        "100.64.1.25", "/api/mobile/hud", f"Bearer {session_token}"
                    )
                    self.assertTrue(ok_with_tok)
                    self.assertEqual(auth_dev, dev_id)

                    ws.send_text(json.dumps({
                        "type": "status_update",
                        "payload": {"battery_level": 82, "is_charging": True, "companion_unlocked": True},
                    }))
                    # Verify status visible via REST + phone_status tool + /api/mobile/hud
                    time.sleep(0.05)
                    st_resp = client.get(f"/api/devices/{dev_id}/status")
                    self.assertEqual(st_resp.status_code, 200)
                    self.assertEqual(st_resp.json()["battery_level"], 82)
                    self.assertTrue(st_resp.json()["connected"])

                    hud_resp = client.get("/api/mobile/hud")
                    self.assertEqual(hud_resp.status_code, 200)
                    hud_data = hud_resp.json()
                    self.assertIn("system", hud_data)
                    self.assertIn("tasks", hud_data)
                    self.assertIn("network", hud_data)

                    status_out = get_tool("phone_status").execute()
                    self.assertIn("82%", status_out)
                    self.assertIn("ONLINE", status_out)

                # 3. Verify all phone tools risk levels
                for safe_tool in ("phone_status", "phone_find", "phone_stop_ring"):
                    self.assertEqual(get_tool(safe_tool).risk_level, "safe")
                for risky in ("phone_wake", "phone_unlock_request", "phone_call", "phone_send_notification", "phone_lock"):
                    self.assertEqual(get_tool(risky).risk_level, "confirm-required")

                # 4. Revoke device and confirm access + session token are denied immediately
                del_resp = client.delete(f"/api/devices/{dev_id}")
                self.assertEqual(del_resp.status_code, 200)
                self.assertEqual(client.get(f"/api/devices/{dev_id}/status").status_code, 404)
                ok_revoked, _ = api_server.verify_remote_access(
                    "100.64.1.25", "/api/mobile/hud", f"Bearer {session_token}"
                )
                self.assertFalse(ok_revoked)


if __name__ == "__main__":
    unittest.main()
