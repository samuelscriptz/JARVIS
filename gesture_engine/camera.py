"""Non-blocking OpenCV webcam capture wrapper with horizontal mirroring and clean recovery."""

from __future__ import annotations

import platform
from typing import Any, Optional, Tuple


class CameraCapture:
    """Manages webcam lifecycle safely without crashing the host backend."""

    def __init__(self, camera_index: int = 0, width: int = 640, height: int = 480, target_fps: int = 30) -> None:
        self.camera_index = camera_index
        self.width = width
        self.height = height
        self.target_fps = target_fps
        self._cap: Any = None
        self._cv2: Any = None
        self.connected = False
        self.last_error = ""

    def open(self) -> bool:
        """Open the webcam using DirectShow on Windows (fallback to default backend)."""
        self.release()
        try:
            import cv2
            self._cv2 = cv2
        except ImportError as exc:
            self.last_error = f"OpenCV (cv2) not installed: {exc}"
            self.connected = False
            return False

        backend = getattr(self._cv2, "CAP_DSHOW", 0) if platform.system() == "Windows" else 0
        cap = self._cv2.VideoCapture(self.camera_index, backend) if backend else self._cv2.VideoCapture(self.camera_index)
        if not cap or not cap.isOpened():
            if cap:
                cap.release()
            cap = self._cv2.VideoCapture(self.camera_index)

        if not cap or not cap.isOpened():
            if cap:
                cap.release()
            self.last_error = f"Unable to open webcam at index {self.camera_index}."
            self.connected = False
            return False

        cap.set(self._cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(self._cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        cap.set(self._cv2.CAP_PROP_FPS, self.target_fps)
        # Keep capture buffer minimal so we always read fresh frames
        if hasattr(self._cv2, "CAP_PROP_BUFFERSIZE"):
            cap.set(self._cv2.CAP_PROP_BUFFERSIZE, 1)

        self._cap = cap
        self.connected = True
        self.last_error = ""
        return True

    def read_mirrored(self) -> Tuple[bool, Optional[Any]]:
        """Read a frame and horizontally mirror it so cursor motion matches natural movement."""
        if not self._cap or not self._cv2:
            self.connected = False
            return False, None
        ok, frame = self._cap.read()
        if not ok or frame is None:
            self.connected = False
            self.last_error = "Camera stream interrupted or disconnected."
            return False, None
        return True, self._cv2.flip(frame, 1)

    def release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
        self._cap = None
        self.connected = False
