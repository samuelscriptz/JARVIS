"""J.A.R.V.I.S. Local Hand Gesture Recognition & Control Package."""

from __future__ import annotations

from pathlib import Path
import sys

# Support D:-drive isolated dependency folder (.gesture_deps) when C: is low on space
_LOCAL_DEPS = Path(__file__).resolve().parent.parent / ".gesture_deps"
if _LOCAL_DEPS.is_dir() and str(_LOCAL_DEPS) not in sys.path:
    sys.path.insert(0, str(_LOCAL_DEPS))

from gesture_engine.gesture_config import (
    DEFAULT_GESTURE_CONFIG,
    DEFAULT_GESTURE_MAPPINGS,
    MODEL_PATH,
    load_gesture_config,
    save_gesture_config,
)
from gesture_engine.gesture_events import GestureEventBus
from gesture_engine.gesture_classifier import (
    GesturePrediction,
    GestureStabilizer,
    classify_landmarks,
)
from gesture_engine.gesture_controller import (
    GestureController,
    OneEuroFilter,
    OneEuroFilter2D,
)

__all__ = [
    "DEFAULT_GESTURE_CONFIG",
    "DEFAULT_GESTURE_MAPPINGS",
    "MODEL_PATH",
    "GestureController",
    "GestureEventBus",
    "GesturePrediction",
    "GestureStabilizer",
    "OneEuroFilter",
    "OneEuroFilter2D",
    "classify_landmarks",
    "load_gesture_config",
    "save_gesture_config",
]
