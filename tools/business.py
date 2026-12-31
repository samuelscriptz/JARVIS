"""
J.A.R.V.I.S. — Autonomous Business & Executive Engine Tools
Enables autonomous goal tracking, lead intelligence, proposal drafting,
and business pipeline orchestration.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

import config
from tools.base import register_tool

BUSINESS_STATE_PATH = config.BASE_DIR / "business_state.json"
AUTONOMOUS_LOGS_PATH = config.BASE_DIR / "autonomous_logs.json"


def _load_business_state() -> dict[str, Any]:
    """Load persistent business state from disk."""
    default_state = {
        "business_name": "Autonomous Operations",
        "primary_goals": [
            {
                "id": "g1",
                "title": "Scale B2B Commercial Water & Automation Pipeline",
                "target": "50 qualified leads",
                "status": "in_progress",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        ],
        "leads_pipeline": [],
        "outreach_campaigns": [],
        "revenue_metrics": {
            "monthly_target": "$5,000",
            "active_clients": 0,
            "pipeline_value": "$12,000",
        },
        "last_autonomous_check": None,
    }
    if BUSINESS_STATE_PATH.exists():
        try:
            return json.loads(BUSINESS_STATE_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return default_state
    return default_state


def _save_business_state(state: dict[str, Any]) -> None:
    """Save persistent business state."""
    BUSINESS_STATE_PATH.write_text(
        json.dumps(state, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def append_autonomous_log(action_type: str, details: str, status: str = "completed") -> None:
    """Record an autonomous action event into the audit log."""
    logs = []
    if AUTONOMOUS_LOGS_PATH.exists():
        try:
            logs = json.loads(AUTONOMOUS_LOGS_PATH.read_text(encoding="utf-8"))
        except Exception:
            logs = []

    logs.append({
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "action": action_type,
        "details": details,
        "status": status,
    })

    # Keep last 100 entries
    if len(logs) > 100:
        logs = logs[-100:]

    AUTONOMOUS_LOGS_PATH.write_text(
        json.dumps(logs, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


# ── Tool Definitions ──────────────────────────────────────────

@register_tool(
    name="get_business_state",
    description="Retrieve the current business metrics, active objectives, leads in pipeline, and campaigns.",
    parameters={},
)
def get_business_state() -> str:
    state = _load_business_state()
    goals = "\n".join(f"- [{g.get('status')}] {g.get('title')} (Target: {g.get('target', 'N/A')})" for g in state.get("primary_goals", []))
    leads_count = len(state.get("leads_pipeline", []))
    metrics = state.get("revenue_metrics", {})
    return (
        f"📊 **BUSINESS INTELLIGENCE OVERVIEW**\n"
        f"• Target Monthly: {metrics.get('monthly_target')} | Pipeline Value: {metrics.get('pipeline_value')}\n"
        f"• Leads in Pipeline: {leads_count}\n"
        f"• Active Goals:\n{goals or 'None'}\n"
        f"• Last Autonomous Audit: {state.get('last_autonomous_check', 'Never')}"
    )


@register_tool(
    name="add_business_goal",
    description="Add a new strategic business objective or KPI milestone.",
    parameters={
        "title": {
            "type": "str",
            "description": "Clear goal statement (e.g., 'Acquire 10 new commercial water filtration clients').",
            "required": True,
        },
        "target": {
            "type": "str",
            "description": "Target metric or outcome (e.g., '$3,000 MRR', '25 meetings booked').",
            "required": False,
        },
    },
)
def add_business_goal(title: str, target: str = "") -> str:
    state = _load_business_state()
    goal = {
        "id": f"g_{int(datetime.now().timestamp())}",
        "title": title.strip(),
        "target": target.strip(),
        "status": "in_progress",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    state.setdefault("primary_goals", []).append(goal)
    _save_business_state(state)
    append_autonomous_log("Add Business Goal", f"Objective logged: {title}")
    return f"Strategic goal registered: '{title}' (Target: {target or 'General milestone'})"


@register_tool(
    name="scan_lead_workspaces",
    description="Autonomously scan local project folders (like the Chennai water lead scraper) for extracted business leads and add them to the pipeline.",
    parameters={
        "workspace_path": {
            "type": "str",
            "description": "Optional directory path to scan. Defaults to the chennai water lead scraper workspace.",
            "required": False,
        },
    },
)
def scan_lead_workspaces(workspace_path: str = "") -> str:
    target_path = Path(workspace_path) if workspace_path else Path("d:/Projects/chennai_water_lead_scraper_javascript")
    if not target_path.exists():
        # Fallback to local workspace
        target_path = config.WORKSPACE_DIR

    discovered_files = []
    leads_found = 0

    # Look for json or csv files
    for root, _, files in os.walk(target_path):
        for f in files:
            if f.endswith((".json", ".csv")) and any(k in f.lower() for k in ["lead", "client", "contact", "water", "data"]):
                full_p = Path(root) / f
                discovered_files.append(str(full_p))

    state = _load_business_state()
    pipeline = state.setdefault("leads_pipeline", [])

    summary_note = f"Scanned {target_path}. Found {len(discovered_files)} lead/data files."
    append_autonomous_log("Lead Workspace Scan", summary_note)
    _save_business_state(state)

    return f"Pipeline Scan Complete: Found {len(discovered_files)} potential data files across {target_path.name}. Total active leads in store: {len(pipeline)}."


@register_tool(
    name="draft_business_proposal",
    description="Draft a professional, compelling high-converting business proposal or cold outreach email.",
    parameters={
        "client_name": {
            "type": "str",
            "description": "Name of the target lead or contact person.",
            "required": True,
        },
        "company": {
            "type": "str",
            "description": "Target company or organization name.",
            "required": True,
        },
        "service_offering": {
            "type": "str",
            "description": "What service or solution is being offered.",
            "required": True,
        },
    },
)
def draft_business_proposal(client_name: str, company: str, service_offering: str) -> str:
    subject = f"Partnership Proposal: Scaling {company}'s Operations with {service_offering}"
    body = (
        f"Hi {client_name},\n\n"
        f"I came across {company} and was impressed by your current trajectory. "
        f"We specialize in {service_offering}, helping companies streamline operations and drive immediate ROI.\n\n"
        f"Would you be open to a brief 10-minute introductory conversation this Thursday to explore potential synergies?\n\n"
        f"Best regards,\nExecutive Operations Team"
    )

    state = _load_business_state()
    campaigns = state.setdefault("outreach_campaigns", [])
    campaigns.append({
        "client": client_name,
        "company": company,
        "subject": subject,
        "body": body,
        "status": "drafted",
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    _save_business_state(state)
    append_autonomous_log("Draft Outreach", f"Created proposal for {client_name} at {company}")

    return f"Outreach drafted successfully for {client_name} ({company}). Subject: '{subject}'"
