"""
J.A.R.V.I.S. Configuration Manager
Reads environment variables and provides a structured config object.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# ── Paths ──────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
MEMORY_PATH = BASE_DIR / "memory.json"
WORKSPACE_DIR = BASE_DIR / "workspace"

# ── Load .env ──────────────────────────────────────────────────
load_dotenv(ENV_PATH)


def _get(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


# ── AI Provider ────────────────────────────────────────────────
GEMINI_API_KEY: str = _get("GEMINI_API_KEY")
GEMINI_MODEL: str = _get("GEMINI_MODEL", "gemini-2.5-flash")
GROQ_API_KEY: str = _get("GROQ_API_KEY")

# ── Search ─────────────────────────────────────────────────────
TAVILY_API_KEY: str = _get("TAVILY_API_KEY")

# ── Voice ──────────────────────────────────────────────────────
ELEVENLABS_API_KEY: str = _get("ELEVENLABS_API_KEY")
PICOVOICE_ACCESS_KEY: str = _get("PICOVOICE_ACCESS_KEY")

# ── GitHub ─────────────────────────────────────────────────────
GITHUB_TOKEN: str = _get("GITHUB_TOKEN")

# ── Vector Database (Memory) ───────────────────────────────────
QDRANT_URL: str = _get("QDRANT_URL")
QDRANT_API_KEY: str = _get("QDRANT_API_KEY")

# ── Smart Home (Home Assistant) ────────────────────────────────
HOME_ASSISTANT_URL: str = _get("HOME_ASSISTANT_URL")
HOME_ASSISTANT_TOKEN: str = _get("HOME_ASSISTANT_TOKEN")

# ── Local Models Storage (Keep off C: when C: is low) ─────────
LOCAL_MODELS_DIR: Path = Path(_get("JARVIS_MODELS_DIR", r"D:\JARVIS_Models"))
os.environ.setdefault("OLLAMA_MODELS", str(LOCAL_MODELS_DIR / "ollama"))
os.environ.setdefault("HF_HOME", str(LOCAL_MODELS_DIR / "hf"))

# ── Local-Only AI & Voice Defaults ─────────────────────────────
LLM_BACKEND: str = _get("JARVIS_LLM_BACKEND", "ollama").lower()
OLLAMA_BASE_URL: str = _get("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL: str = _get("OLLAMA_MODEL", "qwen2.5:7b")
OLLAMA_KEEP_ALIVE: str = _get("OLLAMA_KEEP_ALIVE", "60s")
OLLAMA_NUM_CTX: int = max(512, int(_get("OLLAMA_NUM_CTX", "2048") or "2048"))
LOCAL_ROUTING_ENABLED: bool = _get("JARVIS_LOCAL_ROUTING", "true").lower() in ("true", "1", "yes")
KOKORO_VOICE: str = _get("KOKORO_VOICE", "am_adam")
WHISPER_MODEL: str = _get("WHISPER_MODEL", "base.en")

# ── Autonomous Engine ──────────────────────────────────────────
AUTONOMOUS_INTERVAL_SEC: int = max(30, int(_get("JARVIS_AUTONOMOUS_INTERVAL", "900") or "900"))
LEAD_WORKSPACE_DIRS: list[str] = [
    p.strip() for p in _get("JARVIS_LEAD_WORKSPACES", "").split(",") if p.strip()
]

# ── Network & Companion Server ─────────────────────────────────
API_HOST: str = _get("JARVIS_HOST", "0.0.0.0")
API_PORT: int = int(_get("JARVIS_PORT", "8899") or "8899")
JARVIS_ENV: str = _get("JARVIS_ENV", "development").lower()
IS_PRODUCTION: bool = JARVIS_ENV in ("prod", "production")
DAILY_TOKEN_CAP: int = max(0, int(_get("JARVIS_DAILY_TOKEN_CAP", "0") or "0"))
TLS_ENABLED: bool = _get("JARVIS_TLS_ENABLED", "false").lower() in ("true", "1", "yes")


def check_required() -> list[str]:
    """Return a list of critical missing configuration items."""
    issues: list[str] = []
    if LLM_BACKEND != "ollama" and not GEMINI_API_KEY:
        issues.append("GEMINI_API_KEY is not set in .env (or set JARVIS_LLM_BACKEND=ollama for local mode)")
    return issues


def summary() -> dict[str, bool]:
    """Return a quick availability summary for the boot screen."""
    return {
        "Gemini LLM": bool(GEMINI_API_KEY),
        "Web Search (Tavily)": bool(TAVILY_API_KEY),
        "Voice (ElevenLabs)": bool(ELEVENLABS_API_KEY and ELEVENLABS_API_KEY.startswith("sk_")),
        "GitHub": bool(GITHUB_TOKEN),
        "Groq Backup": bool(GROQ_API_KEY),
        "Vector Memory (Qdrant)": bool(QDRANT_URL),
        "Wake Word (Picovoice)": bool(PICOVOICE_ACCESS_KEY),
        "Smart Home (Home Assistant)": bool(HOME_ASSISTANT_URL),
    }
