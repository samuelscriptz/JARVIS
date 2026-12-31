"""Device pairing, status, actions, BLE discovery, and authenticated WebSocket routes."""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from services.device_manager import DeviceManager
from services.device_security import (
    DeviceSecurityError,
    RateLimitExceededError,
    ReplayAttackError,
)
from services.device_transport import DeviceTransportManager, discover_ble_companions

router = APIRouter(tags=["devices"])

_service_lock = threading.Lock()
_device_manager: Optional[DeviceManager] = None
_device_transport: Optional[DeviceTransportManager] = None


def get_device_services() -> tuple[DeviceManager, DeviceTransportManager]:
    """Return shared DeviceManager and DeviceTransportManager singletons."""
    global _device_manager, _device_transport
    with _service_lock:
        if _device_manager is None:
            _device_manager = DeviceManager()
        if _device_transport is None:
            _device_transport = DeviceTransportManager(_device_manager)
        return _device_manager, _device_transport


# ── Request Models ─────────────────────────────────────────────

class PairInitiateRequest(BaseModel):
    device_name_hint: str = ""
    host_hint: str = ""


class PairCompleteRequest(BaseModel):
    pairing_token: str
    pairing_code: str
    device_name: str
    device_public_key_pem: str
    platform: str = "android"
    capabilities: Optional[list[str]] = None
    wifi_address: str = ""
    ble_address: str = ""


class DeviceActionRequest(BaseModel):
    action: str
    params: dict[str, Any] = Field(default_factory=dict)


# ── Pairing & Inventory Endpoints ──────────────────────────────

@router.post("/api/devices/pair/initiate")
def pair_initiate(payload: PairInitiateRequest, request: Request) -> dict[str, Any]:
    mgr, _ = get_device_services()
    host_hint = payload.host_hint or str(request.base_url).rstrip("/")
    try:
        return mgr.initiate_pairing(device_name_hint=payload.device_name_hint, host_hint=host_hint)
    except RateLimitExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.post("/api/devices/pair/complete")
def pair_complete(payload: PairCompleteRequest) -> dict[str, Any]:
    mgr, _ = get_device_services()
    try:
        device = mgr.complete_pairing(
            pairing_token=payload.pairing_token,
            pairing_code=payload.pairing_code,
            device_name=payload.device_name,
            device_public_key_pem=payload.device_public_key_pem,
            platform=payload.platform,
            capabilities=payload.capabilities,
            wifi_address=payload.wifi_address,
            ble_address=payload.ble_address,
        )
        return {"status": "paired", "device": device.public_view()}
    except RateLimitExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except DeviceSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/devices")
def list_devices() -> dict[str, Any]:
    mgr, transport = get_device_services()
    items = mgr.list_devices()
    for item in items:
        item["connected"] = transport.is_online(item["device_id"])
    return {"devices": items}


@router.get("/api/devices/ble/scan")
async def ble_scan(timeout_sec: float = 4.0) -> dict[str, Any]:
    return await discover_ble_companions(timeout_sec=min(max(1.0, timeout_sec), 10.0))


@router.get("/api/devices/{device_id}/status")
def get_device_status(device_id: str) -> dict[str, Any]:
    mgr, transport = get_device_services()
    dev = mgr.get_device(device_id)
    if not dev or dev.revoked:
        raise HTTPException(status_code=404, detail="Device not found or revoked.")
    view = dev.public_view()
    view["connected"] = transport.is_online(device_id)
    return view


@router.post("/api/devices/{device_id}/wake")
def wake_device(device_id: str) -> dict[str, Any]:
    mgr, transport = get_device_services()
    dev = mgr.get_device(device_id)
    if not dev or dev.revoked:
        raise HTTPException(status_code=404, detail="Device not found or revoked.")
    return transport.dispatch_command(device_id, "wake_screen", {})


@router.post("/api/devices/{device_id}/actions")
def dispatch_device_action(device_id: str, payload: DeviceActionRequest) -> dict[str, Any]:
    allowed_actions = {
        "wake_screen",
        "biometric_auth_request",
        "ring_find",
        "send_notification",
        "request_status",
        "lock_companion",
    }
    if payload.action not in allowed_actions:
        raise HTTPException(status_code=400, detail=f"Unsupported device action '{payload.action}'.")

    mgr, transport = get_device_services()
    dev = mgr.get_device(device_id)
    if not dev or dev.revoked:
        raise HTTPException(status_code=404, detail="Device not found or revoked.")
    return transport.dispatch_command(device_id, payload.action, payload.params)


@router.delete("/api/devices/{device_id}")
async def revoke_device(device_id: str) -> dict[str, Any]:
    mgr, transport = get_device_services()
    await transport.close_session(device_id)
    if not mgr.revoke_device(device_id):
        raise HTTPException(status_code=404, detail="Device not found.")
    return {"status": "revoked", "device_id": device_id}


# ── Challenge-Response Authenticated WebSocket Channel ─────────

@router.websocket("/ws/devices/{device_id}")
async def device_websocket(websocket: WebSocket, device_id: str) -> None:
    mgr, transport = get_device_services()
    dev = mgr.get_device(device_id)
    if not dev or dev.revoked:
        await websocket.close(code=4001, reason="Unknown or revoked device")
        return

    await websocket.accept()
    challenge = mgr.security.issue_challenge(device_id)
    await websocket.send_text(json.dumps({"type": "challenge", **challenge}))

    try:
        auth_raw = await asyncio.wait_for(websocket.receive_text(), timeout=15.0)
        auth_msg = json.loads(auth_raw)
        if auth_msg.get("type") != "challenge_response":
            await websocket.close(code=4002, reason="Expected challenge_response")
            return

        mgr.security.verify_signed_challenge(
            device_id=device_id,
            public_key_pem=dev.public_key_pem,
            nonce=str(auth_msg.get("nonce", "")),
            timestamp=float(auth_msg.get("timestamp", 0)),
            signature_b64=str(auth_msg.get("signature", "")),
        )
    except (ReplayAttackError, DeviceSecurityError, asyncio.TimeoutError, Exception) as exc:
        await websocket.close(code=4003, reason=str(exc)[:100])
        return

    loop = asyncio.get_running_loop()
    transport.register_session(device_id, websocket, loop)
    session_token = mgr.security.issue_session_token(device_id)
    await websocket.send_text(json.dumps({
        "type": "auth_ok",
        "device_id": device_id,
        "session_token": session_token,
    }))

    try:
        while True:
            raw_text = await websocket.receive_text()
            try:
                msg = json.loads(raw_text)
                transport.handle_incoming_message(device_id, msg)
            except json.JSONDecodeError:
                continue
    except WebSocketDisconnect:
        pass
    finally:
        transport.unregister_session(device_id)
