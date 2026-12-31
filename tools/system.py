"""
J.A.R.V.I.S. Tool — System Utilities
Provides time, date, system info, and shell execution.
"""

import os
import platform
import re
import subprocess
from datetime import datetime, timezone

import config

import psutil

from tools.base import register_tool


@register_tool(
    name="get_current_time",
    description="Get the current local date and time.",
    parameters={},
)
def get_current_time() -> str:
    now = datetime.now()
    utc = datetime.now(timezone.utc)
    return (
        f"Local: {now.strftime('%A, %B %d, %Y at %I:%M:%S %p')}\n"
        f"UTC:   {utc.strftime('%Y-%m-%d %H:%M:%S UTC')}"
    )


@register_tool(
    name="get_system_info",
    description="Get information about the operating system, CPU, memory, and disk usage.",
    parameters={},
)
def get_system_info() -> str:
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    cpu_percent = psutil.cpu_percent(interval=0.5)

    return (
        f"OS: {platform.system()} {platform.release()} ({platform.machine()})\n"
        f"Python: {platform.python_version()}\n"
        f"CPU: {psutil.cpu_count()} cores, {cpu_percent}% usage\n"
        f"Memory: {mem.used // (1024**3):.1f} GB / {mem.total // (1024**3):.1f} GB "
        f"({mem.percent}% used)\n"
        f"Disk: {disk.used // (1024**3):.1f} GB / {disk.total // (1024**3):.1f} GB "
        f"({disk.percent}% used)"
    )


_DANGEROUS_PATTERNS = [
    r"\brm\s+-rf\b",
    r"\bdel\s+/[sqf]",
    r"\b(rmdir|rd)\s+/s",
    r"\bformat\s+[a-z]:",
    r"\bdiskpart\b",
    r"\breg\s+delete\b",
    r"\bbcdedit\b",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\b(invoke-expression|iex)\b",
    r"powershell\s+.*-enc",
    r"\|\s*(sh|bash|powershell|cmd)\b",
]


@register_tool(
    name="run_shell_command",
    description=(
        "Execute a shell command on the local system and return the output. "
        "Use this for quick system tasks like checking processes, listing files outside "
        "the workspace, running git commands, or performing calculations. "
        "Commands are limited to 30-second timeout. "
        "NEVER use this for destructive operations without explicit user confirmation."
    ),
    parameters={
        "command": {
            "type": "str",
            "description": "The shell command to execute.",
            "required": True,
        },
    },
    risk_level="destructive",
)
def run_shell_command(command: str) -> str:
    cmd_lower = command.lower().strip()
    if not cmd_lower:
        return "Blocked: Empty command."
    for pattern in _DANGEROUS_PATTERNS:
        if re.search(pattern, cmd_lower):
            return f"Blocked: '{command}' matches a dangerous pattern. Refusing to execute."

    try:
        config.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(config.WORKSPACE_DIR),
        )
        output = result.stdout.strip()
        errors = result.stderr.strip()

        parts: list[str] = []
        if output:
            parts.append(f"stdout:\n{output[:4000]}")
        if errors:
            parts.append(f"stderr:\n{errors[:1500]}")
        if result.returncode != 0:
            parts.append(f"Exit code: {result.returncode}")

        return "\n".join(parts) if parts else "(no output)"

    except subprocess.TimeoutExpired:
        return f"Command timed out after 30 seconds: {command}"
    except Exception as exc:
        return f"Command failed: {exc}"
