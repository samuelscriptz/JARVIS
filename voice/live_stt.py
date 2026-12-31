"""
J.A.R.V.I.S. — Local Live Streaming ASR (faster-whisper)
CTranslate2-quantized Whisper running locally on CPU (int8) with model storage on D:.
"""

from __future__ import annotations

from pathlib import Path
import sys
import threading
from typing import Optional

_LOCAL_AI_DEPS = Path(__file__).resolve().parent.parent / ".local_ai_deps"
if _LOCAL_AI_DEPS.is_dir() and str(_LOCAL_AI_DEPS) not in sys.path:
    sys.path.insert(0, str(_LOCAL_AI_DEPS))

import config

_whisper_model = None
_whisper_lock = threading.Lock()
_last_error = ""


def _whisper_cache_dir() -> Path:
    d = Path(getattr(config, "LOCAL_MODELS_DIR", Path(r"D:\JARVIS_Models"))) / "whisper"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_last_error() -> str:
    return _last_error


def _get_model():
    global _whisper_model, _last_error
    with _whisper_lock:
        if _whisper_model is not None:
            return _whisper_model
        try:
            from faster_whisper import WhisperModel
            model_name = getattr(config, "WHISPER_MODEL", "base.en")
            _whisper_model = WhisperModel(
                model_name,
                device="cpu",
                compute_type="int8",
                download_root=str(_whisper_cache_dir()),
            )
            _last_error = ""
            return _whisper_model
        except Exception as exc:
            _last_error = f"faster-whisper load error: {exc}"
            return None


def transcribe_file(audio_path: str | Path, is_partial: bool = False) -> str:
    """Transcribe an audio file locally with faster-whisper (zero cloud calls)."""
    global _last_error
    model = _get_model()
    if model is None:
        return ""
    try:
        segments, _info = model.transcribe(
            str(audio_path),
            beam_size=1 if is_partial else 3,
            vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=350),
            language="en",
            condition_on_previous_text=False,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip())
        _last_error = ""
        return text.strip()
    except Exception as exc:
        _last_error = f"faster-whisper transcribe error: {exc}"
        return ""


def is_loaded() -> bool:
    return _whisper_model is not None
