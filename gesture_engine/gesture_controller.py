"""GestureController — 1€ Filter cursor control, pinch debounce, cooldowns, and worker thread."""

from __future__ import annotations

import ctypes
import math
import platform
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from gesture_engine.camera import CameraCapture
from gesture_engine.gesture_classifier import (
    GesturePrediction,
    GestureStabilizer,
    classify_landmarks,
)
from gesture_engine.gesture_config import load_gesture_config, save_gesture_config
from gesture_engine.gesture_events import GestureEventBus
from gesture_engine.hand_detector import HandDetector

CONTINUOUS_GESTURES = {"index_up", "pinch"}


def _alpha(cutoff_hz: float, dt_sec: float) -> float:
    tau = 1.0 / (2.0 * math.pi * max(cutoff_hz, 1e-4))
    return 1.0 / (1.0 + tau / max(dt_sec, 1e-4))


class OneEuroFilter:
    """Speed-adaptive low-pass filter (Casiez et al.) eliminating jitter with low fast-motion lag."""

    def __init__(self, min_cutoff: float = 1.2, beta: float = 0.04, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self._x_prev: Optional[float] = None
        self._dx_prev: float = 0.0
        self._t_prev: Optional[float] = None

    def reset(self) -> None:
        self._x_prev = None
        self._dx_prev = 0.0
        self._t_prev = None

    def filter(self, x: float, t_sec: float) -> float:
        if self._t_prev is None or self._x_prev is None:
            self._x_prev = x
            self._t_prev = t_sec
            return x
        dt = max(1e-3, t_sec - self._t_prev)
        dx = (x - self._x_prev) / dt
        a_d = _alpha(self.d_cutoff, dt)
        dx_hat = a_d * dx + (1.0 - a_d) * self._dx_prev
        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        a_x = _alpha(cutoff, dt)
        x_hat = a_x * x + (1.0 - a_x) * self._x_prev
        self._x_prev = x_hat
        self._dx_prev = dx_hat
        self._t_prev = t_sec
        return x_hat


class OneEuroFilter2D:
    def __init__(self, min_cutoff: float = 1.2, beta: float = 0.04) -> None:
        self.fx = OneEuroFilter(min_cutoff=min_cutoff, beta=beta)
        self.fy = OneEuroFilter(min_cutoff=min_cutoff, beta=beta)

    def reset(self) -> None:
        self.fx.reset()
        self.fy.reset()

    def filter(self, x: float, y: float, t_sec: float) -> Tuple[float, float]:
        return self.fx.filter(x, t_sec), self.fy.filter(y, t_sec)


class GestureController:
    """Runs local webcam gesture tracking in a dedicated daemon thread."""

    def __init__(
        self,
        event_bus: Optional[GestureEventBus] = None,
        on_approve_pending: Optional[Callable[[], Tuple[bool, str]]] = None,
        on_deny_pending: Optional[Callable[[], Tuple[bool, str]]] = None,
        on_take_screenshot: Optional[Callable[[], Tuple[bool, str]]] = None,
        on_activate_jarvis: Optional[Callable[[], Tuple[bool, str]]] = None,
    ) -> None:
        self.config = load_gesture_config()
        self.events = event_bus or GestureEventBus()
        self.on_approve_pending = on_approve_pending
        self.on_deny_pending = on_deny_pending
        self.on_take_screenshot = on_take_screenshot
        self.on_activate_jarvis = on_activate_jarvis

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._camera: Optional[CameraCapture] = None
        self._detector: Optional[HandDetector] = None
        self._stabilizer = GestureStabilizer(
            window_size=6,
            min_votes=4,
            min_confidence=self.config.get("confidence_threshold", 0.80),
        )
        self._cursor_filter = OneEuroFilter2D(min_cutoff=1.2, beta=0.04)
        self._update_filter_tuning()

        # Live runtime status
        self.running = False
        self.paused = False
        self.camera_connected = False
        self.hand_detected = False
        self.current_gesture = "none"
        self.confidence = 0.0
        self.last_action = ""
        self.last_error = ""
        self.fps = 0.0

        self._last_action_time: Dict[str, float] = {}
        self._last_click_time = 0.0
        self._pinch_active = False
        self._pinch_freeze_until = 0.0
        self._last_scroll_y: Optional[float] = None
        self._last_move_err_time = 0.0
        self._last_screen_xy: Tuple[int, int] = (0, 0)

    def _update_filter_tuning(self) -> None:
        smoothing = float(self.config.get("cursor_smoothing", 0.65))
        # Map 0.05..0.98 smoothing onto 1€ Filter min_cutoff (higher smoothing -> lower min_cutoff)
        min_cutoff = max(0.35, 3.2 * (1.0 - smoothing))
        self._cursor_filter.fx.min_cutoff = min_cutoff
        self._cursor_filter.fy.min_cutoff = min_cutoff
        self._stabilizer.min_confidence = float(self.config.get("confidence_threshold", 0.80))

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "enabled": bool(self.config.get("enabled", False)),
                "paused": self.paused,
                "cursor_enabled": bool(self.config.get("cursor_enabled", False)),
                "camera_connected": self.camera_connected,
                "hand_detected": self.hand_detected,
                "current_gesture": self.current_gesture,
                "confidence": round(self.confidence, 3),
                "last_action": self.last_action,
                "last_error": self.last_error,
                "fps": round(self.fps, 1),
                "preview_active": self.events.has_preview_subscribers(),
            }

    def update_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self.config = save_gesture_config(updates)
            self._update_filter_tuning()
            if "cursor_enabled" in updates:
                self._cursor_filter.reset()
                self.events.publish("cursor_mode", cursor_enabled=bool(self.config["cursor_enabled"]))
        return dict(self.config)

    def start(self) -> Dict[str, Any]:
        with self._lock:
            if self.running:
                return self.get_status()
            self.config = save_gesture_config({"enabled": True})
            self._update_filter_tuning()
            self._stop_event.clear()
            self.paused = False
            self.last_error = ""
            self.running = True
            self._stabilizer.reset()
            self._cursor_filter.reset()

            self._thread = threading.Thread(target=self._worker_loop, name="JarvisGestureWorker", daemon=True)
            self._thread.start()
            self.events.publish("mode_change", enabled=True, status="starting")
            return self.get_status()

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            self.config = save_gesture_config({"enabled": False})
            self._stop_event.set()
            thread = self._thread
            self._thread = None
            self.running = False
            self.camera_connected = False
            self.hand_detected = False
            self.current_gesture = "none"
            self.confidence = 0.0
            self.fps = 0.0

        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.5)
        self._cleanup_hw()
        self.events.publish("mode_change", enabled=False, status="stopped")
        return self.get_status()

    def _cleanup_hw(self) -> None:
        if self._camera:
            self._camera.release()
            self._camera = None
        if self._detector:
            self._detector.close()
            self._detector = None

    def _map_roi_to_screen(self, norm_x: float, norm_y: float) -> Tuple[int, int]:
        import pyautogui
        screen_w, screen_h = pyautogui.size()
        mx = float(self.config.get("roi_margin_x", 0.15))
        my = float(self.config.get("roi_margin_y", 0.15))
        sens = float(self.config.get("cursor_sensitivity", 1.0))

        # Normalize inside active ROI box, scaled around center by sensitivity
        rx = (norm_x - mx) / max(0.1, 1.0 - 2.0 * mx)
        ry = (norm_y - my) / max(0.1, 1.0 - 2.0 * my)
        rx = 0.5 + (rx - 0.5) * sens
        ry = 0.5 + (ry - 0.5) * sens

        # Safe-inset clamping keeps pointer off exact corners so pyautogui.FAILSAFE never misfires
        sx = int(max(4, min(screen_w - 5, rx * screen_w)))
        sy = int(max(4, min(screen_h - 5, ry * screen_h)))
        return sx, sy

    def _ensure_dpi_aware(self) -> None:
        if platform.system() == "Windows":
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    def _worker_loop(self) -> None:
        self._ensure_dpi_aware()
        self._detector = HandDetector()
        if not self._detector.load():
            with self._lock:
                self.last_error = self._detector.last_error
                self.running = False
            self.events.publish("error", message=self.last_error)
            self._cleanup_hw()
            return

        self._camera = CameraCapture(
            camera_index=int(self.config.get("camera_index", 0)),
            width=int(self.config.get("camera_width", 640)),
            height=int(self.config.get("camera_height", 480)),
            target_fps=int(self.config.get("target_fps", 30)),
        )

        if not self._camera.open():
            with self._lock:
                self.last_error = self._camera.last_error
                self.camera_connected = False
                self.running = False
            self.events.publish("camera_status", connected=False, error=self.last_error)
            self._cleanup_hw()
            return

        with self._lock:
            self.camera_connected = True
        self.events.publish("camera_status", connected=True)

        target_fps = max(5, int(self.config.get("target_fps", 30)))
        frame_interval = 1.0 / float(target_fps)
        reconnect_attempts = 0
        fps_frames = 0
        fps_timer = time.perf_counter()

        try:
            while not self._stop_event.is_set():
                loop_start = time.perf_counter()
                ok, frame = self._camera.read_mirrored()
                if not ok or frame is None:
                    reconnect_attempts += 1
                    with self._lock:
                        self.camera_connected = False
                        self.hand_detected = False
                        self.last_error = self._camera.last_error
                    self.events.publish("camera_status", connected=False, error=self.last_error)
                    if reconnect_attempts >= 5:
                        break
                    time.sleep(0.8)
                    if self._camera.open():
                        reconnect_attempts = 0
                        with self._lock:
                            self.camera_connected = True
                            self.last_error = ""
                        self.events.publish("camera_status", connected=True)
                    continue

                now_ms = int(time.monotonic() * 1000)
                detections = self._detector.detect(frame, now_ms)
                self.process_detections(detections, frame=frame)

                fps_frames += 1
                elapsed_fps = time.perf_counter() - fps_timer
                if elapsed_fps >= 1.0:
                    with self._lock:
                        self.fps = fps_frames / elapsed_fps
                    fps_frames = 0
                    fps_timer = time.perf_counter()

                sleep_time = frame_interval - (time.perf_counter() - loop_start)
                if sleep_time > 0:
                    time.sleep(sleep_time)
        except Exception as exc:
            with self._lock:
                self.last_error = f"Gesture loop crashed safely: {exc}"
            self.events.publish("error", message=self.last_error)
        finally:
            self._cleanup_hw()
            with self._lock:
                self.running = False
                self.camera_connected = False
                self.hand_detected = False

    def process_detections(self, detections: list, frame: Any = None, now_sec: Optional[float] = None) -> None:
        """Process one frame's detections (also callable directly in tests without a camera)."""
        now = time.monotonic() if now_sec is None else now_sec
        had_hand = self.hand_detected
        has_hand = bool(detections)

        if has_hand != had_hand:
            with self._lock:
                self.hand_detected = has_hand
            self.events.publish("hand_status", detected=has_hand)

        pred = classify_landmarks(detections[0].landmarks) if has_hand else GesturePrediction("none", 0.0)
        stable_gesture, is_edge = self._stabilizer.update(pred)

        with self._lock:
            self.current_gesture = stable_gesture
            self.confidence = pred.confidence

        # 1. Direct Schmitt-trigger pinch click (bypasses 4-of-6 voting so quick pinches register)
        if has_hand and not self.paused and pred.name != "ok_sign":
            p_dist = pred.pinch_distance
            if not self._pinch_active and p_dist < 0.38:
                self._pinch_active = True
                self._pinch_freeze_until = now + 0.16
                if now - self._last_click_time >= 0.30:
                    self._last_click_time = now
                    try:
                        import pyautogui
                        pyautogui.FAILSAFE = True
                        pyautogui.click(_pause=False)
                        detail = f"Left click (pinch={p_dist:.2f})"
                        with self._lock:
                            self.last_action = f"pinch -> left_click ({detail})"
                        self.events.publish(
                            "action",
                            gesture="pinch",
                            confidence=round(max(0.85, pred.confidence), 3),
                            action="left_click",
                            success=True,
                            detail=detail,
                        )
                    except Exception as exc:
                        msg = f"Click error: {exc}"
                        with self._lock:
                            self.last_error = msg
                        self.events.publish("error", message=msg)
            elif self._pinch_active and p_dist > 0.50:
                self._pinch_active = False
        elif not has_hand:
            self._pinch_active = False

        # 2. Level-triggered instant cursor movement when index_up or cursor_enabled is active
        cursor_active = bool(self.config.get("cursor_enabled", False)) or pred.name == "index_up"
        if has_hand and not self.paused and cursor_active and (pred.name == "index_up" or stable_gesture in ("index_up", "none")):
            idx_tip = detections[0].landmarks[8]
            # Pinch-slip guard: briefly freeze pointer movement right as fingers pinch
            if pred.pinch_distance < 0.44:
                self._pinch_freeze_until = max(self._pinch_freeze_until, now + 0.14)
            if now >= self._pinch_freeze_until:
                sx, sy = self._map_roi_to_screen(idx_tip[0], idx_tip[1])
                fx, fy = self._cursor_filter.filter(float(sx), float(sy), now)
                self._last_screen_xy = (int(fx), int(fy))
                try:
                    import pyautogui
                    pyautogui.FAILSAFE = True
                    pyautogui.moveTo(int(fx), int(fy), _pause=False)
                except Exception as exc:
                    if now - self._last_move_err_time >= 2.0:
                        self._last_move_err_time = now
                        msg = f"Cursor move error: {exc}"
                        with self._lock:
                            self.last_error = msg
                        self.events.publish("error", message=msg)

        # Global scroll when holding peace_sign and moving vertically
        if has_hand and not self.paused and stable_gesture == "peace_sign":
            mid_y = detections[0].landmarks[12][1]
            if self._last_scroll_y is not None:
                dy = self._last_scroll_y - mid_y
                if abs(dy) >= 0.015:
                    scroll_amount = int(max(-360, min(360, dy * 1800)))
                    try:
                        import pyautogui
                        pyautogui.scroll(scroll_amount, _pause=False)
                    except Exception as exc:
                        if now - self._last_move_err_time >= 2.0:
                            self._last_move_err_time = now
                            msg = f"Scroll error: {exc}"
                            with self._lock:
                                self.last_error = msg
                            self.events.publish("error", message=msg)
            self._last_scroll_y = mid_y
        else:
            self._last_scroll_y = None

        if is_edge and stable_gesture not in ("none", "pinch"):
            self.events.publish(
                "gesture",
                gesture=stable_gesture,
                confidence=pred.confidence,
            )
            self.execute_gesture_action(stable_gesture, confidence=pred.confidence, now_sec=now)

        # Encode optional preview frame ONLY when a WebSocket viewer is attached
        if frame is not None and self._detector is not None and self.events.has_preview_subscribers():
            import cv2
            sx, sy = self._last_screen_xy
            overlay = self._detector.draw_overlay(
                frame,
                detections,
                label=(
                    f"{pred.name.upper()}({pred.confidence:.0%}) p={pred.pinch_distance:.2f} "
                    f"cur={'ON' if cursor_active else 'OFF'} {sx},{sy}"
                ) if has_hand else "SCANNING (NO HAND)",
            )
            ok_enc, buf = cv2.imencode(".jpg", overlay, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
            if ok_enc:
                self.events.set_preview_frame(buf.tobytes())

    def execute_gesture_action(self, gesture: str, confidence: float = 0.9, now_sec: Optional[float] = None) -> Dict[str, Any]:
        """Execute the deterministic local action mapped to a stabilized gesture."""
        now = time.monotonic() if now_sec is None else now_sec
        cooldown_sec = float(self.config.get("gesture_cooldown_ms", 1000)) / 1000.0
        action = (self.config.get("mappings") or {}).get(gesture, "")
        if not action:
            return {"executed": False, "action": "", "reason": "unmapped"}

        # Allow pinch click to use a snappier debounce (350ms)
        effective_cd = 0.35 if action == "left_click" else cooldown_sec
        last_t = self._last_action_time.get(action, 0.0)
        if now - last_t < effective_cd:
            return {"executed": False, "action": action, "reason": "cooldown"}

        # Respect paused state (except toggle / resume / stop)
        if self.paused and action not in ("toggle_gesture_mode", "stop_action", "activate_jarvis"):
            return {"executed": False, "action": action, "reason": "paused"}

        self._last_action_time[action] = now
        ok = True
        detail = ""

        if action == "pause_interaction":
            self.paused = not self.paused
            detail = "Gesture interaction paused" if self.paused else "Gesture interaction resumed"
        elif action == "stop_action":
            self.paused = True
            self.config = save_gesture_config({"cursor_enabled": False})
            self._cursor_filter.reset()
            detail = "Stopped gesture cursor & paused"
            self.events.publish("cursor_mode", cursor_enabled=False)
        elif action == "toggle_gesture_mode":
            self.paused = not self.paused
            detail = f"Gesture mode {'paused' if self.paused else 'active'}"
        elif action == "cursor_move":
            # Level-triggered: raising index finger enables cursor tracking (never turns it back OFF)
            if not bool(self.config.get("cursor_enabled", False)):
                self.config = save_gesture_config({"cursor_enabled": True})
                self._cursor_filter.reset()
                self.events.publish("cursor_mode", cursor_enabled=True)
            detail = "Cursor tracking active"
        elif action == "left_click":
            try:
                import pyautogui
                pyautogui.click(_pause=False)
                self._last_click_time = now
                detail = "Left click executed"
            except Exception as exc:
                ok = False
                detail = f"Click failed: {exc}"
        elif action == "right_click":
            try:
                import pyautogui
                pyautogui.rightClick(_pause=False)
                detail = "Right click executed"
            except Exception as exc:
                ok = False
                detail = f"Right click failed: {exc}"
        elif action == "switch_window":
            try:
                import pyautogui
                pyautogui.hotkey("alt", "tab", _pause=False)
                detail = "Switched active window (Alt+Tab)"
            except Exception as exc:
                ok = False
                detail = f"Window switch failed: {exc}"
        elif action == "scroll_up":
            try:
                import pyautogui
                pyautogui.scroll(240, _pause=False)
                detail = "Scrolled up"
            except Exception as exc:
                ok = False
                detail = f"Scroll failed: {exc}"
        elif action == "scroll_down":
            try:
                import pyautogui
                pyautogui.scroll(-240, _pause=False)
                detail = "Scrolled down"
            except Exception as exc:
                ok = False
                detail = f"Scroll failed: {exc}"
        elif action == "approve_pending":
            if self.on_approve_pending:
                ok, detail = self.on_approve_pending()
            else:
                ok, detail = False, "No approval handler connected"
        elif action == "deny_pending":
            if self.on_deny_pending:
                ok, detail = self.on_deny_pending()
            else:
                ok, detail = False, "No denial handler connected"
        elif action == "take_screenshot":
            if self.on_take_screenshot:
                ok, detail = self.on_take_screenshot()
            else:
                ok, detail = False, "No screenshot handler connected"
        elif action == "activate_jarvis":
            if self.on_activate_jarvis:
                ok, detail = self.on_activate_jarvis()
            else:
                ok, detail = True, "Activation event broadcast"

        with self._lock:
            self.last_action = f"{gesture} -> {action} ({detail})"
        event = self.events.publish(
            "action",
            gesture=gesture,
            confidence=round(confidence, 3),
            action=action,
            success=ok,
            detail=detail,
        )
        return {"executed": ok, "action": action, "detail": detail, "event": event}
