"""Scale-invariant geometric hand gesture classifier with M-of-N temporal hysteresis."""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

import numpy as np

Landmark = Tuple[float, float, float]


@dataclass(frozen=True)
class GesturePrediction:
    name: str
    confidence: float
    pinch_distance: float = 1.0  # Normalized by palm scale


def _dist2d(a: Landmark, b: Landmark) -> float:
    return float(np.hypot(a[0] - b[0], a[1] - b[1]))


def _is_finger_extended(lm: Sequence[Landmark], tip: int, pip: int, mcp: int, palm_scale: float) -> bool:
    """Return True if a non-thumb finger is clearly extended relative to the wrist."""
    wrist = lm[0]
    d_tip = _dist2d(lm[tip], wrist)
    d_pip = _dist2d(lm[pip], wrist)
    d_mcp = _dist2d(lm[mcp], wrist)
    return (d_tip > d_pip + 0.08 * palm_scale) and (d_tip > d_mcp + 0.25 * palm_scale)


def _is_finger_curled(lm: Sequence[Landmark], tip: int, pip: int, palm_scale: float) -> bool:
    wrist = lm[0]
    return _dist2d(lm[tip], wrist) < _dist2d(lm[pip], wrist) + 0.06 * palm_scale


def classify_landmarks(landmarks: Sequence[Landmark]) -> GesturePrediction:
    """Classify 21 normalized hand landmarks into one of 9 deterministic gestures."""
    if len(landmarks) != 21:
        return GesturePrediction(name="none", confidence=0.0)

    wrist = landmarks[0]
    palm_scale = max(_dist2d(wrist, landmarks[9]), 1e-4)

    # Finger states (index, middle, ring, pinky)
    idx_ext = _is_finger_extended(landmarks, 8, 6, 5, palm_scale)
    mid_ext = _is_finger_extended(landmarks, 12, 10, 9, palm_scale)
    rng_ext = _is_finger_extended(landmarks, 16, 14, 13, palm_scale)
    pnk_ext = _is_finger_extended(landmarks, 20, 18, 17, palm_scale)

    idx_curl = _is_finger_curled(landmarks, 8, 6, palm_scale)
    mid_curl = _is_finger_curled(landmarks, 12, 10, palm_scale)
    rng_curl = _is_finger_curled(landmarks, 16, 14, palm_scale)
    pnk_curl = _is_finger_curled(landmarks, 20, 18, palm_scale)

    # Thumb extension relative to pinky MCP (robust to handedness)
    thumb_spread = _dist2d(landmarks[4], landmarks[17]) / palm_scale
    thumb_tip_to_mcp = _dist2d(landmarks[4], landmarks[5]) / palm_scale
    thumb_ext = (thumb_spread > 0.85) or (thumb_tip_to_mcp > 0.55)

    # Normalized pinch distance (thumb tip 4 to index tip 8)
    pinch_dist = _dist2d(landmarks[4], landmarks[8]) / palm_scale
    idx_reaching = _dist2d(landmarks[8], wrist) > _dist2d(landmarks[5], wrist) + 0.06 * palm_scale

    # 1. OK Sign: thumb + index touching while middle, ring, pinky extended
    if pinch_dist < 0.36 and mid_ext and rng_ext and pnk_ext:
        conf = max(0.82, min(0.98, 1.0 - (pinch_dist * 0.4)))
        return GesturePrediction("ok_sign", round(conf, 3), round(pinch_dist, 3))

    # 2. Pinch: thumb + index reaching forward together (not a tightly curled fist)
    if pinch_dist < 0.32 and idx_reaching and not (mid_ext and rng_ext and pnk_ext):
        conf = max(0.80, min(0.97, 1.0 - (pinch_dist * 0.5)))
        return GesturePrediction("pinch", round(conf, 3), round(pinch_dist, 3))

    # 3. Peace Sign: index + middle extended, ring + pinky curled
    if idx_ext and mid_ext and rng_curl and pnk_curl:
        return GesturePrediction("peace_sign", 0.90, round(pinch_dist, 3))

    # 4. Rock Sign: index + pinky extended, middle + ring curled
    if idx_ext and pnk_ext and mid_curl and rng_curl:
        return GesturePrediction("rock_sign", 0.90, round(pinch_dist, 3))

    # 5. Index Finger Up: only index extended
    if idx_ext and mid_curl and rng_curl and pnk_curl:
        return GesturePrediction("index_up", 0.92, round(pinch_dist, 3))

    # 6. Open Palm: all four fingers extended + thumb out
    if idx_ext and mid_ext and rng_ext and pnk_ext and thumb_ext:
        return GesturePrediction("open_palm", 0.93, round(pinch_dist, 3))

    # 7. Thumbs Up / Thumbs Down / Closed Fist (all 4 fingers curled)
    if idx_curl and mid_curl and rng_curl and pnk_curl:
        thumb_dy = (landmarks[4][1] - landmarks[2][1]) / palm_scale
        thumb_dx = abs(landmarks[4][0] - landmarks[2][0]) / palm_scale
        # Distinct vertical thumb vector extending past the fist boundary
        if thumb_dy < -0.30 and landmarks[4][1] < landmarks[5][1] and abs(thumb_dy) > thumb_dx * 0.7:
            return GesturePrediction("thumbs_up", 0.91, round(pinch_dist, 3))
        if thumb_dy > 0.30 and landmarks[4][1] > landmarks[17][1] + 0.15 * palm_scale and abs(thumb_dy) > thumb_dx * 0.7:
            return GesturePrediction("thumbs_down", 0.91, round(pinch_dist, 3))
        return GesturePrediction("closed_fist", 0.88, round(pinch_dist, 3))

    return GesturePrediction("none", 0.0, round(pinch_dist, 3))


class GestureStabilizer:
    """M-of-N majority smoothing buffer with edge-trigger latch for discrete gestures."""

    def __init__(self, window_size: int = 6, min_votes: int = 4, min_confidence: float = 0.80) -> None:
        self.window_size = max(2, int(window_size))
        self.min_votes = max(1, min(self.window_size, int(min_votes)))
        self.min_confidence = float(min_confidence)
        self._history: deque[str] = deque(maxlen=self.window_size)
        self.last_stable: str = "none"
        self._latched_gesture: str = "none"

    def reset(self) -> None:
        self._history.clear()
        self.last_stable = "none"
        self._latched_gesture = "none"

    def update(self, prediction: GesturePrediction) -> Tuple[str, bool]:
        """Feed a frame prediction; returns (stable_gesture, newly_triggered_edge)."""
        label = prediction.name if prediction.confidence >= self.min_confidence else "none"
        self._history.append(label)

        counts = Counter(self._history)
        winner, votes = counts.most_common(1)[0]
        if votes < self.min_votes:
            return self.last_stable, False

        self.last_stable = winner
        if winner == "none":
            self._latched_gesture = "none"
            return "none", False

        if winner != self._latched_gesture:
            self._latched_gesture = winner
            return winner, True

        return winner, False
