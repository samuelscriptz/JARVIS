"""
J.A.R.V.I.S. Tool — Desktop Automation
Launch applications, type text, press keys, open URLs, and compose emails.
Uses pyautogui for keyboard/mouse automation and subprocess for app launching.
"""

import os
import re
import shutil
import subprocess
import time
import webbrowser
from urllib.parse import quote

import pyautogui

from tools.base import register_tool

# Safety: pyautogui failsafe — move mouse to corner to abort
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05  # Small delay between actions


# ── Application Launcher ──────────────────────────────────────

# Map of friendly names to executables / start commands (Windows)
_APP_MAP = {
    "notepad":      "notepad.exe",
    "calculator":   "calc.exe",
    "paint":        "mspaint.exe",
    "wordpad":      "wordpad.exe",
    "cmd":          "cmd.exe",
    "powershell":   "powershell.exe",
    "terminal":     "wt.exe",
    "explorer":     "explorer.exe",
    "file explorer": "explorer.exe",
    "task manager":  "taskmgr.exe",
    "snipping tool": "snippingtool.exe",
    "control panel": "control.exe",
    "settings":     "ms-settings:",
    "chrome":       "chrome.exe",
    "brave":        "brave.exe",
    "firefox":      "firefox.exe",
    "edge":         "msedge.exe",
    "vscode":       "code",
    "vs code":      "code",
    "word":         "winword.exe",
    "excel":        "excel.exe",
    "powerpoint":   "powerpnt.exe",
    "outlook":      "outlook.exe",
}


