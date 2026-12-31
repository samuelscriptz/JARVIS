"""
J.A.R.V.I.S. Speaker Verification (Voice Biometrics)
Lightweight NumPy MFCC voiceprint enrollment and cosine-similarity verification.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import wave
from typing import Optional

import numpy as np

import config

VOICEPRINT_PATH = config.WORKSPACE_DIR / "voiceprint.npy"
DEFAULT_THRESHOLD = 0.82


def _read_wav_mono(wav_path: Path) -> tuple[np.ndarray, int]:
    """Read a PCM WAV file into normalized float32 mono samples and sample rate."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())

    if sampwidth == 2:
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 4:
        data = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sampwidth == 1:
        data = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")

    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def _mel_filterbank(num_filters: int, fft_size: int, sample_rate: int) -> np.ndarray:
    low_mel = 0.0
    high_mel = 2595.0 * np.log10(1.0 + (sample_rate / 2.0) / 700.0)
    mel_points = np.linspace(low_mel, high_mel, num_filters + 2)
    hz_points = 700.0 * (10.0 ** (mel_points / 2595.0) - 1.0)
    bins = np.floor((fft_size + 1) * hz_points / sample_rate).astype(int)

    fbank = np.zeros((num_filters, fft_size // 2 + 1), dtype=np.float32)
    for m in range(1, num_filters + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        for k in range(left, center):
            if center > left:
                fbank[m - 1, k] = (k - left) / (center - left)
        for k in range(center, right):
            if right > center:
                fbank[m - 1, k] = (right - k) / (right - center)
    return fbank


def extract_mfcc_embedding(wav_path: Path | str) -> np.ndarray:
    """Compute a normalized speaker embedding (MFCC mean + std) from voiced frames."""
    samples, rate = _read_wav_mono(Path(wav_path))
    if samples.size < max(400, int(0.15 * rate)):
        raise ValueError("Audio clip too short for speaker verification.")

    # Pre-emphasis
    emphasized = np.append(samples[0], samples[1:] - 0.97 * samples[:-1])

    frame_len = max(256, int(0.025 * rate))
    frame_step = max(128, int(0.010 * rate))
    fft_size = 512 if frame_len <= 512 else 1024

    num_frames = 1 + max(0, (len(emphasized) - frame_len) // frame_step)
    indices = (
        np.tile(np.arange(0, frame_len), (num_frames, 1))
        + np.tile(np.arange(0, num_frames * frame_step, frame_step), (frame_len, 1)).T
    )
    frames = emphasized[indices]

    # Voice activity gating: keep frames above 20% of median RMS energy
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    active = frames[rms > max(1e-4, float(np.median(rms)) * 0.4)]
    if len(active) < 3:
        active = frames

    window = np.hamming(frame_len).astype(np.float32)
    mag = np.abs(np.fft.rfft(active * window, n=fft_size))
    pow_spec = (1.0 / fft_size) * (mag ** 2)

    fbank = _mel_filterbank(26, fft_size, rate)
    mel_energies = np.dot(pow_spec, fbank.T)
    mel_energies = np.where(mel_energies <= 1e-10, 1e-10, mel_energies)
    log_mel = np.log(mel_energies)

    # Type-II DCT (first 13 MFCCs excluding C0 energy)
    n_coeff = 13
    n_filters = log_mel.shape[1]
    n = np.arange(n_filters)[None, :]
    k = np.arange(1, n_coeff + 1)[:, None]
    dct_basis = np.cos(np.pi * k * (2 * n + 1) / (2 * n_filters))
    mfcc = np.dot(log_mel, dct_basis.T)

    emb = np.concatenate([np.mean(mfcc, axis=0), np.std(mfcc, axis=0)]).astype(np.float32)
    norm = float(np.linalg.norm(emb))
    if norm > 0:
        emb /= norm
    return emb


def is_enrolled(voiceprint_path: Optional[Path] = None) -> bool:
    return (voiceprint_path or VOICEPRINT_PATH).is_file()


def enroll_speaker(wav_path: Path | str, voiceprint_path: Optional[Path] = None) -> Path:
    """Extract and persist the operator's voiceprint embedding."""
    target = voiceprint_path or VOICEPRINT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    emb = extract_mfcc_embedding(wav_path)
    np.save(str(target), emb)
    return target


def verify_speaker(
    wav_path: Path | str,
    threshold: float = DEFAULT_THRESHOLD,
    voiceprint_path: Optional[Path] = None,
) -> tuple[bool, float]:
    """Verify a WAV clip against the enrolled voiceprint; returns (verified, cosine_score)."""
    target = voiceprint_path or VOICEPRINT_PATH
    if not target.is_file():
        return True, 1.0
    ref = np.load(str(target)).astype(np.float32)
    emb = extract_mfcc_embedding(wav_path)
    score = float(np.dot(ref, emb))
    return score >= threshold, round(score, 4)


def speaker_gate_enforced() -> bool:
    return os.getenv("JARVIS_SPEAKER_VERIFY", "false").strip().lower() in ("true", "1", "yes")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "enroll":
        saved = enroll_speaker(sys.argv[2])
        print(f"Enrolled voiceprint at {saved}")
    elif len(sys.argv) >= 3 and sys.argv[1] == "verify":
        ok, score = verify_speaker(sys.argv[2])
        print(f"Verified={ok} score={score}")
    else:
        print("Usage: python -m voice.speaker_verify <enroll|verify> <path_to_wav>")
