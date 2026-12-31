"""
J.A.R.V.I.S. — API Server
Provides high-performance Server-Sent Events (SSE) and REST endpoints
for the Electron Desktop UI while utilizing the core Orchestrator.
"""

from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
import json
import os
import queue
import re
import secrets
import sys
import threading
import time
import uuid
from typing import Any

import tempfile

from fastapi import FastAPI, HTTPException, Request, UploadFile, File, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
import uvicorn

# Ensure project root is in path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from core.orchestrator import Orchestrator
from core.autonomous_engine import AutonomousEngine
from gesture_engine import GestureController
from services.device_security import (
    RateLimitExceededError,
    SlidingWindowRateLimiter,
    ensure_tls_certificate,
)
from tools.business import _load_business_state, AUTONOMOUS_LOGS_PATH
from tools.gesture import bind_gesture_controller

# Autonomous pulse event buffer for Electron SSE notifications
_autonomous_events: deque[dict[str, Any]] = deque(maxlen=50)
_autonomous_cond = threading.Condition()
_autonomous_seq = 0


def _on_autonomous_event(event: dict[str, Any]) -> None:
    """Capture AutonomousEngine pulse events and immediately wake SSE consumers."""
    global _autonomous_seq
    with _autonomous_cond:
        _autonomous_seq += 1
        _autonomous_events.append({"seq": _autonomous_seq, **event})
        _autonomous_cond.notify_all()


