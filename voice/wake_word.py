"""
J.A.R.V.I.S. — Passive Wake-Word Detection
Uses Picovoice Porcupine to listen for the "Jarvis" keyword in the background.
"""

from __future__ import annotations

import struct
import pyaudio
import pvporcupine

import config


def is_available() -> bool:
    """Check if Picovoice access key is set in config."""
    return bool(config.PICOVOICE_ACCESS_KEY)


def wait_for_wake_word() -> bool:
    """
    Block and listen passively. Returns True when the wake word 'Jarvis'
    is detected. Returns False if initialization or runtime errors occur.
    """
    if not config.PICOVOICE_ACCESS_KEY:
        return False

    porcupine = None
    pa = None
    audio_stream = None

    try:
        # Initialize Porcupine with the 'jarvis' built-in keyword
        porcupine = pvporcupine.create(
            access_key=config.PICOVOICE_ACCESS_KEY,
            keywords=["jarvis"],
        )

        pa = pyaudio.PyAudio()
        audio_stream = pa.open(
            rate=porcupine.sample_rate,
            channels=1,
            format=pyaudio.paInt16,
            input=True,
            frames_per_buffer=porcupine.frame_length,
        )

        import ui.terminal as terminal
        terminal.print_info("System sleeping. Say 'Jarvis' to wake me...")

        while True:
            # Read audio frame from PyAudio stream
            pcm_bytes = audio_stream.read(
                porcupine.frame_length,
                exception_on_overflow=False,
            )
            # Unpack raw byte frame to 16-bit short integers
            pcm = struct.unpack_from("h" * porcupine.frame_length, pcm_bytes)

            # Process PCM frame
            keyword_index = porcupine.process(pcm)
            if keyword_index >= 0:
                # Wake word detected
                terminal.print_success("Wake word detected! Activating systems...")
                return True

    except Exception as exc:
        import ui.terminal as terminal
        terminal.print_error(f"Wake word engine error: {exc}")
        return False

    finally:
        # Graceful cleanup of resources
        if audio_stream:
            try:
                audio_stream.stop_stream()
                audio_stream.close()
            except Exception:
                pass
        if pa:
            try:
                pa.terminate()
            except Exception:
                pass
        if porcupine:
            try:
                porcupine.delete()
            except Exception:
                pass
