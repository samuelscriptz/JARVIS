"""
J.A.R.V.I.S. — Main Entry Point
Boots the system, displays the HUD, and runs the interactive loop.
"""

from __future__ import annotations

import sys
import os

# Ensure the project root is on the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from core.orchestrator import Orchestrator
from ui import terminal


def handle_command(command: str, orchestrator: Orchestrator) -> bool:
    """
    Handle slash-commands. Returns True if the app should continue,
    False if it should exit.
    """
    parts = command.strip().split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1] if len(parts) > 1 else ""

    if cmd in ("/quit", "/exit", "/q"):
        terminal.print_goodbye()
        return False

    elif cmd == "/help":
        terminal.print_help()

    elif cmd == "/reset":
        orchestrator.reset()
        terminal.print_success("Conversation history cleared.")

    elif cmd == "/mode":
        if arg:
            success, msg = orchestrator.modes.switch(arg)
            if success:
                orchestrator.llm.update_system_instruction(
                    orchestrator._build_system_prompt()
                )
                terminal.print_success(msg)
            else:
                terminal.print_warning(msg)
        else:
            from core.modes import MODES
            terminal.print_info(f"Current mode: {orchestrator.modes.current.label}")
            terminal.print_info(f"Available: {', '.join(MODES.keys())}")

    elif cmd == "/memory":
        mem = orchestrator.memory.recall()
        if mem:
            terminal.print_info("Stored memories:")
            terminal.console.print(f"[dim]{mem}[/dim]")
        else:
            terminal.print_info("No memories stored yet.")

    elif cmd == "/status":
        summary = config.summary()
        terminal.boot_screen(summary, orchestrator.modes.name)

    else:
        terminal.print_warning(f"Unknown command: {cmd}. Type /help for options.")

    return True


def main() -> None:
    """Main entry point."""
    # ── Pre-flight checks ──────────────────────────────────────
    issues = config.check_required()
    if issues:
        terminal.print_error("Configuration errors:")
        for issue in issues:
            terminal.print_error(f"  • {issue}")
        terminal.print_info("Please check your .env / local Ollama configuration and try again.")
        sys.exit(1)

    # ── Ensure workspace exists ────────────────────────────────
    config.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)

    # ── Boot ───────────────────────────────────────────────────
    orchestrator = Orchestrator()
    terminal.boot_screen(config.summary(), orchestrator.modes.name)

    # ── Main loop ──────────────────────────────────────────────
    while True:
        try:
            # Check if voice mode is active
            if orchestrator.modes.current.voice_enabled:
                from voice import wake_word
                from voice import stt
                
                # Wait for wake word if configured
                if wake_word.is_available():
                    try:
                        wake_word.wait_for_wake_word()
                    except KeyboardInterrupt:
                        terminal.console.print()
                        terminal.print_info("Bypassing wake word activation.")

                terminal.print_info("Listening... (Speak or press Ctrl+C to type)")
                try:
                    user_input = stt.listen()
                    if user_input:
                        terminal.console.print(f"[bold {terminal.GOLD}]You (Voice) ▸[/bold {terminal.GOLD}] {user_input}")
                    else:
                        terminal.print_warning("No speech detected. Falling back to typing:")
                        user_input = terminal.get_user_input()
                except KeyboardInterrupt:
                    # Allow user to break out of listening and type instead
                    terminal.console.print()
                    terminal.print_info("Switching to keyboard input:")
                    user_input = terminal.get_user_input()
            else:
                user_input = terminal.get_user_input()

            if not user_input:
                continue

            # Handle slash-commands
            if user_input.startswith("/"):
                should_continue = handle_command(user_input, orchestrator)
                if not should_continue:
                    break
                continue

            # Send to LLM and stream response with CLI confirmation guardrails
            from tools.base import set_confirmation_handler

            def _cli_confirm(tool_name: str, tool_args: dict, risk_level: str) -> bool:
                terminal.print_warning(
                    f"[{risk_level.upper()}] Tool '{tool_name}' requested with args: {tool_args}"
                )
                ans = input("Approve execution? [y/N]: ").strip().lower()
                return ans in ("y", "yes")

            set_confirmation_handler(_cli_confirm)
            try:
                response_chunks = orchestrator.chat(user_input)
                full_response = terminal.stream_response(response_chunks)
            finally:
                set_confirmation_handler(None)

            # Speak response if voice mode is active
            if orchestrator.modes.current.voice_enabled:
                from voice import tts
                # Speak the response (stripping markdown emojis/symbols for clean TTS)
                clean_text = full_response.replace("*", "").replace("#", "").strip()
                tts.speak(clean_text)

        except KeyboardInterrupt:
            terminal.print_goodbye()
            break
        except Exception as exc:
            terminal.print_error(f"Unexpected error: {exc}")
            terminal.print_info("You can continue chatting or type /quit to exit.")


if __name__ == "__main__":
    main()
