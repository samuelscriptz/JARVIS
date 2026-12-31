"""Persistent gesture configuration merged safely into settings.json."""

from __future__ import annotations

import json
import threading
from typing import Any

import config

SETTINGS_PATH = config.BASE_DIR / "settings.json"
MODEL_PATH = config.WORKSPACE_DIR / "models" / "hand_landmarker.task"
_config_lock = threading.Lock()

DEFAULT_GESTURE_MAPPINGS: dict[str, str] = {
    "open_palm": "pause_interaction",
    "closed_fist": "stop_action",
    "thumbs_up": "approve_pending",
    "thumbs_down": "deny_pending",
    "index_up": "cursor_move",
    "pinch": "left_click",
    "peace_sign": "activate_jarvis",
    "ok_sign": "take_screenshot",
    "rock_sign": "toggle_gesture_mode",
}

DEFAULT_GESTURE_CONFIG: dict[str, Any] = {
    "enabled": False,
    "camera_index": 0,
    "camera_width": 640,
    "camera_height": 480,
    "target_fps": 30,
    "confidence_threshold": 0.80,
    "cursor_smoothing": 0.65,
    "cursor_sensitivity": 1.0,
    "cursor_enabled": False,
    "gesture_cooldown_ms": 1000,
    "camera_preview": False,
    "roi_margin_x": 0.15,
    "roi_margin_y": 0.15,
    "mappings": dict(DEFAULT_GESTURE_MAPPINGS),
}


def _read_settings_file() -> dict[str, Any]:
    if not SETTINGS_PATH.exists():
        return {}
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_gesture_config() -> dict[str, Any]:
    """Load gesture_control config merged with defaults without mutating other settings."""
    with _config_lock:
        raw_settings = _read_settings_file()
        saved = raw_settings.get("gesture_control", {})
        if not isinstance(saved, dict):
            saved = {}
        merged = dict(DEFAULT_GESTURE_CONFIG)
        for key, val in saved.items():
            if key == "mappings" and isinstance(val, dict):
                merged["mappings"] = {**DEFAULT_GESTURE_MAPPINGS, **val}
            else:
                merged[key] = val
        return merged


def save_gesture_config(updates: dict[str, Any]) -> dict[str, Any]:
    """Validate and persist updates to settings.json['gesture_control']."""
    with _config_lock:
        raw_settings = _read_settings_file()
        current = raw_settings.get("gesture_control", {})
        if not isinstance(current, dict):
            current = {}
        merged = dict(DEFAULT_GESTURE_CONFIG)
        merged.update({k: v for k, v in current.items() if k != "mappings"})
        merged["mappings"] = {
            **DEFAULT_GESTURE_MAPPINGS,
            **(current.get("mappings") if isinstance(current.get("mappings"), dict) else {}),
        }

        for key, val in updates.items():
            if key not in DEFAULT_GESTURE_CONFIG:
                continue
            if key == "mappings" and isinstance(val, dict):
                merged["mappings"] = {**merged["mappings"], **val}
            elif key == "camera_index":
                merged[key] = max(0, int(val))
            elif key in ("camera_width", "camera_height"):
                merged[key] = max(160, min(1920, int(val)))
            elif key == "target_fps":
                merged[key] = max(5, min(60, int(val)))
            elif key == "confidence_threshold":
                merged[key] = max(0.3, min(0.99, float(val)))
            elif key == "cursor_smoothing":
                merged[key] = max(0.05, min(0.98, float(val)))
            elif key == "cursor_sensitivity":
                merged[key] = max(0.3, min(3.0, float(val)))
            elif key == "gesture_cooldown_ms":
                merged[key] = max(150, min(5000, int(val)))
            elif key in ("roi_margin_x", "roi_margin_y"):
                merged[key] = max(0.02, min(0.35, float(val)))
            elif key in ("enabled", "cursor_enabled", "camera_preview"):
                merged[key] = bool(val)

        raw_settings["gesture_control"] = merged
        SETTINGS_PATH.write_text(json.dumps(raw_settings, indent=2), encoding="utf-8")
        return merged
