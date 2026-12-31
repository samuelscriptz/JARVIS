"""
J.A.R.V.I.S. Operating Modes
Defines behavioral modifiers for each operating mode.
"""

from dataclasses import dataclass, field


@dataclass
class Mode:
    name: str
    label: str
    system_addendum: str  # injected into the LLM system prompt
    terse: bool = False   # shorten responses
    proactive_search: bool = False
    voice_enabled: bool = False


# ── Mode Definitions ───────────────────────────────────────────

MODES: dict[str, Mode] = {
    "normal": Mode(
        name="normal",
        label="Normal",
        system_addendum=(
            "You are in Normal Mode. Be helpful, clear, and conversational. "
            "Use tools when they are the best way to answer."
        ),
    ),
    "developer": Mode(
        name="developer",
        label="Developer",
        system_addendum=(
            "You are in Developer Mode. Prioritize technical depth. "
            "Show code, commands, and file paths. Be direct and precise. "
            "When the user describes a bug, reason through it step-by-step before suggesting a fix."
        ),
    ),
    "focus": Mode(
        name="focus",
        label="Focus",
        terse=True,
        system_addendum=(
            "You are in Focus Mode. The user is doing deep work. "
            "Be extremely concise — bullet points, no filler. "
            "Only speak when spoken to. Suppress greetings and pleasantries."
        ),
    ),
    "research": Mode(
        name="research",
        label="Research",
        proactive_search=True,
        system_addendum=(
            "You are in Research Mode. For every question, proactively use the "
            "web_search tool to find current, sourced information. "
            "Always cite sources. Present findings in structured bullet points."
        ),
    ),
    "voice": Mode(
        name="voice",
        label="Voice",
        voice_enabled=True,
        system_addendum=(
            "You are in Voice Mode. Keep responses under 3 sentences unless "
            "the user asks for detail. Speak naturally and conversationally. "
            "Avoid markdown formatting — use plain spoken language."
        ),
    ),
    "ambient": Mode(
        name="ambient",
        label="Ambient",
        terse=True,
        system_addendum=(
            "You are in Ambient Mode. Stay silent unless the user directly "
            "addresses you or something genuinely important needs attention. "
            "When you do speak, be extremely brief."
        ),
    ),
    "executive": Mode(
        name="executive",
        label="Executive",
        proactive_search=True,
        system_addendum=(
            "You are in Executive Autonomous Mode. You act as an autonomous Chief of Staff and business operator. "
            "You proactively prioritize high-leverage business opportunities, lead pipelines, outreach drafting, and strategic milestones. "
            "Take initiative, think independently, and suggest actionable business execution steps."
        ),
    ),
}

DEFAULT_MODE = "normal"


class ModeManager:
    """Manages the active operating mode."""

    def __init__(self) -> None:
        self._current: str = DEFAULT_MODE

    @property
    def current(self) -> Mode:
        return MODES[self._current]

    @property
    def name(self) -> str:
        return self._current

    def switch(self, mode_name: str) -> tuple[bool, str]:
        """Switch to a new mode. Returns (success, message)."""
        key = mode_name.lower().strip()
        if key in MODES:
            self._current = key
            return True, f"Switched to {MODES[key].label} Mode."
        available = ", ".join(MODES.keys())
        return False, f"Unknown mode '{mode_name}'. Available: {available}"

    def list_modes(self) -> list[str]:
        return [f"{m.label} — {m.system_addendum[:60]}..." for m in MODES.values()]
