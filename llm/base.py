"""Provider-independent LLM abstractions, normalized messages, and telemetry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import threading
from typing import Any, Generator, Optional


@dataclass
class NormalizedToolCall:
    """Provider-agnostic representation of a model tool call."""
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class NormalizedMessage:
    """Provider-agnostic conversation turn stored independently of SDK types."""
    role: str  # "user" | "assistant" | "tool"
    text: str = ""
    tool_calls: list[NormalizedToolCall] = field(default_factory=list)
    tool_call_id: Optional[str] = None
    tool_name: Optional[str] = None


@dataclass
class ProviderStats:
    """Per-provider latency, token, and failure counters."""
    requests: int = 0
    successes: int = 0
    failures: int = 0
    total_latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    last_error: str = ""

    @property
    def avg_latency_ms(self) -> float:
        return round(self.total_latency_ms / self.successes, 2) if self.successes else 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["avg_latency_ms"] = self.avg_latency_ms
        return d


class ProviderTelemetry:
    """Thread-safe telemetry collector across Gemini, Groq, and Ollama."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stats: dict[str, ProviderStats] = {
            "gemini": ProviderStats(),
            "groq": ProviderStats(),
            "ollama": ProviderStats(),
        }
        self._budget_date: str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._daily_cloud_tokens: int = 0

    def _rollover_day_if_needed(self) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self._budget_date:
            self._budget_date = today
            self._daily_cloud_tokens = 0

    def is_spend_cap_exceeded(self, daily_cap: int) -> bool:
        """Return True if daily_cap > 0 and cloud token usage has reached it."""
        if daily_cap <= 0:
            return False
        with self._lock:
            self._rollover_day_if_needed()
            return self._daily_cloud_tokens >= daily_cap

    def get_daily_cloud_tokens(self) -> int:
        with self._lock:
            self._rollover_day_if_needed()
            return self._daily_cloud_tokens

    def record_success(
        self,
        provider: str,
        latency_ms: float,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> None:
        with self._lock:
            self._rollover_day_if_needed()
            st = self._stats.setdefault(provider, ProviderStats())
            st.requests += 1
            st.successes += 1
            st.total_latency_ms += max(0.0, latency_ms)
            p_tok = max(0, int(prompt_tokens or 0))
            c_tok = max(0, int(completion_tokens or 0))
            st.prompt_tokens += p_tok
            st.completion_tokens += c_tok
            if provider in ("gemini", "groq"):
                self._daily_cloud_tokens += p_tok + c_tok

    def record_failure(self, provider: str, latency_ms: float, error: str) -> None:
        with self._lock:
            st = self._stats.setdefault(provider, ProviderStats())
            st.requests += 1
            st.failures += 1
            st.total_latency_ms += max(0.0, latency_ms)
            st.last_error = str(error)[:300]

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {name: st.to_dict() for name, st in self._stats.items()}


class LLMProvider(ABC):
    """Abstract interface that Orchestrator relies on for chat & history."""

    last_provider_used: str = "gemini"

    @abstractmethod
    def send(self, user_text: str) -> Generator[str, None, None]:
        """Send a user turn and yield response text / tool notifications."""

    @abstractmethod
    def update_system_instruction(self, instruction: str) -> None:
        """Update the active system instruction."""

    @abstractmethod
    def reset_history(self) -> None:
        """Clear conversation history."""

    @property
    @abstractmethod
    def history_length(self) -> int:
        """Return number of messages in conversation history."""

    @abstractmethod
    def trim_history(self, keep_last: int = 20) -> None:
        """Trim history to the most recent messages."""

    @abstractmethod
    def inject_history(self, role: str, text: str) -> None:
        """Append a historical message into conversation context."""

    def get_telemetry(self) -> dict[str, Any]:
        """Return provider telemetry metrics."""
        return {}
