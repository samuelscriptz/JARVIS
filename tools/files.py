"""
J.A.R.V.I.S. Tool — File Operations
Safe workspace-scoped file manipulation.
"""

import os
import threading
from pathlib import Path

from tools.base import register_tool
import config

_UNDO_LOCK = threading.Lock()
_UNDO_STACK: list[dict] = []
_MAX_UNDO = 50


def _safe_path(filepath: str) -> Path:
    """Resolve a path strictly within the workspace directory (prevents prefix/traversal bypass)."""
    workspace = config.WORKSPACE_DIR.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    resolved = (workspace / filepath).resolve()
    if not resolved.is_relative_to(workspace):
        raise PermissionError("Access denied: path is outside the workspace.")
    return resolved


@register_tool(
    name="read_file",
    description=(
        "Read the contents of a file from the JARVIS workspace directory. "
        "The filepath is relative to the workspace folder."
    ),
    parameters={
        "filepath": {
            "type": "str",
            "description": "Relative path to the file within the workspace.",
            "required": True,
        },
    },
)
def read_file(filepath: str) -> str:
    try:
        p = _safe_path(filepath)
        if not p.exists():
            return f"File not found: {filepath}"
        content = p.read_text(encoding="utf-8")
        if len(content) > 10_000:
            return content[:10_000] + f"\n\n... (truncated, total {len(content)} chars)"
        return content
    except Exception as exc:
        return f"Error reading file: {exc}"


@register_tool(
    name="write_file",
    description=(
        "Create or overwrite a file in the JARVIS workspace directory. "
        "The filepath is relative to the workspace folder. "
        "Parent directories are created automatically."
    ),
    parameters={
        "filepath": {
            "type": "str",
            "description": "Relative path for the file within the workspace.",
            "required": True,
        },
        "content": {
            "type": "str",
            "description": "The text content to write to the file.",
            "required": True,
        },
    },
    risk_level="confirm-required",
)
def write_file(filepath: str, content: str) -> str:
    try:
        p = _safe_path(filepath)
        existed = p.exists()
        prev_content = p.read_text(encoding="utf-8") if existed and p.is_file() else None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        with _UNDO_LOCK:
            _UNDO_STACK.append({
                "path": str(p),
                "rel": filepath,
                "existed": existed,
                "previous_content": prev_content,
            })
            if len(_UNDO_STACK) > _MAX_UNDO:
                _UNDO_STACK.pop(0)
        return f"File written: {filepath} ({len(content)} chars)"
    except Exception as exc:
        return f"Error writing file: {exc}"


@register_tool(
    name="undo_last_file_change",
    description=(
        "Revert the most recent write_file operation in the JARVIS workspace, "
        "restoring the previous file content or deleting a newly created file."
    ),
    parameters={},
    risk_level="confirm-required",
)
def undo_last_file_change() -> str:
    try:
        with _UNDO_LOCK:
            if not _UNDO_STACK:
                return "No file changes in undo history."
            entry = _UNDO_STACK.pop()

        p = Path(entry["path"])
        if entry["existed"]:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(entry["previous_content"] or "", encoding="utf-8")
            return f"Reverted '{entry['rel']}' to its previous content."
        if p.exists():
            p.unlink()
        return f"Reverted creation of '{entry['rel']}' (file deleted)."
    except Exception as exc:
        return f"Undo failed: {exc}"


@register_tool(
    name="list_directory",
    description=(
        "List all files and folders in a directory within the JARVIS workspace. "
        "The path is relative to the workspace folder. Use '.' to list the workspace root."
    ),
    parameters={
        "path": {
            "type": "str",
            "description": "Relative directory path within the workspace. Use '.' for root.",
            "required": True,
        },
    },
)
def list_directory(path: str = ".") -> str:
    try:
        p = _safe_path(path)
        if not p.exists():
            return f"Directory not found: {path}"
        if not p.is_dir():
            return f"Not a directory: {path}"

        entries: list[str] = []
        for item in sorted(p.iterdir()):
            prefix = "📁" if item.is_dir() else "📄"
            size = ""
            if item.is_file():
                sz = item.stat().st_size
                size = f" ({sz:,} bytes)"
            entries.append(f"  {prefix} {item.name}{size}")

        if not entries:
            return f"Directory '{path}' is empty."
        return f"Contents of {path}/:\n" + "\n".join(entries)

    except Exception as exc:
        return f"Error listing directory: {exc}"
