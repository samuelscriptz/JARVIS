"""
J.A.R.V.I.S. — Local Neural TTS (Kokoro ONNX)
Natural human-like speech synthesis running 100% locally on CPU with zero PyTorch overhead.
Default voice: am_adam
"""

from __future__ import annotations

import io
from pathlib import Path
import sys
import threading
from typing import Optional

_LOCAL_AI_DEPS = Path(__file__).resolve().parent.parent / ".local_ai_deps"
if _LOCAL_AI_DEPS.is_dir() and str(_LOCAL_AI_DEPS) not in sys.path:
    sys.path.insert(0, str(_LOCAL_AI_DEPS))

import config

_kokoro = None
_kokoro_lock = threading.Lock()
_last_error = ""


def _model_paths() -> tuple[Path, Path]:
    base = Path(getattr(config, "LOCAL_MODELS_DIR", Path(r"D:\JARVIS_Models"))) / "kokoro"
    return base / "kokoro-v1.0.onnx", base / "voices-v1.0.bin"


def is_available() -> bool:
    onnx_path, voices_path = _model_paths()
    return onnx_path.is_file() and voices_path.is_file()


def get_last_error() -> str:
    return _last_error


def _get_engine():
    global _kokoro, _last_error
    with _kokoro_lock:
        if _kokoro is not None:
            return _kokoro
        onnx_path, voices_path = _model_paths()
        if not onnx_path.is_file() or not voices_path.is_file():
            _last_error = f"Kokoro model files missing at {onnx_path.parent}"
            return None
        try:
            from kokoro_onnx import Kokoro
            _kokoro = Kokoro(str(onnx_path), str(voices_path))
            _last_error = ""
            return _kokoro
        except Exception as exc:
            _last_error = f"Kokoro load error: {exc}"
            return None


def synthesize_wav_bytes(
    text: str,
    voice: Optional[str] = None,
    speed: float = 1.0,
) -> Optional[bytes]:
    """Synthesize natural neural speech into WAV bytes using Kokoro ONNX."""
    clean = (text or "").strip()
    if not clean:
        return None
    engine = _get_engine()
    if engine is None:
        return None

    chosen_voice = voice or getattr(config, "KOKORO_VOICE", "am_adam")
    clamped_speed = max(0.6, min(1.6, float(speed)))

    try:
        import soundfile as sf
        samples, sample_rate = engine.create(
            clean,
            voice=chosen_voice,
            speed=clamped_speed,
            lang="en-us",
        )
        buf = io.BytesIO()
        sf.write(buf, samples, sample_rate, format="WAV")
        return buf.getvalue()
    except Exception as exc:
        global _last_error
        _last_error = f"Kokoro synthesis error: {exc}"
        return None
