"""
J.A.R.V.I.S. Autonomous Executive Engine
Runs a continuous, proactive background cycle (Heartbeat Loop) that autonomously
thinks, evaluates business goals, prioritizes tasks, scans lead pipelines,
and notifies the user without requiring manual prompts.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import config
from tools.business import (
    _load_business_state,
    _save_business_state,
    append_autonomous_log,
)
from tools.tasks import get_overdue_and_today, get_pending_tasks

logger = logging.getLogger("JARVIS.AutonomousEngine")


class AutonomousEngine:
    """Proactive Executive Agent Daemon."""

    def __init__(
        self,
        orchestrator: Any,
        interval_seconds: int | None = None,
        event_callback: Optional[Callable[[dict[str, Any]], None]] = None,
        alert_cooldown_sec: float = 3600.0,
    ) -> None:
        self.orchestrator = orchestrator
        self.interval_seconds = (
            int(interval_seconds)
            if interval_seconds is not None
            else getattr(config, "AUTONOMOUS_INTERVAL_SEC", 900)
        )
        self.event_callback = event_callback
        self.alert_cooldown_sec = alert_cooldown_sec
        self.enabled = True
        self.running = False
        self._thread: Optional[threading.Thread] = None
        self._wake_cond = threading.Condition()
        self._pending_trigger: Optional[str] = None
        self._recent_alerts: dict[str, float] = {}
        self.last_pulse: Optional[str] = None
        self.last_action_summary: str = "Initialized. Waiting for first pulse."

    def start(self) -> None:
        """Start the autonomous background heartbeat loop."""
        if self.running:
            return
        self.running = True
        self._thread = threading.Thread(
            target=self._heartbeat_loop,
            daemon=True,
            name="JARVIS-Autonomous-Daemon",
        )
        self._thread.start()
        logger.info("[AutonomousEngine] Background daemon started.")

    def stop(self) -> None:
        """Stop the background heartbeat loop immediately."""
        self.running = False
        with self._wake_cond:
            self._wake_cond.notify_all()

    def trigger_now(self, reason: str = "Event Trigger") -> None:
        """Wake the background daemon immediately without waiting for the full interval."""
        with self._wake_cond:
            self._pending_trigger = reason
            self._wake_cond.notify_all()

    def notify_event(self, source: str, details: str, severity: str = "info") -> dict[str, Any]:
        """Push an event-driven notification into the autonomous stream & audit log."""
        now_iso = datetime.now(timezone.utc).isoformat()
        append_autonomous_log(source, details, status=severity)
        event = {
            "timestamp": now_iso,
            "trigger": source,
            "severity": severity,
            "tasks_pending": len(get_pending_tasks()),
            "urgent_tasks": len(get_overdue_and_today()),
            "goals_active": len(_load_business_state().get("primary_goals", [])),
            "speak_alert": severity in ("warning", "critical"),
            "actions": [details],
        }
        self.last_action_summary = details
        if self.event_callback:
            try:
                self.event_callback(event)
            except Exception:
                pass
        return event

    def _should_emit_alert(self, alert_key: str) -> bool:
        """Suppress duplicate alerts within alert_cooldown_sec."""
        now = time.time()
        last = self._recent_alerts.get(alert_key)
        if last is not None and (now - last) < self.alert_cooldown_sec:
            return False
        self._recent_alerts[alert_key] = now
        return True

    def toggle(self, enable: Optional[bool] = None) -> bool:
        """Toggle active autonomous execution."""
        if enable is not None:
            self.enabled = enable
        else:
            self.enabled = not self.enabled
        return self.enabled

    def _heartbeat_loop(self) -> None:
        """Event-aware background execution cycle."""
        with self._wake_cond:
            self._wake_cond.wait(timeout=5)

        if self.running and self.enabled:
            try:
                self.pulse(reason="System Startup")
            except Exception as e:
                logger.error(f"[AutonomousEngine] Initial pulse error: {e}")

        while self.running:
            trigger_reason = "Scheduled Heartbeat"
            with self._wake_cond:
                self._wake_cond.wait(timeout=self.interval_seconds)
                if self._pending_trigger:
                    trigger_reason = self._pending_trigger
                    self._pending_trigger = None

            if self.running and self.enabled:
                try:
                    self.pulse(reason=trigger_reason)
                except Exception as exc:
                    logger.error(f"[AutonomousEngine] Pulse error: {exc}")

    def pulse(self, reason: str = "Manual Trigger") -> dict[str, Any]:
        """Execute one autonomous executive thinking and action cycle (read/alert only)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        self.last_pulse = now_iso

        business_state = _load_business_state()
        priority_rank = {"high": 0, "medium": 1, "low": 2}
        urgent_tasks = sorted(
            get_overdue_and_today(),
            key=lambda t: (priority_rank.get(str(t.get("priority", "medium")).lower(), 1), t.get("due_date", "9999-12-31")),
        )
        pending_tasks = get_pending_tasks()

        actions_taken: list[str] = []
        severity = "info"

        # ── 1. Check & Alert on Prioritized Urgent Tasks ──────────
        if urgent_tasks:
            titles = ", ".join(t.get("title", "") for t in urgent_tasks[:3])
            alert_msg = f"{len(urgent_tasks)} urgent/due tasks require attention: {titles}"
            severity = "warning"
            if self._should_emit_alert(f"urgent:{titles}"):
                actions_taken.append(alert_msg)
                self._notify_user("J.A.R.V.I.S. Task Priority", alert_msg)
                append_autonomous_log("Task Monitoring", alert_msg)

        # ── 2. System Health Monitoring ────────────────────────────
        try:
            import psutil
            mem_pct = psutil.virtual_memory().percent
            if mem_pct >= 90 and self._should_emit_alert("ram_high"):
                mem_msg = f"High memory usage detected ({mem_pct:.0f}% RAM)."
                severity = "critical"
                actions_taken.append(mem_msg)
                append_autonomous_log("System Health", mem_msg)
            batt = psutil.sensors_battery()
            if batt and not batt.power_plugged and batt.percent <= 15 and self._should_emit_alert("battery_low"):
                batt_msg = f"Low battery warning ({batt.percent:.0f}% remaining, unplugged)."
                severity = "critical"
                actions_taken.append(batt_msg)
                self._notify_user("J.A.R.V.I.S. Battery Alert", batt_msg)
                append_autonomous_log("System Health", batt_msg)
        except Exception:
            pass

        # ── 3. Configured Business Pipeline Workspaces ─────────────
        for ws_dir in getattr(config, "LEAD_WORKSPACE_DIRS", []):
            lead_workspace = Path(ws_dir)
            if lead_workspace.exists():
                data_files = list(lead_workspace.glob("*.json")) + list(lead_workspace.glob("*.csv"))
                if data_files and self._should_emit_alert(f"lead:{lead_workspace.name}:{len(data_files)}"):
                    lead_summary = f"Detected {len(data_files)} active dataset/lead outputs in {lead_workspace.name}."
                    actions_taken.append(lead_summary)
                    append_autonomous_log("Lead Watcher", lead_summary)

        # ── 4. Autonomous Executive Summary ────────────────────────
        summary_event = {
            "timestamp": now_iso,
            "trigger": reason,
            "severity": severity,
            "tasks_pending": len(pending_tasks),
            "urgent_tasks": len(urgent_tasks),
            "goals_active": len(business_state.get("primary_goals", [])),
            "speak_alert": bool(urgent_tasks and actions_taken) or severity == "critical",
            "actions": actions_taken or ["System nominal. Business objectives tracked."],
        }

        self.last_action_summary = "; ".join(summary_event["actions"])

        business_state["last_autonomous_check"] = now_iso
        _save_business_state(business_state)

        # Dispatch event to UI if callback registered
        if self.event_callback:
            try:
                self.event_callback(summary_event)
            except Exception:
                pass

        return summary_event

    def run_morning_briefing(self) -> dict[str, Any]:
        """Generate an executive briefing covering tasks, business goals, MCP servers, and system health."""
        now_iso = datetime.now(timezone.utc).isoformat()
        urgent_tasks = get_overdue_and_today()
        pending_tasks = get_pending_tasks()
        business_state = _load_business_state()
        goals = business_state.get("primary_goals", [])

        briefing_lines = [
            f"Pending tasks: {len(pending_tasks)} ({len(urgent_tasks)} urgent/due today).",
            f"Active business goals: {len(goals)}.",
        ]

        try:
            import psutil
            cpu = psutil.cpu_percent(interval=0.1)
            mem = psutil.virtual_memory().percent
            briefing_lines.append(f"System health: CPU {cpu:.0f}%, RAM {mem:.0f}%.")
        except Exception:
            pass

        try:
            from mcp import get_mcp_manager
            mcp_statuses = get_mcp_manager().get_statuses()
            connected = sum(1 for s in mcp_statuses if s.connected)
            if mcp_statuses:
                briefing_lines.append(f"MCP servers: {connected}/{len(mcp_statuses)} connected.")
        except Exception:
            pass

        event = {
            "timestamp": now_iso,
            "trigger": "Executive Briefing",
            "tasks_pending": len(pending_tasks),
            "urgent_tasks": len(urgent_tasks),
            "goals_active": len(goals),
            "speak_alert": True,
            "actions": briefing_lines,
        }
        self.last_action_summary = "; ".join(briefing_lines)
        append_autonomous_log("Executive Briefing", self.last_action_summary)

        if self.event_callback:
            try:
                self.event_callback(event)
            except Exception:
                pass
        return event

    def _notify_user(self, title: str, message: str) -> None:
        """Send a native Windows desktop notification."""
        try:
            safe_title = str(title).replace("'", "''")
            safe_message = str(message).replace("'", "''")
            # Native PowerShell Toast notification
            ps_script = (
                f"[void] [System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms'); "
                f"$notify = New-Object System.Windows.Forms.NotifyIcon; "
                f"$notify.Icon = [System.Drawing.SystemIcons]::Information; "
                f"$notify.BalloonTipTitle = '{safe_title}'; "
                f"$notify.BalloonTipText = '{safe_message}'; "
                f"$notify.Visible = $True; "
                f"$notify.ShowBalloonTip(5000);"
            )
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass

    def get_status(self) -> dict[str, Any]:
        """Return diagnostic status of the engine."""
        return {
            "enabled": self.enabled,
            "running": self.running,
            "interval_seconds": self.interval_seconds,
            "last_pulse": self.last_pulse,
            "last_action": self.last_action_summary,
        }
