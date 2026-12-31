"""DeviceManager — manages paired Android companions, status, and revocation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import uuid
from typing import Any, Optional

import config
from services.device_security import (
    DeviceSecurityError,
    DeviceSecurityManager,
    detect_network_urls,
    log_auth_event,
)


@dataclass
class PairedDevice:
    """Represents a paired Samsung/Android companion device."""
    device_id: str
    device_name: str
    platform: str = "android"
    public_key_pem: str = ""
    capabilities: list[str] = field(default_factory=lambda: [
        "status",
        "wake_screen",
        "biometric_auth_request",
        "ring_find",
        "stop_ring",
        "place_call",
        "notification",
        "lock_companion",
    ])
    paired_at: str = ""
    last_seen: str = ""
    wifi_address: str = ""
    ble_address: str = ""
    connected: bool = False
    revoked: bool = False
    battery_level: Optional[int] = None
    is_charging: Optional[bool] = None
    screen_on: Optional[bool] = None
    companion_unlocked: bool = False

    def public_view(self) -> dict[str, Any]:
        """Return safe device info without raw cryptographic material if unneeded."""
        d = asdict(self)
        d.pop("public_key_pem", None)
        return d


class DeviceManager:
    """Stores paired devices, tracks live telemetry, and enforces revocation."""

    def __init__(
        self,
        storage_dir: Optional[Path] = None,
        security: Optional[DeviceSecurityManager] = None,
    ) -> None:
        self.storage_dir = storage_dir or (config.WORKSPACE_DIR / "devices")
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self.storage_dir / "paired_devices.json"
        self.security = security or DeviceSecurityManager(storage_dir=self.storage_dir)
        self._lock = threading.RLock()
        self._devices: dict[str, PairedDevice] = self._load()

    def _load(self) -> dict[str, PairedDevice]:
        if not self._db_path.exists():
            return {}
        try:
            raw = json.loads(self._db_path.read_text(encoding="utf-8"))
            devices: dict[str, PairedDevice] = {}
            for dev_id, item in raw.items():
                # Runtime connection starts disconnected on fresh boot
                item["connected"] = False
                devices[dev_id] = PairedDevice(**item)
            return devices
        except Exception:
            return {}

    def _save(self) -> None:
        data = {dev_id: asdict(dev) for dev_id, dev in self._devices.items()}
        self._db_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def initiate_pairing(self, device_name_hint: str = "", host_hint: str = "") -> dict[str, Any]:
        """Create a pairing QR/code payload with ordered Tailscale + LAN candidate endpoints."""
        session = self.security.create_pairing_session(device_name_hint=device_name_hint)
        port = int(getattr(config, "API_PORT", 8899))
        net = detect_network_urls(port=port)
        chosen_server = net["preferred_url"]
        if not net["tailscale_active"] and not net["lan_ip"] and host_hint:
            chosen_server = host_hint

        # Build deduplicated ordered candidate list (Tailscale overlay, then LAN underlay, then host_hint)
        raw_candidates = [
            net.get("tailscale_url", ""),
            net.get("lan_url", ""),
            host_hint.rstrip("/") if host_hint and "127.0.0.1" not in host_hint and "localhost" not in host_hint else "",
        ]
        endpoints: list[str] = []
        for url in raw_candidates:
            if url and url not in endpoints:
                endpoints.append(url)
        if not endpoints and chosen_server:
            endpoints.append(chosen_server)

        session["server_url"] = chosen_server
        session["endpoints"] = endpoints
        session["network"] = net
        session["qr_payload"] = json.dumps({
            "server": chosen_server,
            "endpoints": endpoints,
            "fallback_servers": endpoints,
            "pairing_token": session["pairing_token"],
            "pairing_code": session["pairing_code"],
            "desktop_fingerprint": session["desktop_fingerprint"],
        })
        return session

    def complete_pairing(
        self,
        pairing_token: str,
        pairing_code: str,
        device_name: str,
        device_public_key_pem: str,
        platform: str = "android",
        capabilities: Optional[list[str]] = None,
        wifi_address: str = "",
        ble_address: str = "",
    ) -> PairedDevice:
        """Validate pairing code + Android Keystore public key and register the device."""
        self.security.validate_public_key_pem(device_public_key_pem)
        self.security.consume_pairing_session(pairing_token, pairing_code, client_key=device_name or "android")

        now_iso = datetime.now(timezone.utc).isoformat()
        device_id = f"dev_{uuid.uuid4().hex[:12]}"
        device = PairedDevice(
            device_id=device_id,
            device_name=device_name.strip() or "Samsung Android",
            platform=platform,
            public_key_pem=device_public_key_pem,
            capabilities=capabilities or PairedDevice(device_id="", device_name="").capabilities,
            paired_at=now_iso,
            last_seen=now_iso,
            wifi_address=wifi_address,
            ble_address=ble_address,
            connected=False,
            revoked=False,
        )
        with self._lock:
            self._devices[device_id] = device
            self._save()

        log_auth_event("pair_complete", device_id, True, f"Paired '{device.device_name}'")
        return device

    def list_devices(self, include_revoked: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            return [
                d.public_view()
                for d in self._devices.values()
                if include_revoked or not d.revoked
            ]

    def get_device(self, device_id: str) -> Optional[PairedDevice]:
        with self._lock:
            return self._devices.get(device_id)

    def get_primary_device(self) -> Optional[PairedDevice]:
        """Return the active (prefer connected) non-revoked paired device."""
        with self._lock:
            active = [d for d in self._devices.values() if not d.revoked]
            if not active:
                return None
            for d in active:
                if d.connected:
                    return d
            return active[0]

    def mark_connected(self, device_id: str, connected: bool, wifi_address: str = "") -> None:
        with self._lock:
            dev = self._devices.get(device_id)
            if not dev:
                return
            dev.connected = connected
            dev.last_seen = datetime.now(timezone.utc).isoformat()
            if wifi_address:
                dev.wifi_address = wifi_address
            self._save()

    def update_status(self, device_id: str, status_data: dict[str, Any]) -> PairedDevice:
        with self._lock:
            dev = self._devices.get(device_id)
            if not dev or dev.revoked:
                raise DeviceSecurityError(f"Device '{device_id}' is not registered or has been revoked.")
            if "battery_level" in status_data:
                dev.battery_level = status_data["battery_level"]
            if "is_charging" in status_data:
                dev.is_charging = status_data["is_charging"]
            if "screen_on" in status_data:
                dev.screen_on = status_data["screen_on"]
            if "companion_unlocked" in status_data:
                dev.companion_unlocked = bool(status_data["companion_unlocked"])
            dev.last_seen = datetime.now(timezone.utc).isoformat()
            self._save()
            return dev

    def revoke_device(self, device_id: str) -> bool:
        """Revoke a paired device so it can no longer authenticate or execute commands."""
        with self._lock:
            dev = self._devices.get(device_id)
            if not dev:
                return False
            dev.revoked = True
            dev.connected = False
            dev.companion_unlocked = False
            self._save()
        log_auth_event("device_revoked", device_id, True, "Device unpaired/revoked by user")
        return True
