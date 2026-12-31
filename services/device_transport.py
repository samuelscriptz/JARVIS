"""DeviceTransport — Wi-Fi WebSocket command channel & BLE proximity discovery."""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from typing import Any, Optional

from services.device_manager import DeviceManager
from services.device_security import DeviceSecurityError

# Standard 128-bit GATT Service UUID advertised by the J.A.R.V.I.S. Android Companion
JARVIS_BLE_SERVICE_UUID = "7a520001-8c3b-4d4a-9b1f-4a7e8f1c0001"


class DeviceTransportManager:
    """Manages active Wi-Fi WebSocket sessions and dispatches authenticated commands."""

    def __init__(self, manager: DeviceManager) -> None:
        self.manager = manager
        self._lock = threading.RLock()
        self._sessions: dict[str, tuple[Any, asyncio.AbstractEventLoop]] = {}
        self._pending_acks: dict[str, dict[str, Any]] = {}

    def register_session(self, device_id: str, websocket: Any, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._sessions[device_id] = (websocket, loop)
        self.manager.mark_connected(device_id, True)

    def unregister_session(self, device_id: str) -> None:
        with self._lock:
            self._sessions.pop(device_id, None)
        self.manager.mark_connected(device_id, False)

    def is_online(self, device_id: str) -> bool:
        with self._lock:
            return device_id in self._sessions

    def handle_incoming_message(self, device_id: str, raw_msg: dict[str, Any]) -> None:
        """Process telemetry updates and command acknowledgements from the phone."""
        msg_type = raw_msg.get("type", "")
        if msg_type == "status_update":
            self.manager.update_status(device_id, raw_msg.get("payload", {}))
        elif msg_type == "command_ack":
            cmd_id = raw_msg.get("command_id", "")
            with self._lock:
                entry = self._pending_acks.get(cmd_id)
                if entry:
                    entry["response"] = raw_msg
                    entry["event"].set()

    async def close_session(self, device_id: str) -> None:
        with self._lock:
            pair = self._sessions.pop(device_id, None)
        if pair:
            ws, _ = pair
            try:
                await ws.close(code=4003, reason="Device revoked")
            except Exception:
                pass
        self.manager.mark_connected(device_id, False)

    def dispatch_command(
        self,
        device_id: str,
        action: str,
        params: Optional[dict[str, Any]] = None,
        timeout_sec: float = 10.0,
    ) -> dict[str, Any]:
        """Send an authenticated command to a live connected phone over Wi-Fi WebSocket."""
        dev = self.manager.get_device(device_id)
        if not dev or dev.revoked:
            raise DeviceSecurityError(f"Device '{device_id}' is not paired or has been revoked.")

        with self._lock:
            session = self._sessions.get(device_id)
        if not session:
            return {
                "delivered": False,
                "device_id": device_id,
                "action": action,
                "error": f"Device '{dev.device_name}' ({device_id}) is currently offline over Wi-Fi.",
            }

        ws, loop = session
        cmd_id = f"cmd_{uuid.uuid4().hex[:10]}"
        ack_evt = threading.Event()
        with self._lock:
            self._pending_acks[cmd_id] = {"event": ack_evt, "response": None}

        envelope = json.dumps({
            "type": "command",
            "command_id": cmd_id,
            "action": action,
            "params": params or {},
        })

        try:
            fut = asyncio.run_coroutine_threadsafe(ws.send_text(envelope), loop)
            fut.result(timeout=3.0)
            acked = ack_evt.wait(timeout=timeout_sec)
            with self._lock:
                entry = self._pending_acks.pop(cmd_id, None)
            if acked and entry and entry.get("response"):
                return {
                    "delivered": True,
                    "device_id": device_id,
                    "action": action,
                    "ack": entry["response"],
                }
            return {
                "delivered": True,
                "device_id": device_id,
                "action": action,
                "note": "Command transmitted over Wi-Fi; awaiting phone acknowledgement.",
            }
        except Exception as exc:
            with self._lock:
                self._pending_acks.pop(cmd_id, None)
            return {
                "delivered": False,
                "device_id": device_id,
                "action": action,
                "error": str(exc),
            }


async def discover_ble_companions(timeout_sec: float = 4.0) -> dict[str, Any]:
    """Scan nearby BLE advertisements for JARVIS companion proximity hints.

    Security Note: BLE discovery is strictly advisory (proximity/pairing assistance)
    and is NEVER treated as proof of device authorization.
    """
    try:
        from bleak import BleakScanner
    except ImportError:
        return {
            "available": False,
            "devices": [],
            "message": "bleak is not installed. Run: pip install bleak (Wi-Fi pairing still works without BLE).",
        }

    found: list[dict[str, Any]] = []
    devices = await BleakScanner.discover(timeout=timeout_sec, return_adv=True)
    for _addr, (dev, adv) in devices.items():
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        if JARVIS_BLE_SERVICE_UUID in uuids or (dev.name and "jarvis" in dev.name.lower()):
            found.append({
                "name": dev.name or "Unknown BLE Device",
                "address": dev.address,
                "rssi": adv.rssi,
                "service_uuids": uuids,
            })
    return {"available": True, "devices": found}
