"""MediaPipe Tasks API HandLandmarker wrapper for 21-landmark extraction and HUD overlay drawing."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Tuple

from gesture_engine.gesture_config import MODEL_PATH

# Standard MediaPipe 21-point hand skeleton connections
HAND_CONNECTIONS: Tuple[Tuple[int, int], ...] = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
)


@dataclass
class HandDetection:
    landmarks: List[Tuple[float, float, float]]  # 21 normalized (x, y, z) points
    handedness: str = "Right"
    score: float = 0.0


class HandDetector:
    """CPU-friendly MediaPipe HandLandmarker using the modern Tasks API."""

    def __init__(self, model_path: Optional[Path] = None, max_hands: int = 1) -> None:
        self.model_path = Path(model_path or MODEL_PATH)
        self.max_hands = max_hands
        self._landmarker: Any = None
        self._mp: Any = None
        self._last_ts_ms = 0
        self.last_error = ""

    def load(self) -> bool:
        """Initialize the MediaPipe HandLandmarker from the .task asset bundle."""
        if not self.model_path.is_file():
            self.last_error = f"HandLandmarker model missing: {self.model_path}"
            return False

        try:
            import mediapipe as mp
            from mediapipe.tasks import python as mp_python
            from mediapipe.tasks.python import vision as mp_vision

            self._mp = mp
            base_options = mp_python.BaseOptions(model_asset_path=str(self.model_path))
            options = mp_vision.HandLandmarkerOptions(
                base_options=base_options,
                running_mode=mp_vision.RunningMode.VIDEO,
                num_hands=self.max_hands,
                min_hand_detection_confidence=0.6,
                min_hand_presence_confidence=0.6,
                min_tracking_confidence=0.6,
            )
            self._landmarker = mp_vision.HandLandmarker.create_from_options(options)
            self.last_error = ""
            return True
        except Exception as exc:
            self.last_error = f"Failed to initialize MediaPipe HandLandmarker: {exc}"
            self._landmarker = None
            return False

    def detect(self, bgr_frame: Any, timestamp_ms: int) -> List[HandDetection]:
        """Run landmark detection on a BGR OpenCV frame and return normalized landmarks."""
        if self._landmarker is None or self._mp is None:
            return []

        import cv2
        rgb = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2RGB)
        mp_image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)

        ts = max(int(timestamp_ms), self._last_ts_ms + 1)
        self._last_ts_ms = ts

        try:
            result = self._landmarker.detect_for_video(mp_image, ts)
        except Exception as exc:
            self.last_error = str(exc)
            return []

        detections: List[HandDetection] = []
        if result and result.hand_landmarks:
            for idx, lm_list in enumerate(result.hand_landmarks):
                handed = "Right"
                score = 0.0
                if result.handedness and idx < len(result.handedness) and result.handedness[idx]:
                    cat = result.handedness[idx][0]
                    handed = getattr(cat, "category_name", "Right") or "Right"
                    score = float(getattr(cat, "score", 0.0) or 0.0)
                points = [(float(lm.x), float(lm.y), float(lm.z)) for lm in lm_list]
                if len(points) == 21:
                    detections.append(HandDetection(landmarks=points, handedness=handed, score=score))
        return detections

    def draw_overlay(self, bgr_frame: Any, detections: List[HandDetection], label: str = "") -> Any:
        """Render holographic cyan/amber hand landmarks onto a preview frame copy."""
        import cv2
        canvas = bgr_frame.copy()
        h, w = canvas.shape[:2]

        for det in detections:
            pts = [(int(x * w), int(y * h)) for x, y, _ in det.landmarks]
            for a, b in HAND_CONNECTIONS:
                cv2.line(canvas, pts[a], pts[b], (255, 229, 0), 2, cv2.LINE_AA)
            for idx, pt in enumerate(pts):
                color = (8, 179, 234) if idx in (4, 8, 12, 16, 20) else (255, 229, 0)
                radius = 5 if idx in (4, 8, 12, 16, 20) else 3
                cv2.circle(canvas, pt, radius, color, -1, cv2.LINE_AA)

        if label:
            cv2.putText(
                canvas,
                label,
                (14, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (255, 229, 0),
                2,
                cv2.LINE_AA,
            )
        return canvas

    def close(self) -> None:
        if self._landmarker is not None:
            try:
                self._landmarker.close()
            except Exception:
                pass
            self._landmarker = None
