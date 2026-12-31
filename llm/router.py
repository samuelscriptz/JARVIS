"""ProviderRouter — routes simple low-latency requests to local Ollama when available."""

from __future__ import annotations

import time
import requests

import config


_COMPLEX_KEYWORDS = (
    "code",
    "refactor",
    "debug",
    "screen",
    "screenshot",
    "github",
    "pull request",
    "search",
    "research",
    "mcp",
    "proposal",
    "analyze",
    "architecture",
    "summarize",
    "email",
    "gmail",
)


class ProviderRouter:
    """Decides whether a turn can be handled locally by Ollama before hitting cloud LLMs."""

    def __init__(self, health_ttl_sec: float = 30.0) -> None:
        self._health_ttl_sec = health_ttl_sec
        self._last_check_ts: float = 0.0
        self._ollama_ok: bool = False

    def is_ollama_available(self, force: bool = False) -> bool:
        """Check if local Ollama is reachable, caching the result for health_ttl_sec."""
        now = time.time()
        if not force and (now - self._last_check_ts) < self._health_ttl_sec:
            return self._ollama_ok

        url = f"{config.OLLAMA_BASE_URL.rstrip('/')}/api/tags"
        try:
            resp = requests.get(url, timeout=0.4)
            self._ollama_ok = resp.status_code == 200
        except Exception:
            self._ollama_ok = False
        self._last_check_ts = now
        return self._ollama_ok

    def should_route_locally(self, user_text: str) -> bool:
        """Return True if user_text is simple enough for local Ollama and Ollama is up."""
        if not getattr(config, "LOCAL_ROUTING_ENABLED", True):
            return False
        if not config.OLLAMA_MODEL:
            return False

        text = (user_text or "").strip().lower()
        if not text or len(text) > 220:
            return False
        if any(kw in text for kw in _COMPLEX_KEYWORDS):
            return False

        return self.is_ollama_available()