# Global Orchestrator & Autonomous Engine instances
orchestrator = Orchestrator()
autonomous_engine = AutonomousEngine(
    orchestrator=orchestrator,
    event_callback=_on_autonomous_event,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Manage startup and shutdown of autonomous daemon and MCP servers."""
    autonomous_engine.start()
    try:
        from mcp import get_mcp_manager
        mgr = get_mcp_manager()
        if os.path.exists(mgr.config_path):
            mgr.connect_all(register=True)
    except Exception as exc:
        print(f"[MCP] Startup auto-connect skipped: {exc}")
    try:
        yield
    finally:
        autonomous_engine.stop()
        try:
            get_gesture_controller().stop()
        except Exception:
            pass
        try:
            from mcp import get_mcp_manager
            get_mcp_manager().shutdown()
        except Exception:
            pass


app = FastAPI(
    title="J.A.R.V.I.S. Desktop API",
    version="2.0.0",
    lifespan=lifespan,
    debug=not config.IS_PRODUCTION,
    docs_url=None if config.IS_PRODUCTION else "/docs",
    redoc_url=None if config.IS_PRODUCTION else "/redoc",
    openapi_url=None if config.IS_PRODUCTION else "/openapi.json",
)

from api.devices import get_device_services, router as devices_router  # noqa: E402
app.include_router(devices_router)

_PUBLIC_REMOTE_PATHS = {"/api/health", "/api/devices/pair/complete"}
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}

# Per-IP HTTP rate limiters for expensive AI/speech endpoints
_chat_limiter = SlidingWindowRateLimiter(max_attempts=30, window_sec=60.0)
_stt_limiter = SlidingWindowRateLimiter(max_attempts=20, window_sec=60.0)
_briefing_limiter = SlidingWindowRateLimiter(max_attempts=10, window_sec=60.0)


_RATE_LIMITED_ATTRS = {
    "/api/chat": "_chat_limiter",
    "/api/stt": "_stt_limiter",
    "/api/autonomous/briefing": "_briefing_limiter",
}


def _attach_security_headers(response) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), camera=()")


def verify_remote_access(
    client_host: str,
    path: str,
    auth_header: str,
    query_token: str = "",
) -> tuple[bool, str]:
    """Enforce desktop token (when configured) on loopback and signed device tokens remotely."""
    if not path.startswith("/api/") or path in _PUBLIC_REMOTE_PATHS:
        return True, ""

    token = ""
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
    elif path in ("/api/autonomous/stream", "/api/gesture/stream") and query_token:
        token = query_token.strip()

    desktop_token = os.getenv("JARVIS_DESKTOP_TOKEN", "").strip()

    if client_host in _LOOPBACK_HOSTS:
        if not desktop_token:
            return True, ""
        if token and secrets.compare_digest(token, desktop_token):
            return True, "desktop"
        if not token:
            return False, "Missing desktop or device Bearer token."

    if not token:
        return False, "Missing Bearer session token for remote access."

    mgr, _ = get_device_services()
    try:
        device_id = mgr.security.verify_session_token(token)
        dev = mgr.get_device(device_id)
        if not dev or dev.revoked:
            return False, "Device is unknown or has been revoked."
        return True, device_id
    except Exception as exc:
        return False, str(exc)


@app.middleware("http")
async def remote_auth_middleware(request: Request, call_next):
    client_host = request.client.host if request.client else "unknown"
    if request.method != "OPTIONS":
        auth_header = request.headers.get("authorization", "")
        query_token = request.query_params.get("token", "")
        ok, reason = verify_remote_access(client_host, request.url.path, auth_header, query_token)
        if not ok:
            resp = JSONResponse(status_code=401, content={"detail": reason})
            _attach_security_headers(resp)
            return resp

        if request.method == "POST":
            limiter_attr = _RATE_LIMITED_ATTRS.get(request.url.path)
            if limiter_attr:
                try:
                    globals()[limiter_attr].check(client_host or "unknown")
                except RateLimitExceededError as exc:
                    resp = JSONResponse(status_code=429, content={"detail": str(exc)})
                    _attach_security_headers(resp)
                    return resp

    response = await call_next(request)
    _attach_security_headers(response)
    return response

# Restrict CORS to local Electron renderer and localhost origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=["null", "file://"],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

# ── Settings Persistence ───────────────────────────────────────

SETTINGS_PATH = config.BASE_DIR / "settings.json"

DEFAULT_SETTINGS = {
    "speaking_speed": 200,
    "tts_enabled": True,
    "voice_loop_enabled": False,
    "wake_word_auto": True,
}


def _load_settings() -> dict:
    """Load settings from disk, falling back to defaults."""
    try:
        if SETTINGS_PATH.exists():
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            # Merge with defaults to ensure all keys exist
            merged = {**DEFAULT_SETTINGS, **saved}
            return merged
    except Exception:
        pass
    return dict(DEFAULT_SETTINGS)


def _save_settings(settings: dict) -> None:
    """Persist settings to disk."""
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except Exception as exc:
        print(f"[Settings] Warning: Could not save settings: {exc}")


def _apply_settings(settings: dict) -> None:
    """Apply loaded settings to runtime subsystems."""
    from voice.tts import set_speaking_rate
    speed = settings.get("speaking_speed", DEFAULT_SETTINGS["speaking_speed"])
    set_speaking_rate(int(speed))
    saved_model = str(settings.get("ollama_model") or "").strip()
    if saved_model and hasattr(orchestrator.llm, "set_model"):
        orchestrator.llm.set_model(saved_model, unload_previous=False)


# Apply settings on startup
_current_settings = _load_settings()


# ── Chat History Persistence ───────────────────────────────────

HISTORY_PATH = config.BASE_DIR / "chat_history.json"
MAX_HISTORY_DISPLAY = 200  # Max messages saved to disk
MAX_LLM_CONTEXT = 40       # Max messages fed to the LLM


def _load_chat_history() -> list[dict]:
    """Load saved chat history from disk."""
    try:
        if HISTORY_PATH.exists():
            return json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        pass
    return []


def _save_chat_history(history: list[dict]) -> None:
    """Persist chat history to disk (keep last MAX_HISTORY_DISPLAY)."""
    trimmed = history[-MAX_HISTORY_DISPLAY:]
    try:
        HISTORY_PATH.write_text(
            json.dumps(trimmed, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as exc:
        print(f"[History] Warning: Could not save chat history: {exc}")


def _append_chat_message(role: str, text: str) -> None:
    """Append a single message to the persistent chat history."""
    from datetime import datetime
    history = _load_chat_history()
    history.append({
        "role": role,
        "text": text,
        "timestamp": datetime.now().isoformat(),
    })
    _save_chat_history(history)


# ── Restore LLM context from saved history on startup ──────────
def _restore_llm_history() -> None:
    """Feed recent chat history back into the LLM so it remembers past conversations."""
    history = _load_chat_history()
    recent = history[-MAX_LLM_CONTEXT:]
    for msg in recent:
        role = msg.get("role", "user")
        text = msg.get("text", "")
        if text.strip():
            orchestrator.llm.inject_history(role, text)

_restore_llm_history()
_apply_settings(_current_settings)


# ── Request Models ─────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str


class ModeRequest(BaseModel):
    mode: str


class MemoryDeleteRequest(BaseModel):
    category: str
    key: str


# ── Routes ─────────────────────────────────────────────────────

@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "online", "system": "J.A.R.V.I.S."}


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    """Return current persistent settings."""
    return _load_settings()


@app.post("/api/settings")
def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """Update settings — merge with existing and persist."""
    global _current_settings
    current = _load_settings()
    current.update(payload)
    _save_settings(current)
    _apply_settings(current)
    _current_settings = current
    return {"success": True, "settings": current}


def _active_ollama_model() -> str:
    return getattr(orchestrator.llm, "model", None) or config.OLLAMA_MODEL


def _probe_ollama() -> tuple[bool, bool]:
    """Quick non-blocking check whether Ollama is reachable and has the active model."""
    try:
        from llm.ollama_client import list_local_models
        models = [m["name"] for m in list_local_models(config.OLLAMA_BASE_URL, timeout=0.6)]
        target = _active_ollama_model()
        ready = any(n == target or n.startswith(f"{target}:") for n in models)
        return True, ready
    except Exception:
        return False, False


class ModelSelectRequest(BaseModel):
    model: str


@app.get("/api/llm/models")
def api_list_llm_models() -> dict[str, Any]:
    """List installed local Ollama models sorted low -> high by size (RAM footprint)."""
    from llm.ollama_client import list_local_models
    active = _active_ollama_model()
    try:
        models = list_local_models(config.OLLAMA_BASE_URL, timeout=2.0)
        online = True
        error = ""
    except Exception as exc:
        models = []
        online = False
        error = str(exc)
    return {
        "llm_backend": config.LLM_BACKEND,
        "ollama_online": online,
        "active_model": active,
        "keep_alive": getattr(orchestrator.llm, "keep_alive", config.OLLAMA_KEEP_ALIVE),
        "num_ctx": getattr(orchestrator.llm, "num_ctx", config.OLLAMA_NUM_CTX),
        "models": models,
        "error": error,
    }


@app.post("/api/llm/model")
def api_select_llm_model(req: ModelSelectRequest) -> dict[str, Any]:
    """Switch active Ollama model, unload previous model from RAM, and persist preference."""
    global _current_settings
    target = req.model.strip()
    if not target:
        raise HTTPException(status_code=400, detail="Model name cannot be empty.")
    if not hasattr(orchestrator.llm, "set_model"):
        raise HTTPException(status_code=400, detail="Active LLM backend does not support dynamic model switching.")
    result = orchestrator.llm.set_model(target, unload_previous=True)
    current = _load_settings()
    current["ollama_model"] = result["active_model"]
    _save_settings(current)
    _current_settings = current
    return {
        "status": "ok",
        **result,
        "keep_alive": getattr(orchestrator.llm, "keep_alive", config.OLLAMA_KEEP_ALIVE),
        "num_ctx": getattr(orchestrator.llm, "num_ctx", config.OLLAMA_NUM_CTX),
    }


@app.get("/api/status")
def get_status() -> dict[str, Any]:
    """Return subsystem availability and active mode."""
    ollama_online, ollama_model_ready = _probe_ollama()
    return {
        "subsystems": config.summary(),
        "llm_backend": config.LLM_BACKEND,
        "ollama_online": ollama_online,
        "ollama_model_ready": ollama_model_ready,
        "active_mode": {
            "name": orchestrator.modes.name,
            "label": orchestrator.modes.current.label,
            "voice_enabled": orchestrator.modes.current.voice_enabled,
            "terse": orchestrator.modes.current.terse,
            "proactive_search": orchestrator.modes.current.proactive_search,
        },
        "llm_telemetry": orchestrator.llm.get_telemetry(),
    }


@app.get("/api/llm/telemetry")
def get_llm_telemetry() -> dict[str, Any]:
    """Return per-provider latency, token usage, and failure telemetry."""
    return orchestrator.llm.get_telemetry()


@app.get("/api/modes")
def list_modes() -> list[dict[str, Any]]:
    """Return all available operating modes."""
    from core.modes import MODES
    return [
        {
            "name": m.name,
            "label": m.label,
            "description": m.system_addendum,
            "voice_enabled": m.voice_enabled,
            "active": m.name == orchestrator.modes.name,
        }
        for m in MODES.values()
    ]


@app.post("/api/mode")
def set_mode(payload: ModeRequest) -> dict[str, Any]:
    """Switch operating mode."""
    success, message = orchestrator.modes.switch(payload.mode)
    if success:
        orchestrator.llm.update_system_instruction(
            orchestrator._build_system_prompt()
        )
        return {
            "success": True,
            "message": message,
            "active_mode": orchestrator.modes.current.label,
        }
    raise HTTPException(status_code=400, detail=message)


@app.post("/api/reset")
def reset_session() -> dict[str, str]:
    """Reset the chat history (LLM + persisted)."""
    orchestrator.reset()
    # Clear persisted history
    _save_chat_history([])
    return {"status": "success", "message": "Conversation history cleared."}


@app.get("/api/history")
def get_history() -> list[dict]:
    """Return the persisted chat history for UI restoration."""
    return _load_chat_history()


@app.get("/api/tasks/pending")
def get_pending_tasks_route() -> dict[str, Any]:
    """Return tasks due today or overdue for the boot reminder."""
    from tools.tasks import get_pending_tasks, get_overdue_and_today
    return {
        "urgent": get_overdue_and_today(),
        "all_pending": get_pending_tasks(),
    }


class TaskCompleteRequest(BaseModel):
    title: str


@app.post("/api/tasks/complete")
def complete_task_route(req: TaskCompleteRequest) -> dict[str, Any]:
    """Mark a task completed from the Electron floating TO DO widget."""
    from tools.tasks import complete_task
    msg = complete_task(req.title)
    return {"status": "ok", "message": msg}


@app.get("/api/memory")
def get_memory(query: str = "") -> dict[str, Any]:
    """Fetch stored memories."""
    raw_memory = orchestrator.memory.recall(query)
    all_data = orchestrator.memory._store.load_all() if hasattr(orchestrator.memory, "_store") else {}
    return {
        "formatted": raw_memory,
        "categories": all_data,
    }


@app.delete("/api/memory")
def delete_memory(payload: MemoryDeleteRequest) -> dict[str, str]:
    """Remove a specific memory item."""
    msg = orchestrator.memory.forget(payload.category, payload.key)
    return {"status": "success", "message": msg}


# ── Autonomous & Business Endpoints ────────────────────────────

@app.get("/api/autonomous/status")
def get_autonomous_status() -> dict[str, Any]:
    """Get the active status of the autonomous executive engine."""
    return autonomous_engine.get_status()


@app.post("/api/autonomous/toggle")
def toggle_autonomous() -> dict[str, Any]:
    """Toggle autonomous loop execution on/off."""
    active = autonomous_engine.toggle()
    return {"status": "success", "enabled": active}


@app.post("/api/autonomous/pulse")
def trigger_autonomous_pulse() -> dict[str, Any]:
    """Trigger an immediate autonomous executive evaluation pulse."""
    result = autonomous_engine.pulse(reason="API Demand Trigger")
    return {"status": "success", "result": result}


@app.get("/api/autonomous/logs")
def get_autonomous_logs() -> list[dict[str, Any]]:
    """Return recent autonomous audit logs."""
    if AUTONOMOUS_LOGS_PATH.exists():
        try:
            return json.loads(AUTONOMOUS_LOGS_PATH.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


@app.get("/api/business/state")
def get_business_state_route() -> dict[str, Any]:
    """Return business objectives and pipeline overview."""
    return _load_business_state()


@app.post("/api/stt")
async def speech_to_text(audio: UploadFile = File(...)) -> dict[str, Any]:
    """Transcribe uploaded audio locally with faster-whisper (with SpeechRecognition fallback)."""
    content_type = audio.content_type or ""
    if "webm" in content_type or "ogg" in content_type:
        suffix = ".webm"
    elif "mp4" in content_type or "m4a" in content_type:
        suffix = ".mp4"
    else:
        suffix = ".wav"

    content = await audio.read()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio upload exceeds 25 MB limit.")

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    wav_path = None
    try:
        # 1. Local faster-whisper (zero cloud calls)
        from voice.live_stt import transcribe_file
        local_text = transcribe_file(tmp_path, is_partial=False)
        if local_text:
            speaker_ok, speaker_score = True, 1.0
            try:
                from voice.speaker_verify import is_enrolled, speaker_gate_enforced, verify_speaker
                if is_enrolled():
                    wav_check = tmp_path
                    if suffix != ".wav":
                        from pydub import AudioSegment
                        wav_path = tmp_path.rsplit(".", 1)[0] + ".wav"
                        AudioSegment.from_file(tmp_path).export(wav_path, format="wav")
                        wav_check = wav_path
                    speaker_ok, speaker_score = verify_speaker(wav_check)
                    if speaker_gate_enforced() and not speaker_ok:
                        return {
                            "success": False,
                            "text": "",
                            "engine": "faster-whisper",
                            "speaker_verified": False,
                            "speaker_score": speaker_score,
                            "error": "Voice not recognized as enrolled operator.",
                        }
            except Exception:
                pass
            return {
                "success": True,
                "text": local_text,
                "engine": "faster-whisper",
                "speaker_verified": speaker_ok,
                "speaker_score": speaker_score,
            }

        # 2. Fallback to SpeechRecognition if local model returned empty or unavailable
        import speech_recognition as sr
        if suffix != ".wav":
            from pydub import AudioSegment
            wav_path = tmp_path.rsplit(".", 1)[0] + ".wav"
            AudioSegment.from_file(tmp_path).export(wav_path, format="wav")
        else:
            wav_path = tmp_path

        recognizer = sr.Recognizer()
        recognizer.energy_threshold = 300
        recognizer.dynamic_energy_threshold = True

        with sr.AudioFile(wav_path) as source:
            audio_data = recognizer.record(source)

        text = recognizer.recognize_google(audio_data)
        from voice.speaker_verify import is_enrolled, speaker_gate_enforced, verify_speaker
        enrolled = is_enrolled()
        speaker_ok, speaker_score = verify_speaker(wav_path) if enrolled else (True, 1.0)
        if enrolled and speaker_gate_enforced() and not speaker_ok:
            return {
                "success": False,
                "text": "",
                "speaker_verified": False,
                "speaker_score": speaker_score,
                "error": "Voice not recognized as enrolled operator.",
            }
        return {
            "success": True,
            "text": text.strip(),
            "speaker_verified": speaker_ok,
            "speaker_score": speaker_score,
        }

    except Exception as e:
        if type(e).__name__ == "UnknownValueError":
            return {"success": False, "text": "", "error": "Could not understand audio"}
        if type(e).__name__ == "RequestError":
            detail = "Speech recognition service unavailable." if config.IS_PRODUCTION else f"Speech recognition service error: {e}"
            raise HTTPException(status_code=502, detail=detail)
        detail = "STT processing failed." if config.IS_PRODUCTION else f"STT processing error: {e}"
        raise HTTPException(status_code=500, detail=detail)
    finally:
        for p in [tmp_path, wav_path]:
            if p:
                try:
                    os.unlink(p)
                except OSError:
                    pass


_WAKE_PHRASE_RE = re.compile(r"\b(?:hey\s+|hi\s+|ok(?:ay)?\s+)?jarvis\b", re.IGNORECASE)


def matches_wake_phrase(text: str) -> bool:
    """Return True if transcript contains 'Hey Jarvis' or 'Jarvis'."""
    return bool(_WAKE_PHRASE_RE.search((text or "").strip()))


@app.post("/api/wake-detect")
async def wake_word_detect(audio: UploadFile = File(...)) -> dict[str, Any]:
    """Transcribe a short audio clip locally with faster-whisper and check for 'Hey Jarvis'."""
    content_type = audio.content_type or ""
    if "webm" in content_type or "ogg" in content_type:
        suffix = ".webm"
    elif "mp4" in content_type or "m4a" in content_type:
        suffix = ".mp4"
    else:
        suffix = ".wav"

    content = await audio.read()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio upload exceeds 25 MB limit.")

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    wav_path = None
    try:
        from voice.live_stt import transcribe_file
        local_text = transcribe_file(tmp_path, is_partial=True)
        if local_text:
            low = local_text.strip().lower()
            return {"detected": matches_wake_phrase(low), "text": low, "engine": "faster-whisper"}

        import speech_recognition as sr
        if suffix != ".wav":
            from pydub import AudioSegment
            wav_path = tmp_path.rsplit(".", 1)[0] + ".wav"
            AudioSegment.from_file(tmp_path).export(wav_path, format="wav")
        else:
            wav_path = tmp_path

        recognizer = sr.Recognizer()
        recognizer.energy_threshold = 300
        recognizer.dynamic_energy_threshold = True

        with sr.AudioFile(wav_path) as source:
            audio_data = recognizer.record(source)

        text = recognizer.recognize_google(audio_data).strip().lower()
        return {"detected": matches_wake_phrase(text), "text": text}
    except Exception:
        return {"detected": False, "text": ""}
    finally:
        for p in [tmp_path, wav_path]:
            if p:
                try:
                    os.unlink(p)
                except OSError:
                    pass


# ── Local Neural TTS (Kokoro ONNX am_adam) & Live Streaming STT ──

class TTSRequest(BaseModel):
    text: str
    voice: str = ""
    speed: float = 1.0


@app.post("/api/tts")
def api_local_tts(req: TTSRequest):
    """Synthesize natural human-like speech locally via Kokoro ONNX (am_adam)."""
    from voice.kokoro_tts import get_last_error, synthesize_wav_bytes

    wav_bytes = synthesize_wav_bytes(
        text=req.text,
        voice=req.voice.strip() or config.KOKORO_VOICE,
        speed=req.speed,
    )
    if not wav_bytes:
        raise HTTPException(status_code=503, detail=get_last_error() or "Kokoro TTS unavailable")
    return Response(content=wav_bytes, media_type="audio/wav")


@app.get("/api/voice/local-status")
def api_voice_local_status() -> dict[str, Any]:
    from voice.kokoro_tts import is_available as kokoro_ready
    from voice.live_stt import is_loaded as whisper_loaded
    return {
        "llm_backend": config.LLM_BACKEND,
        "ollama_model": _active_ollama_model(),
        "kokoro_ready": kokoro_ready(),
        "kokoro_voice": config.KOKORO_VOICE,
        "whisper_model": config.WHISPER_MODEL,
        "whisper_loaded": whisper_loaded(),
    }


@app.websocket("/ws/stt/live")
async def ws_stt_live(websocket: WebSocket):
    """Accept rolling audio snapshots (WebM/WAV bytes) and emit live partial/final transcripts."""
    client_host = websocket.client.host if websocket.client else "unknown"
    query_token = websocket.query_params.get("token", "")
    desktop_token = os.getenv("JARVIS_DESKTOP_TOKEN", "").strip()
    if client_host not in _LOOPBACK_HOSTS or desktop_token:
        auth_header = f"Bearer {query_token}" if query_token else websocket.headers.get("authorization", "")
        ok, _ = verify_remote_access(client_host, "/api/stt", auth_header)
        if not ok:
            await websocket.close(code=1008)
            return

    await websocket.accept()
    from voice.live_stt import transcribe_file
    import asyncio

    try:
        while True:
            msg = await websocket.receive()
            if "bytes" in msg and msg["bytes"]:
                blob = msg["bytes"]
                if len(blob) < 600:
                    continue
                with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
                    tmp.write(blob)
                    tmp_path = tmp.name
                try:
                    text = await asyncio.to_thread(transcribe_file, tmp_path, True)
                    await websocket.send_json({"type": "partial", "text": text})
                finally:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
            elif "text" in msg and msg["text"]:
                payload = json.loads(msg["text"])
                if payload.get("type") == "done":
                    await websocket.send_json({"type": "ack"})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass


# Pending tool confirmation requests (request_id -> {"event": Event, "approved": bool})
_pending_confirmations: dict[str, dict[str, Any]] = {}
_confirm_lock = threading.Lock()


class ToolConfirmRequest(BaseModel):
    request_id: str
    approved: bool


@app.post("/api/tools/confirm")
def api_tools_confirm(req: ToolConfirmRequest) -> dict[str, Any]:
    """Approve or deny a pending confirm-required / destructive tool call."""
    with _confirm_lock:
        entry = _pending_confirmations.get(req.request_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Confirmation request not found or expired.")
        if time.time() > entry.get("expires_at", 0):
            _pending_confirmations.pop(req.request_id, None)
            entry["event"].set()
            raise HTTPException(status_code=410, detail="Confirmation request expired.")
        if entry.get("resolved"):
            raise HTTPException(status_code=409, detail="Confirmation request already resolved.")
        entry["approved"] = bool(req.approved)
        entry["resolved"] = True
        entry["event"].set()
    return {"status": "ok", "request_id": req.request_id, "approved": entry["approved"]}


@app.post("/api/chat")
def chat_stream(payload: ChatRequest) -> StreamingResponse:
    """Stream response tokens and tool events via Server-Sent Events (SSE)."""
    user_input = payload.message.strip()
    if not user_input:
        raise HTTPException(status_code=400, detail="Empty prompt.")

    # Save user message to persistent history
    _append_chat_message("user", user_input)

    def event_generator():
        out_queue: queue.Queue = queue.Queue()

        def _confirm_handler(tool_name: str, tool_args: dict[str, Any], risk_level: str) -> bool:
            req_id = str(uuid.uuid4())
            done_evt = threading.Event()
            expires_at = time.time() + 60.0
            with _confirm_lock:
                _pending_confirmations[req_id] = {
                    "event": done_evt,
                    "approved": False,
                    "resolved": False,
                    "expires_at": expires_at,
                }

            out_queue.put((
                "confirm_request",
                {
                    "type": "confirm_request",
                    "request_id": req_id,
                    "tool": tool_name,
                    "args": tool_args,
                    "risk_level": risk_level,
                },
            ))
            # Wait up to 60s for user approval in Electron UI
            done_evt.wait(timeout=60.0)
            with _confirm_lock:
                entry = _pending_confirmations.pop(req_id, None)
            return bool(entry and entry.get("approved"))

        def _worker() -> None:
            from tools.base import set_confirmation_handler
            set_confirmation_handler(_confirm_handler)
            try:
                for chunk in orchestrator.chat(user_input):
                    out_queue.put(("chunk", chunk))
            except Exception as exc:
                out_queue.put(("error", str(exc)))
            finally:
                set_confirmation_handler(None)
                out_queue.put(("done", None))

        threading.Thread(target=_worker, daemon=True, name="jarvis-chat-worker").start()

        full_response = ""
        yield f"data: {json.dumps({'type': 'start'})}\n\n"

        while True:
            kind, payload = out_queue.get()
            if kind == "done":
                break
            elif kind == "confirm_request":
                yield f"data: {json.dumps(payload)}\n\n"
            elif kind == "error":
                yield f"data: {json.dumps({'type': 'error', 'error': payload})}\n\n"
            elif kind == "chunk":
                chunk = payload
                if chunk.startswith("\n[Tool] Running tool:"):
                    tool_name = chunk.replace("\n[Tool] Running tool:", "").replace("**", "").replace("...", "").strip()
                    yield f"data: {json.dumps({'type': 'tool', 'tool': tool_name})}\n\n"
                elif "[!] " in chunk and ("Falling back" in chunk or "failed" in chunk):
                    yield f"data: {json.dumps({'type': 'warning', 'message': chunk.strip()})}\n\n"
                else:
                    full_response += chunk
                    yield f"data: {json.dumps({'type': 'chunk', 'text': chunk})}\n\n"

        yield f"data: {json.dumps({'type': 'end'})}\n\n"

        if full_response.strip():
            _append_chat_message("assistant", full_response)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/mcp/servers")
def api_mcp_servers() -> dict[str, Any]:
    """Return configured MCP servers, connection statuses, and discovered tools."""
    from dataclasses import asdict
    from mcp import get_mcp_manager

    mgr = get_mcp_manager()
    return {
        "config_path": mgr.config_path,
        "servers": [asdict(s) for s in mgr.get_statuses()],
    }


@app.post("/api/mcp/connect")
def api_mcp_connect(server_name: str = "") -> dict[str, Any]:
    """Connect to configured MCP server(s) and register their tools."""
    from dataclasses import asdict
    from mcp import get_mcp_manager

    mgr = get_mcp_manager()
    if server_name.strip():
        tools = mgr.connect_server(server_name.strip(), register=True)
        return {
            "status": "connected",
            "server": server_name.strip(),
            "tools": [t.jarvis_tool_name for t in tools],
        }
    statuses = mgr.connect_all(register=True)
    return {
        "status": "ok",
        "servers": {k: asdict(v) for k, v in statuses.items()},
    }


@app.get("/api/autonomous/events")
def api_autonomous_events() -> dict[str, Any]:
    """Return recent AutonomousEngine pulse events."""
    with _autonomous_cond:
        return {"events": list(_autonomous_events)}


@app.post("/api/autonomous/briefing")
def api_autonomous_briefing() -> dict[str, Any]:
    """Trigger an executive morning briefing and push it to the SSE stream."""
    return autonomous_engine.run_morning_briefing()


@app.get("/api/autonomous/stream")
def api_autonomous_stream():
    """Stream AutonomousEngine pulse events to the Electron UI via event-driven SSE."""
    def event_stream():
        with _autonomous_cond:
            last_seen = _autonomous_seq

        while True:
            new_items: list[dict[str, Any]] = []
            with _autonomous_cond:
                _autonomous_cond.wait_for(
                    lambda: any(e.get("seq", 0) > last_seen for e in _autonomous_events),
                    timeout=15.0,
                )
                for item in _autonomous_events:
                    if item.get("seq", 0) > last_seen:
                        new_items.append(item)
                if new_items:
                    last_seen = new_items[-1]["seq"]

            if not new_items:
                yield ": keepalive\n\n"
            for item in new_items:
                yield f"data: {json.dumps(item)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.post("/api/voice/interrupt")
def api_voice_interrupt() -> dict[str, Any]:
    """Interrupt active TTS playback (barge-in support)."""
    from voice import tts
    stopped = tts.stop_speaking()
    return {"status": "ok", "interrupted": stopped}


@app.get("/api/voice/speaker")
def api_voice_speaker_status() -> dict[str, Any]:
    """Return whether an operator voiceprint is enrolled and gate enforcement status."""
    from voice.speaker_verify import is_enrolled, speaker_gate_enforced
    return {"enrolled": is_enrolled(), "enforced": speaker_gate_enforced()}


@app.post("/api/voice/enroll")
async def api_voice_enroll(audio: UploadFile = File(...)) -> dict[str, Any]:
    """Enroll the operator's voiceprint from an uploaded audio sample."""
    content = await audio.read()
    if len(content) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio upload exceeds 15 MB limit.")

    content_type = audio.content_type or ""
    suffix = ".webm" if ("webm" in content_type or "ogg" in content_type) else ".wav"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    wav_path = None
    try:
        if suffix != ".wav":
            from pydub import AudioSegment
            wav_path = tmp_path.rsplit(".", 1)[0] + ".wav"
            AudioSegment.from_file(tmp_path).export(wav_path, format="wav")
        else:
            wav_path = tmp_path

        from voice.speaker_verify import enroll_speaker
        saved = enroll_speaker(wav_path)
        return {"status": "enrolled", "voiceprint": str(saved.name)}
    except Exception as exc:
        detail = "Voice enrollment failed." if config.IS_PRODUCTION else f"Voice enrollment error: {exc}"
        raise HTTPException(status_code=400, detail=detail)
    finally:
        for p in [tmp_path, wav_path]:
            if p:
                try:
                    os.unlink(p)
                except OSError:
                    pass


@app.get("/api/mobile/hud")
def api_mobile_hud() -> dict[str, Any]:
    """Aggregated telemetry, tasks, autonomous status, and devices for the Mobile Control Center."""
    import psutil
    from tools.tasks import get_overdue_and_today, get_pending_tasks
    from services.device_security import detect_network_urls

    cpu_pct = psutil.cpu_percent(interval=0.05)
    mem_pct = psutil.virtual_memory().percent
    batt = psutil.sensors_battery()
    urgent = get_overdue_and_today()
    pending = get_pending_tasks()
    mgr, transport = get_device_services()
    devices = mgr.list_devices()
    for d in devices:
        d["connected"] = transport.is_online(d["device_id"])

    return {
        "system": {
            "cpu_percent": round(cpu_pct, 1),
            "ram_percent": round(mem_pct, 1),
            "battery_percent": round(batt.percent, 1) if batt else None,
            "battery_plugged": bool(batt.power_plugged) if batt else None,
        },
        "ai": {
            "active_mode": orchestrator.modes.name,
            "mode_label": orchestrator.modes.current.label,
            "last_provider": getattr(orchestrator.llm, "last_provider_used", "gemini"),
        },
        "autonomous": autonomous_engine.get_status(),
        "tasks": {
            "urgent_count": len(urgent),
            "pending_count": len(pending),
            "urgent_items": urgent[:5],
            "pending_items": pending[:6],
        },
        "devices": devices,
        "network": detect_network_urls(port=config.API_PORT),
    }


# ── Gesture Recognition & Control Endpoints ────────────────────

_gesture_ctrl: GestureController | None = None
_gesture_lock = threading.Lock()


def _resolve_next_confirmation(approved: bool) -> tuple[bool, str]:
    """Approve or deny the oldest pending tool confirmation via gesture."""
    now = time.time()
    with _confirm_lock:
        for req_id, entry in list(_pending_confirmations.items()):
            if entry.get("resolved"):
                continue
            if now > entry.get("expires_at", 0):
                _pending_confirmations.pop(req_id, None)
                entry["event"].set()
                continue
            entry["approved"] = bool(approved)
            entry["resolved"] = True
            entry["event"].set()
            return True, f"{'Approved' if approved else 'Denied'} pending action"
    return False, "No pending approval request"


def _take_gesture_screenshot() -> tuple[bool, str]:
    """Capture and save a desktop screenshot locally when OK Sign is held."""
    try:
        from datetime import datetime
        from PIL import ImageGrab
        shots_dir = config.WORKSPACE_DIR / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        out_path = shots_dir / f"gesture_shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        ImageGrab.grab().save(out_path, format="PNG")
        return True, f"Saved {out_path.name}"
    except Exception as exc:
        return False, f"Screenshot failed: {exc}"


def get_gesture_controller() -> GestureController:
    global _gesture_ctrl
    with _gesture_lock:
        if _gesture_ctrl is None:
            _gesture_ctrl = GestureController(
                on_approve_pending=lambda: _resolve_next_confirmation(True),
                on_deny_pending=lambda: _resolve_next_confirmation(False),
                on_take_screenshot=_take_gesture_screenshot,
                on_activate_jarvis=lambda: (True, "Voice activation triggered"),
            )
        return _gesture_ctrl


bind_gesture_controller(get_gesture_controller)


@app.post("/api/gesture/start")
def api_gesture_start() -> dict[str, Any]:
    return get_gesture_controller().start()


@app.post("/api/gesture/stop")
def api_gesture_stop() -> dict[str, Any]:
    return get_gesture_controller().stop()


@app.get("/api/gesture/status")
def api_gesture_status() -> dict[str, Any]:
    return get_gesture_controller().get_status()


@app.get("/api/gesture/config")
def api_gesture_get_config() -> dict[str, Any]:
    return dict(get_gesture_controller().config)


@app.post("/api/gesture/config")
def api_gesture_set_config(payload: dict[str, Any]) -> dict[str, Any]:
    return get_gesture_controller().update_config(payload)


@app.get("/api/gesture/stream")
def api_gesture_stream():
    """Stream real-time gesture recognition & action events via SSE."""
    ctrl = get_gesture_controller()

    def event_stream():
        last_seen = ctrl.events.latest_seq()
        while True:
            items, last_seen = ctrl.events.wait_for_events(last_seen, timeout=15.0)
            if not items:
                yield ": keepalive\n\n"
            for item in items:
                yield f"data: {json.dumps(item)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.websocket("/ws/gesture/preview")
async def ws_gesture_preview(websocket: WebSocket):
    """Stream optional JPEG preview frames with hand skeleton overlay only when subscribed."""
    client_host = websocket.client.host if websocket.client else "unknown"
    query_token = websocket.query_params.get("token", "")
    desktop_token = os.getenv("JARVIS_DESKTOP_TOKEN", "").strip()
    if client_host not in _LOOPBACK_HOSTS or desktop_token:
        auth_header = f"Bearer {query_token}" if query_token else websocket.headers.get("authorization", "")
        ok, _ = verify_remote_access(client_host, "/api/gesture/status", auth_header)
        if not ok:
            await websocket.close(code=1008)
            return

    await websocket.accept()
    ctrl = get_gesture_controller()
    ctrl.events.add_preview_subscriber()
    try:
        import asyncio
        while True:
            jpeg = ctrl.events.get_preview_frame()
            if jpeg:
                await websocket.send_bytes(jpeg)
            await asyncio.sleep(0.05)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        ctrl.events.remove_preview_subscriber()


if __name__ == "__main__":
    host = os.getenv("JARVIS_HOST", config.API_HOST)
    port = int(os.getenv("JARVIS_PORT", str(config.API_PORT)))
    if config.TLS_ENABLED:
        cert_path, key_path, fingerprint = ensure_tls_certificate()
        print(f"[*] Starting J.A.R.V.I.S. API Server on https://{host}:{port} (TLS SHA-256: {fingerprint[:16]}...)")
        uvicorn.run(
            app,
            host=host,
            port=port,
            log_level="info",
            ssl_certfile=cert_path,
            ssl_keyfile=key_path,
        )
    else:
        print(f"[*] Starting J.A.R.V.I.S. API Server on http://{host}:{port}")
        uvicorn.run(app, host=host, port=port, log_level="info")