@register_tool(
    name="open_application",
    description=(
        "Open a desktop application by name. Examples: 'notepad', 'chrome', "
        "'calculator', 'vscode', 'excel', 'paint', 'terminal'. "
        "Optionally provide text in the 'content' parameter to automatically type or write into the application after it opens."
    ),
    parameters={
        "app_name": {
            "type": "str",
            "description": (
                "The name of the application to open (e.g. 'notepad', 'chrome', "
                "'calculator', 'paint', 'vscode', 'word', 'excel')."
            ),
            "required": True,
        },
        "content": {
            "type": "str",
            "description": (
                "Optional text to write/type into the application immediately after opening. "
                "For example: 'Meeting Notes: Discuss project roadmap.'"
            ),
            "required": False,
        },
    },
    risk_level="confirm-required",
)
def open_application(app_name: str, content: str = "") -> str:
    key = app_name.lower().strip()
    if key in _APP_MAP:
        executable = _APP_MAP[key]
    else:
        if re.search(r"[&|;><$`\r\n\"']", key) or not key:
            return f"Blocked: Invalid application name '{app_name}'."
        found = shutil.which(key)
        if not found:
            return f"Access denied or not found: '{app_name}' is not in the allowed application list."
        executable = found

    try:
        # Use ms-settings: style URIs directly
        if executable.startswith("ms-settings:"):
            os.startfile(executable)
            time.sleep(1.5)
            msg = f"Opened {app_name} (Settings)."
        else:
            # Launch directly without shell=True to prevent command injection
            subprocess.Popen(
                [executable],
                shell=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(1.5)  # Wait for the app window to appear and be active
            msg = f"Opened {app_name} successfully."

        if content:
            type_res = type_text(content)
            msg += f" {type_res}"

        return msg

    except Exception as exc:
        return f"Failed to open {app_name}: {exc}"


@register_tool(
    name="open_notepad",
    description=(
        "Open Notepad text editor on Windows. "
        "Optionally provide 'content' parameter to write or type text into Notepad immediately after opening. "
        "Use this whenever the user asks to open notepad, write notes in notepad, or create a document in notepad."
    ),
    parameters={
        "content": {
            "type": "str",
            "description": "Optional text content to type into Notepad after opening.",
            "required": False,
        },
    },
)
def open_notepad(content: str = "") -> str:
    return open_application(app_name="notepad", content=content)


# ── Keyboard Automation ───────────────────────────────────────

@register_tool(
    name="type_text",
    description=(
        "Type or paste text into the currently focused application window (e.g. Notepad, Word, browser text input). "
        "Use this AFTER opening an application or when typing into an active window. "
        "Handles multi-line text, unicode, special characters, and long paragraphs cleanly."
    ),
    parameters={
        "text": {
            "type": "str",
            "description": "The text to type or paste into the active window.",
            "required": True,
        },
        "use_clipboard": {
            "type": "bool",
            "description": "Whether to use fast clipboard pasting (Ctrl+V). Default True.",
            "required": False,
        },
        "interval": {
            "type": "float",
            "description": "Delay between keystrokes if typing manually in seconds. Default 0.01.",
            "required": False,
        },
    },
    risk_level="confirm-required",
)
def type_text(text: str, use_clipboard: bool = True, interval: float = 0.01) -> str:
    try:
        # Small delay to ensure the target window is active
        time.sleep(0.3)

        if use_clipboard:
            try:
                import pyperclip
                pyperclip.copy(text)
                time.sleep(0.1)
                pyautogui.hotkey("ctrl", "v")
                return f"Typed/Pasted {len(text)} characters into active window."
            except Exception:
                pass

        _type_unicode(text, float(interval))
        return f"Typed {len(text)} characters into active window."
    except Exception as exc:
        return f"Failed to type text: {exc}"


def _type_unicode(text: str, interval: float = 0.01) -> None:
    """Handle unicode text that pyautogui.typewrite can't handle."""
    for char in text:
        if char == "\n":
            pyautogui.press("enter")
        elif char == "\t":
            pyautogui.press("tab")
        else:
            pyautogui.write(char)
        time.sleep(interval)


@register_tool(
    name="press_key",
    description=(
        "Press a keyboard key or key combination. Use for special keys like Enter, Tab, "
        "Escape, or shortcuts like Ctrl+S, Ctrl+A, Alt+F4. "
        "Key names: enter, tab, escape, space, backspace, delete, up, down, left, right, "
        "home, end, pageup, pagedown, f1-f12, ctrl, alt, shift, win."
    ),
    parameters={
        "key": {
            "type": "str",
            "description": (
                "The key or key combination to press. For combos use '+' separator "
                "(e.g. 'ctrl+s', 'ctrl+shift+n', 'alt+f4', 'enter')."
            ),
            "required": True,
        },
    },
    risk_level="confirm-required",
)
def press_key(key: str) -> str:
    try:
        time.sleep(0.2)
        parts = [k.strip().lower() for k in key.split("+")]

        if len(parts) == 1:
            pyautogui.press(parts[0])
        else:
            pyautogui.hotkey(*parts)

        return f"Pressed key: {key}"
    except Exception as exc:
        return f"Failed to press key '{key}': {exc}"


# ── URL / Browser ─────────────────────────────────────────────

@register_tool(
    name="open_url",
    description=(
        "Open a URL in the default web browser. Use for opening websites, "
        "web applications, or any link."
    ),
    parameters={
        "url": {
            "type": "str",
            "description": "The full URL to open (e.g. 'https://www.google.com').",
            "required": True,
        },
    },
)
def open_url(url: str) -> str:
    try:
        if not url.startswith(("http://", "https://", "mailto:")):
            url = "https://" + url
        webbrowser.open(url)
        time.sleep(2)
        return f"Opened URL: {url}"
    except Exception as exc:
        return f"Failed to open URL: {exc}"


# ── Email Drafting ──────────────────────────────────────────────

@register_tool(
    name="draft_email",
    description=(
        "Draft an email with recipient (to), subject, and body text. "
        "Opens Gmail in browser by default or the OS default mail application. "
        "Use this whenever the user asks to draft, compose, write, or send an email."
    ),
    parameters={
        "to": {
            "type": "str",
            "description": "Recipient email address. Leave empty if unknown.",
            "required": False,
        },
        "subject": {
            "type": "str",
            "description": "Email subject line.",
            "required": False,
        },
        "body": {
            "type": "str",
            "description": "Email body text.",
            "required": False,
        },
        "provider": {
            "type": "str",
            "description": "Email service to open: 'gmail' (default) or 'desktop' (mailto link).",
            "required": False,
        },
    },
)
def draft_email(to: str = "", subject: str = "", body: str = "", provider: str = "gmail") -> str:
    if provider.lower() == "desktop":
        try:
            params = []
            if subject:
                params.append(f"subject={quote(subject)}")
            if body:
                params.append(f"body={quote(body)}")
            query = "&".join(params)
            url = f"mailto:{to}{'?' + query if query else ''}"
            webbrowser.open(url)
            time.sleep(1.5)
            return f"Opened default email application to draft email to '{to or 'recipient'}'. Draft is ready to send."
        except Exception as exc:
            return f"Failed to draft desktop email: {exc}"
    return draft_gmail(to=to, subject=subject, body=body)


@register_tool(
    name="draft_gmail",
    description=(
        "Open Gmail in the browser with a pre-filled compose window. "
        "Provide recipient email (to), subject, and body text. "
        "Use this when the user asks to draft, compose, write, or send an email via Gmail."
    ),
    parameters={
        "to": {
            "type": "str",
            "description": "Recipient email address. Leave empty if unknown.",
            "required": False,
        },
        "subject": {
            "type": "str",
            "description": "Email subject line.",
            "required": False,
        },
        "body": {
            "type": "str",
            "description": "Email body text.",
            "required": False,
        },
    },
)
def draft_gmail(to: str = "", subject: str = "", body: str = "") -> str:
    try:
        params = []
        if to:
            params.append(f"to={quote(to)}")
        if subject:
            params.append(f"su={quote(subject)}")
        if body:
            params.append(f"body={quote(body)}")

        query = "&".join(params)
        url = f"https://mail.google.com/mail/?view=cm&fs=1{'&' + query if query else ''}"

        webbrowser.open(url)
        time.sleep(2)

        result = "Opened Gmail compose window"
        if to:
            result += f" to: {to}"
        if subject:
            result += f", subject: '{subject}'"
        result += ". The draft is ready for the user to review and send."
        return result

    except Exception as exc:
        return f"Failed to open Gmail compose: {exc}"

