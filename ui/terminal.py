"""
J.A.R.V.I.S. — Terminal UI
A sleek, retro-futuristic Rich-based terminal interface.
"""

from __future__ import annotations

import sys
import time
from typing import Generator

from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.table import Table
from rich.live import Live
from rich.markdown import Markdown
from rich.columns import Columns
from rich import box


# ── Color Palette ──────────────────────────────────────────────
CYAN = "#00d4ff"
GOLD = "#ffd700"
DIM = "#555555"
GREEN = "#00ff88"
RED = "#ff4444"
WHITE = "#e0e0e0"
BG_ACCENT = "#0a1628"

console = Console()


def clear_screen() -> None:
    console.clear()


def boot_screen(config_summary: dict[str, bool], mode: str) -> None:
    """Display the J.A.R.V.I.S. boot sequence."""
    clear_screen()

    # ASCII Art banner
    banner = Text()
    banner.append(r"""
       ██╗ █████╗ ██████╗ ██╗   ██╗██╗███████╗
       ██║██╔══██╗██╔══██╗██║   ██║██║██╔════╝
       ██║███████║██████╔╝██║   ██║██║███████╗
  ██   ██║██╔══██║██╔══██╗╚██╗ ██╔╝██║╚════██║
  ╚█████╔╝██║  ██║██║  ██║ ╚████╔╝ ██║███████║
   ╚════╝ ╚═╝  ╚═╝╚═╝  ╚═╝  ╚═══╝  ╚═╝╚══════╝
""", style=f"bold {CYAN}")

    console.print(banner, justify="center")
    console.print(
        Text("Just A Rather Very Intelligent System", style=f"italic {DIM}"),
        justify="center",
    )
    console.print()

    # Subsystem status table
    table = Table(
        title="[bold]Subsystem Status[/bold]",
        box=box.ROUNDED,
        border_style=CYAN,
        title_style=f"bold {GOLD}",
        show_header=False,
        padding=(0, 2),
    )
    table.add_column("Subsystem", style=f"bold {WHITE}")
    table.add_column("Status", justify="right")

    for name, available in config_summary.items():
        status = Text("● ONLINE", style=f"bold {GREEN}") if available else Text(
            "○ OFFLINE", style=DIM
        )
        table.add_row(name, status)

    table.add_row("Active Mode", Text(mode.upper(), style=f"bold {GOLD}"))

    console.print(Panel(table, border_style=CYAN, padding=(1, 2)), justify="center")
    console.print()
    console.print(
        f"[{DIM}]Type your message below. Commands: /mode, /reset, /memory, /help, /quit[/]",
        justify="center",
    )
    console.print()


def print_separator() -> None:
    console.print(f"[{DIM}]{'─' * 70}[/]")


def get_user_input() -> str:
    """Prompt the user for input with a styled prompt."""
    try:
        console.print(f"\n[bold {GOLD}]You >[/bold {GOLD}] ", end="")
        return input().strip()
    except (EOFError, KeyboardInterrupt):
        return "/quit"


def stream_response(chunks: Generator[str, None, None]) -> str:
    """Print response chunks as they arrive, with a styled header."""
    console.print(f"\n[bold {CYAN}]J.A.R.V.I.S. >[/bold {CYAN}]")
    full_text = ""

    for chunk in chunks:
        # Tool-use indicators
        if chunk.startswith("\n⚙️") or chunk.startswith("\n[Tool]"):
            # Normalize indicator
            clean_chunk = chunk.replace("\n⚙️", "\n[Tool]")
            console.print(f"[{GOLD}]{clean_chunk.strip()}[/]")
        else:
            full_text += chunk

    # Render the final response as Markdown
    if full_text.strip():
        console.print()
        try:
            console.print(Markdown(full_text.strip()))
        except Exception:
            console.print(full_text.strip())

    return full_text


def print_info(message: str) -> None:
    console.print(f"[{CYAN}][i] {message}[/]")


def print_success(message: str) -> None:
    console.print(f"[{GREEN}][+] {message}[/]")


def print_warning(message: str) -> None:
    console.print(f"[{GOLD}][!] {message}[/]")


def print_error(message: str) -> None:
    console.print(f"[bold {RED}][x] {message}[/]")


def print_help() -> None:
    """Display the help panel."""
    help_table = Table(
        title="[bold]Commands[/bold]",
        box=box.ROUNDED,
        border_style=CYAN,
        title_style=f"bold {GOLD}",
    )
    help_table.add_column("Command", style=f"bold {CYAN}")
    help_table.add_column("Description", style=WHITE)

    commands = [
        ("/help", "Show this help message"),
        ("/mode <name>", "Switch mode (normal, developer, focus, research, voice, ambient)"),
        ("/mode", "Show current mode"),
        ("/reset", "Clear conversation history"),
        ("/memory", "Show all stored memories"),
        ("/status", "Show system status"),
        ("/quit", "Exit J.A.R.V.I.S."),
    ]

    for cmd, desc in commands:
        help_table.add_row(cmd, desc)

    console.print(Panel(help_table, border_style=CYAN, padding=(1, 2)))


def print_goodbye() -> None:
    console.print(f"\n[bold {CYAN}]J.A.R.V.I.S.[/bold {CYAN}] [italic {DIM}]"
                  f"Powering down. Until next time, sir.[/]")
