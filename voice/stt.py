"""
J.A.R.V.I.S. — Speech-to-Text
Uses the SpeechRecognition library for microphone input.
"""

from __future__ import annotations

_stt_available = False
_last_stt_error: str = ""

try:
    import speech_recognition as sr
    _stt_available = True
except ImportError:
    sr = None


def is_available() -> bool:
    return _stt_available


def last_error() -> str:
    """Return the most recent microphone or recognition error, if any."""
    return _last_stt_error


def listen(timeout: int = 5, phrase_limit: int = 15, interrupt_tts: bool = True) -> str | None:
    """
    Listen on the microphone and return the transcribed text.
    Supports barge-in by interrupting active TTS playback when requested.
    Returns None on failure or silence.
    """
    global _last_stt_error
    if not _stt_available or sr is None:
        _last_stt_error = "SpeechRecognition library is not installed."
        return None

    if interrupt_tts:
        try:
            from voice import tts
            tts.stop_speaking()
        except Exception:
            pass

    recognizer = sr.Recognizer()
    recognizer.energy_threshold = 300
    recognizer.dynamic_energy_threshold = True
    _last_stt_error = ""

    try:
        with sr.Microphone() as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.4)
            audio = recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_limit)

        text = recognizer.recognize_google(audio)
        return text.strip() if text else None

    except sr.WaitTimeoutError:
        _last_stt_error = "Listening timed out waiting for speech."
        return None
    except sr.UnknownValueError:
        _last_stt_error = "Could not understand audio."
        return None
    except sr.RequestError as e:
        _last_stt_error = f"Speech recognition service error: {e}"
        return None
    except Exception as exc:
        _last_stt_error = f"Microphone error: {exc}"
        return None
