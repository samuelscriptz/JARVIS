"""Thread-safe event bus and optional JPEG preview buffer for Gesture Engine."""

from __future__ import annotations

from collections import deque
import threading
import time
from typing import Any, Optional


class GestureEventBus:
    """Broadcasts gesture events to SSE consumers and serves lazy preview frames to WebSockets."""

    def __init__(self, maxlen: int = 60) -> None:
        self._cond = threading.Condition()
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._seq = 0
        self._preview_lock = threading.Lock()
        self._latest_jpeg: Optional[bytes] = None
        self._preview_subscribers = 0

    def publish(self, event_type: str, **payload: Any) -> dict[str, Any]:
        with self._cond:
            self._seq += 1
            event = {
                "seq": self._seq,
                "type": event_type,
                "timestamp": time.time(),
                **payload,
            }
            self._events.append(event)
            self._cond.notify_all()
            return event

    def latest_seq(self) -> int:
        with self._cond:
            return self._seq

    def wait_for_events(self, last_seen: int, timeout: float = 15.0) -> tuple[list[dict[str, Any]], int]:
        with self._cond:
            self._cond.wait_for(
                lambda: any(e.get("seq", 0) > last_seen for e in self._events),
                timeout=timeout,
            )
            items = [e for e in self._events if e.get("seq", 0) > last_seen]
            new_seq = items[-1]["seq"] if items else last_seen
            return items, new_seq

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._cond:
            return list(self._events)[-limit:]

    # ── Lazy Preview Frame Channel ─────────────────────────────

    def add_preview_subscriber(self) -> None:
        with self._preview_lock:
            self._preview_subscribers += 1

    def remove_preview_subscriber(self) -> None:
        with self._preview_lock:
            self._preview_subscribers = max(0, self._preview_subscribers - 1)
            if self._preview_subscribers == 0:
                self._latest_jpeg = None

    def has_preview_subscribers(self) -> bool:
        with self._preview_lock:
            return self._preview_subscribers > 0

    def set_preview_frame(self, jpeg_bytes: bytes) -> None:
        with self._preview_lock:
            self._latest_jpeg = jpeg_bytes

    def get_preview_frame(self) -> Optional[bytes]:
        with self._preview_lock:
            return self._latest_jpeg
