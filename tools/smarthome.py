"""
J.A.R.V.I.S. Tool — Home Assistant Smart Home Integration
Allows query and control of devices and sensors connected to Home Assistant.
"""

from __future__ import annotations

import json
import requests
import config
from tools.base import register_tool


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {config.HOME_ASSISTANT_TOKEN}",
        "Content-Type": "application/json",
    }


@register_tool(
    name="get_home_assistant_state",
    description="Get the state and attributes of a smart home device or sensor from Home Assistant.",
    parameters={
        "entity_id": {
            "type": "str",
            "description": "The Home Assistant entity ID (e.g. 'light.living_room' or 'sensor.temperature').",
            "required": True,
        },
    },
)
def get_home_assistant_state(entity_id: str) -> str:
    if not config.HOME_ASSISTANT_URL or not config.HOME_ASSISTANT_TOKEN:
        return "Error: HOME_ASSISTANT_URL or HOME_ASSISTANT_TOKEN is not configured in .env."

    url = f"{config.HOME_ASSISTANT_URL.rstrip('/')}/api/states/{entity_id}"

    try:
        response = requests.get(url, headers=_headers(), timeout=10)
        if response.status_code == 200:
            data = response.json()
            state = data.get("state")
            friendly_name = data.get("attributes", {}).get("friendly_name", entity_id)
            last_changed = data.get("last_changed")
            return (
                f"Device: {friendly_name} ({entity_id})\n"
                f"State: {state}\n"
                f"Last Changed: {last_changed}"
            )
        elif response.status_code == 404:
            return f"Error: Entity '{entity_id}' not found in Home Assistant."
        return f"Home Assistant API error (HTTP {response.status_code}): {response.text}"

    except Exception as exc:
        return f"Home Assistant request failed: {exc}"


@register_tool(
    name="control_home_assistant_device",
    description="Turn on, turn off, or toggle light switches and other devices in Home Assistant.",
    parameters={
        "entity_id": {
            "type": "str",
            "description": "The Home Assistant entity ID (e.g. 'light.living_room_light' or 'switch.plug').",
            "required": True,
        },
        "action": {
            "type": "str",
            "description": "The action to perform. Can be: turn_on, turn_off, toggle.",
            "required": True,
        },
    },
    risk_level="confirm-required",
)
def control_home_assistant_device(entity_id: str, action: str) -> str:
    if not config.HOME_ASSISTANT_URL or not config.HOME_ASSISTANT_TOKEN:
        return "Error: HOME_ASSISTANT_URL or HOME_ASSISTANT_TOKEN is not configured in .env."

    action = action.lower().strip()
    if action not in ("turn_on", "turn_off", "toggle"):
        return f"Error: Action '{action}' is not supported. Use: turn_on, turn_off, toggle."

    # Home Assistant routes services by domain (e.g., light.turn_on, switch.turn_on)
    parts = entity_id.split(".", 1)
    if len(parts) != 2:
        return f"Error: Invalid entity ID '{entity_id}'. Format must be: domain.object_id"
    domain = parts[0]

    url = f"{config.HOME_ASSISTANT_URL.rstrip('/')}/api/services/{domain}/{action}"
    payload = {"entity_id": entity_id}

    try:
        response = requests.post(url, headers=_headers(), json=payload, timeout=10)
        if response.status_code in (200, 201):
            return f"Successfully executed '{action}' command on '{entity_id}'."
        return f"Home Assistant API error (HTTP {response.status_code}): {response.text}"

    except Exception as exc:
        return f"Home Assistant request failed: {exc}"
