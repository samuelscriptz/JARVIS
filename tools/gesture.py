"""Voice/AI tool wrapper for J.A.R.V.I.S. local hand gesture control."""

from __future__ import annotations

from tools.base import register_tool

_gesture_controller_getter = None


def bind_gesture_controller(getter) -> None:
    """Bind the FastAPI GestureController singleton getter so voice commands drive the live engine."""
    global _gesture_controller_getter
    _gesture_controller_getter = getter


@register_tool(
    name="gesture_control",
    description=(
        "Control J.A.R.V.I.S. local webcam hand gesture control: enable/start gesture mode, "
        "disable/stop gesture mode, enable/disable cursor control, pause/resume, or check status."
    ),
    parameters={
        "action": {
            "type": "str",
            "description": "One of: enable, disable, status, enable_cursor, disable_cursor, pause, resume.",
            "required": True,
        },
    },
    risk_level="safe",
)
def gesture_control(action: str) -> str:
    if _gesture_controller_getter is None:
        return "Gesture engine is only available when running the J.A.R.V.I.S. API server."

    ctrl = _gesture_controller_getter()
    cmd = (action or "").strip().lower()

    if cmd in ("enable", "start", "on"):
        st = ctrl.start()
        if st.get("last_error"):
            return f"Gesture control failed to start: {st['last_error']}"
        return f"Gesture control started (camera connected: {st.get('camera_connected')})."
    if cmd in ("disable", "stop", "off"):
        ctrl.stop()
        return "Gesture control stopped and webcam released."
    if cmd in ("enable_cursor", "cursor_on"):
        ctrl.update_config({"cursor_enabled": True})
        return "Hand cursor control enabled."
    if cmd in ("disable_cursor", "cursor_off"):
        ctrl.update_config({"cursor_enabled": False})
        return "Hand cursor control disabled."
    if cmd == "pause":
        ctrl.paused = True
        return "Gesture interaction paused."
    if cmd == "resume":
        ctrl.paused = False
        return "Gesture interaction resumed."
    if cmd == "status":
        st = ctrl.get_status()
        return (
            f"Running: {st['running']} | Camera: {st['camera_connected']} | "
            f"Hand: {st['hand_detected']} | Cursor: {st['cursor_enabled']} | "
            f"Gesture: {st['current_gesture']} ({st['confidence']:.0%}) | FPS: {st['fps']}"
        )
    return f"Unknown gesture action '{action}'. Use: enable, disable, status, enable_cursor, disable_cursor, pause, resume."
