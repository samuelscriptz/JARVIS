"""
J.A.R.V.I.S. — Task & Reminder System
Persistent task management with due dates, priorities, and status tracking.
"""

from __future__ import annotations

import json
from pathlib import Path
from datetime import datetime, timezone

import config
from tools.base import register_tool

TASKS_PATH = config.BASE_DIR / "tasks.json"


def _load_tasks() -> list[dict]:
    """Load tasks from disk."""
    try:
        if TASKS_PATH.exists():
            return json.loads(TASKS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        pass
    return []


def _save_tasks(tasks: list[dict]) -> None:
    """Persist tasks to disk."""
    TASKS_PATH.write_text(
        json.dumps(tasks, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def get_pending_tasks() -> list[dict]:
    """Return tasks that are not completed, sorted by due date."""
    tasks = _load_tasks()
    pending = [t for t in tasks if t.get("status") != "done"]
    # Sort: overdue first, then by due_date
    def sort_key(t):
        d = t.get("due_date", "9999-12-31")
        return d
    pending.sort(key=sort_key)
    return pending


def get_overdue_and_today() -> list[dict]:
    """Return tasks that are due today or overdue."""
    today = datetime.now().strftime("%Y-%m-%d")
    pending = get_pending_tasks()
    return [t for t in pending if t.get("due_date", "9999-12-31") <= today]


# ── Tool Registrations ─────────────────────────────────────────

@register_tool(
    name="add_task",
    description=(
        "Add a new task or reminder for the user. Use when they say "
        "'remind me to...', 'I need to...', 'schedule...', 'add a task...', etc."
    ),
    parameters={
        "title": {
            "type": "str",
            "description": "Short title/description of the task.",
            "required": True,
        },
        "due_date": {
            "type": "str",
            "description": (
                "Due date in YYYY-MM-DD format. Use today's date if not specified. "
                "For 'tomorrow', calculate the next day's date."
            ),
            "required": True,
        },
        "priority": {
            "type": "str",
            "description": "Priority level: low, medium, or high. Default is medium.",
            "required": False,
        },
    },
)
def add_task(title: str, due_date: str, priority: str = "medium") -> str:
    tasks = _load_tasks()
    task = {
        "title": title.strip(),
        "due_date": due_date.strip(),
        "priority": priority.strip().lower(),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    tasks.append(task)
    _save_tasks(tasks)
    return f"Got it - task added: '{title}' (due: {due_date}, priority: {priority})"


@register_tool(
    name="list_tasks",
    description=(
        "List all pending tasks/reminders. Use when the user asks "
        "'what do I need to do', 'show my tasks', 'what's pending', etc."
    ),
    parameters={},
)
def list_tasks() -> str:
    pending = get_pending_tasks()
    if not pending:
        return "No pending tasks. You're all clear!"

    today = datetime.now().strftime("%Y-%m-%d")
    lines = []
    for i, t in enumerate(pending, 1):
        status = "[OVERDUE]" if t.get("due_date", "") < today else f"[Due: {t['due_date']}]"
        priority_tag = {"high": "[HIGH]", "medium": "[MED]", "low": "[LOW]"}.get(
            t.get("priority", "medium"), "[MED]"
        )
        lines.append(f"{i}. {priority_tag} {t['title']} — {status}")

    return "\n".join(lines)


@register_tool(
    name="complete_task",
    description=(
        "Mark a task as completed. Use when the user says "
        "'done with...', 'finished...', 'completed...', etc."
    ),
    parameters={
        "title": {
            "type": "str",
            "description": "The title (or partial match) of the task to complete.",
            "required": True,
        },
    },
)
def complete_task(title: str) -> str:
    tasks = _load_tasks()
    search = title.strip().lower()
    found = False

    for task in tasks:
        if search in task["title"].lower() and task.get("status") != "done":
            task["status"] = "done"
            task["completed_at"] = datetime.now(timezone.utc).isoformat()
            found = True
            break

    if found:
        _save_tasks(tasks)
        return f"Nice - marked '{title}' as done! [DONE]"
    return f"Couldn't find a pending task matching '{title}'."
