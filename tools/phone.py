"""J.A.R.V.I.S. Tools — Samsung Android Companion Integration."""

from __future__ import annotations

from typing import Optional

from api.devices import get_device_services
from tools.base import register_tool


def _resolve_device(device_id: str = ""):
    mgr, transport = get_device_services()
    if device_id.strip():
        dev = mgr.get_device(device_id.strip())
        if not dev or dev.revoked:
            return None, transport, f"Paired device '{device_id}' not found or revoked."
        return dev, transport, ""
    dev = mgr.get_primary_device()
    if not dev:
        return None, transport, "No paired Android companion device found. Pair your phone first via /api/devices/pair/initiate."
    return dev, transport, ""


@register_tool(
    name="phone_status",
    description="Check the connection status, battery level, charging state, and screen state of the paired Android phone.",
    parameters={
        "device_id": {
            "type": "str",
            "description": "Optional device ID (defaults to primary paired Android device).",
            "required": False,
        },
    },
    risk_level="safe",
)
def phone_status(device_id: str = "") -> str:
    dev, transport, err = _resolve_device(device_id)
    if err:
        return err
    online = transport.is_online(dev.device_id)
    batt = f"{dev.battery_level}%" if dev.battery_level is not None else "Unknown"
    charging = " (charging)" if dev.is_charging else ""
    return (
        f"Device: {dev.device_name} ({dev.device_id})\n"
        f"Connection: {'ONLINE (Wi-Fi)' if online else 'OFFLINE'}\n"
        f"Battery: {batt}{charging}\n"
        f"Companion Authenticated: {dev.companion_unlocked}\n"
        f"Last Seen: {dev.last_seen}"
    )


@register_tool(
    name="phone_wake",
    description="Send an authenticated request to wake the paired Samsung Android companion display/notification.",
    parameters={
        "device_id": {
            "type": "str",
            "description": "Optional device ID (defaults to primary paired Android device).",
            "required": False,
        },
    },
    risk_level="confirm-required",
)
def phone_wake(device_id: str = "") -> str:
    dev, transport, err = _resolve_device(device_id)
    if err:
        return err
    res = transport.dispatch_command(dev.device_id, "wake_screen", {})
    if res.get("delivered"):
        return f"Sent wake-screen request to '{dev.device_name}'."
    return res.get("error", "Failed to reach phone.")


@register_tool(
    name="phone_unlock_request",
    description=(
        "Send an authenticated request to the Samsung Android companion app to wake and prompt the user "
        "with Android BiometricPrompt (fingerprint/face/PIN). Does NOT bypass Android's OS lock screen."
    ),
    parameters={
        "reason": {
            "type": "str",
            "description": "Reason displayed on the phone's biometric prompt.",
            "required": False,
        },
        "device_id": {
            "type": "str",
            "description": "Optional device ID (defaults to primary paired Android device).",
            "required": False,
        },
    },
    risk_level="confirm-required",
)
def phone_unlock_request(reason: str = "J.A.R.V.I.S. requested companion authentication", device_id: str = "") -> str:
    dev, transport, err = _resolve_device(device_id)
    if err:
        return err
    res = transport.dispatch_command(
        dev.device_id,
        "biometric_auth_request",
        {"reason": reason},
    )
    if res.get("delivered"):
        return (
            f"Sent biometric authentication prompt to '{dev.device_name}'. "
            "Please complete Samsung fingerprint/face/PIN verification on your phone."
        )
    return res.get("error", "Failed to reach phone.")


@register_tool(
    name="phone_find",
    description="Ring the paired Android phone at high volume to help locate it nearby.",
    parameters={
        "device_id": {
            "type": "str",
            "description": "Optional device ID (defaults to primary paired Android device).",
            "required": False,
        },
    },
    risk_level="safe",
)
def phone_find(device_id: str = "") -> str:
    dev, transport, err = _resolve_device(device_id)
    if err:
        return err
    res = transport.dispatch_command(dev.device_id, "ring_find", {})
    if res.get("delivered"):
        return f"Ringing '{dev.device_name}'."
    return res.get("error", "Failed to reach phone.")


@register_tool(
    name="phone_stop_ring",
    description="Stop ringing the paired Android phone if a find-phone alert is currently playing.",
    parameters={
        "device_id": {
            "type": "str",
            "description": "Optional device ID (defaults to primary paired Android device).",
            "required": False,
        },
    },
    risk_level="safe",
)
def phone_stop_ring(device_id: str = "") -> str:
    dev, transport, err = _resolve_device(device_id)
    if err:
        return err
    res = transport.dispatch_command(dev.device_id, "stop_ring", {})
    if res.get("delivered"):
        return f"Stopped ringing on '{dev.device_name}'."
    return res.get("error", "Failed to reach phone.")


@register_tool(
    name="phone_call",
    description=(
        "Place a phone call on the paired Android phone by contact name or phone number. "
        "If the phone is locked, it wakes and queues the call to dial automatically once unlocked."
    ),
    parameters={
        "target": {
            "type": "str",
            "description": "Contact name (e.g. 'Mom') or phone number (e.g. '+15551234567').",
            "required": True,
        },
        "device_id": {
            "type": "str",
            "description": "Optional device ID (defaults to primary paired Android device).",
            "required": False,
        },
    },
    risk_level="confirm-required",
)
def phone_call(target: str, device_id: str = "") -> str:
    clean_target = (target or "").strip()
    if not clean_target:
        return "Specify a contact name or phone number to call."
    dev, transport, err = _resolve_device(device_id)
    if err:
        return err
    res = transport.dispatch_command(dev.device_id, "place_call", {"target": clean_target})
    if res.get("delivered"):
        return f"Dispatched call to '{clean_target}' on '{dev.device_name}'."
    return res.get("error", "Failed to reach phone.")


@register_tool(
    name="phone_send_notification",
    description="Send a JARVIS notification to the paired Android phone.",
    parameters={
        "title": {
            "type": "str",
            "description": "Notification title.",
            "required": True,
        },
        "message": {
            "type": "str",
            "description": "Notification body message.",
            "required": True,
        },
        "device_id": {
            "type": "str",
            "description": "Optional device ID (defaults to primary paired Android device).",
            "required": False,
        },
    },
    risk_level="confirm-required",
)
def phone_send_notification(title: str, message: str, device_id: str = "") -> str:
    dev, transport, err = _resolve_device(device_id)
    if err:
        return err
    res = transport.dispatch_command(
        dev.device_id,
        "send_notification",
        {"title": title, "message": message},
    )
    if res.get("delivered"):
        return f"Notification delivered to '{dev.device_name}'."
    return res.get("error", "Failed to reach phone.")


@register_tool(
    name="phone_lock",
    description="Lock the authenticated JARVIS companion session on the paired Android phone.",
    parameters={
        "device_id": {
            "type": "str",
            "description": "Optional device ID (defaults to primary paired Android device).",
            "required": False,
        },
    },
    risk_level="confirm-required",
)
def phone_lock(device_id: str = "") -> str:
    dev, transport, err = _resolve_device(device_id)
    if err:
        return err
    res = transport.dispatch_command(dev.device_id, "lock_companion", {})
    if res.get("delivered"):
        return f"Locked companion session on '{dev.device_name}'."
    return res.get("error", "Failed to reach phone.")
