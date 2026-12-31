"""
J.A.R.V.I.S. — Text-to-Speech
Uses pyttsx3 (offline) by default. ElevenLabs if API key is available.
"""

from __future__ import annotations

import threading
import config

_engine = None
_tts_available = False
_speaking_rate: int = 200  # Default speaking rate (words-per-minute for pyttsx3)
_speaking_lock = threading.Lock()
_is_speaking = False
_stop_event = threading.Event()
_active_playback_proc = None


def is_speaking() -> bool:
    """Return True if JARVIS is currently speaking."""
    return _is_speaking


def stop_speaking() -> bool:
    """Interrupt any ongoing TTS playback (barge-in support)."""
    global _is_speaking, _active_playback_proc
    _stop_event.set()
    was_speaking = _is_speaking
    if _engine is not None:
        try:
            _engine.stop()
        except Exception:
            pass
    if _active_playback_proc is not None:
        try:
            _active_playback_proc.terminate()
        except Exception:
            pass
        _active_playback_proc = None
    _is_speaking = False
    return was_speaking


def set_speaking_rate(rate: int) -> None:
    """Update the speaking rate. Applies immediately if pyttsx3 engine is live."""
    global _speaking_rate
    _speaking_rate = max(80, min(400, rate))  # Clamp to safe range
    if _engine is not None:
        try:
            _engine.setProperty("rate", _speaking_rate)
        except Exception:
            pass


def get_speaking_rate() -> int:
    """Return the current speaking rate."""
    return _speaking_rate


def _init_pyttsx3():
    """Lazy-init the pyttsx3 engine."""
    global _engine, _tts_available
    if _engine is not None:
        return
    try:
        import pyttsx3
        _engine = pyttsx3.init()
        _engine.setProperty("rate", _speaking_rate)
        _engine.setProperty("volume", 1.0)
        # Try to select a male voice
        voices = _engine.getProperty("voices")
        for v in voices:
            if "male" in v.name.lower() or "david" in v.name.lower():
                _engine.setProperty("voice", v.id)
                break
        _tts_available = True
    except Exception:
        _tts_available = False


def speak(text: str) -> bool:
    """Speak the given text with interruption support. Returns True if completed."""
    global _is_speaking
    if not text.strip():
        return False

    _stop_event.clear()
    with _speaking_lock:
        _is_speaking = True
        try:
            if config.ELEVENLABS_API_KEY:
                if not config.ELEVENLABS_API_KEY.startswith("sk_"):
                    import ui.terminal as terminal
                    terminal.print_warning(
                        "ElevenLabs API Key format invalid (API Key ID provided instead of secret key starting with 'sk_'). Falling back to offline voice..."
                    )
                    config.ELEVENLABS_API_KEY = ""
                else:
                    try:
                        return _speak_elevenlabs(text)
                    except Exception as exc:
                        import ui.terminal as terminal
                        terminal.print_warning(f"ElevenLabs TTS failed ({exc}). Falling back to offline voice...")

            _init_pyttsx3()
            if _tts_available and _engine and not _stop_event.is_set():
                try:
                    _engine.say(text)
                    _engine.runAndWait()
                    return not _stop_event.is_set()
                except Exception:
                    return False
            return False
        finally:
            _is_speaking = False


def _speak_elevenlabs(text: str) -> bool:
    """Use ElevenLabs API for high-quality TTS. Raises Exception on error."""
    from elevenlabs import ElevenLabs

    client = ElevenLabs(api_key=config.ELEVENLABS_API_KEY)
    audio = client.text_to_speech.convert(
        text=text,
        voice_id="pNInz6obpgDQGcFmaJgB",  # "Adam" voice
        model_id="eleven_monolingual_v1",
        # Note: speed/rate parameter is not supported by eleven_monolingual_v1.
        # When upgrading to a model that supports it, add: speed=_speaking_rate_to_elevenlabs()
    )
    # Play the audio bytes
    import tempfile
    import os
    import subprocess

    # Force consume the generator to trigger any API errors early
    audio_data = b"".join(audio)

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
        f.write(audio_data)
        temp_path = f.name

    # Play directly without opening external player windows
    global _active_playback_proc
    if os.name == "nt":
        ps_cmd = f"$m = New-Object -ComObject WMPlayer.OCX; $m.URL = '{temp_path}'; $m.controls.play(); while($m.playState -ne 1 -and $m.playState -ne 0) {{ Start-Sleep -Milliseconds 100 }}; [System.Runtime.Interopservices.Marshal]::ReleaseComObject($m) | Out-Null"
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        _active_playback_proc = proc
        while proc.poll() is None:
            if _stop_event.is_set():
                proc.terminate()
                break
            _stop_event.wait(timeout=0.1)
        _active_playback_proc = None
    else:
        os.system(f"afplay {temp_path} 2>/dev/null || mpv --no-video {temp_path} 2>/dev/null")

    try:
        os.remove(temp_path)
    except Exception:
        pass

    return True


def is_available() -> bool:
    """Check if any TTS engine is available."""
    if config.ELEVENLABS_API_KEY and config.ELEVENLABS_API_KEY.startswith("sk_"):
        return True
    _init_pyttsx3()
    return _tts_available
