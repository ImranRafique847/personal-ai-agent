"""
DecisionAgent — analyzes context and suggests next best actions.
Evaluates risk level and determines if auto-execution is safe.
"""

import logging
import json
import re
from typing import List, Dict, Any, Optional

from src.bedrock_handler import ask_bedrock
from src.memory.vector_store import get_store

logger = logging.getLogger(__name__)


# Risk classification
RISK_LOW    = "low"     # auto-execute
RISK_MEDIUM = "medium"  # show to user, confirm
RISK_HIGH   = "high"    # require explicit approval

RISK_MAP = {
    "read_emails":              RISK_LOW,
    "get_email_body":           RISK_LOW,
    "search_drive_files":       RISK_LOW,
    "list_files_in_folder":     RISK_LOW,
    "list_upcoming_events":     RISK_LOW,
    "read_drive_file":          RISK_LOW,
    "classify_email_intent":    RISK_LOW,
    "detect_unreplied_emails":  RISK_LOW,
    "memory_search":            RISK_LOW,
    "create_calendar_event":    RISK_MEDIUM,
    "upload_file_to_drive":     RISK_MEDIUM,
    "create_drive_folder":      RISK_MEDIUM,
    "mark_emails_read":         RISK_MEDIUM,
    "move_emails_to_label":     RISK_MEDIUM,
    "memory_store":             RISK_MEDIUM,
    "send_email":               RISK_HIGH,
    "reply_to_email":           RISK_HIGH,
    "delete_emails":            RISK_HIGH,
    "delete_drive_file":        RISK_HIGH,
    "delete_calendar_event":    RISK_HIGH,
}


class DecisionAgent:
    """Evaluates actions and suggests next best steps."""

    def __init__(self):
        self.store = get_store()

    def get_risk_level(self, tool_name: str) -> str:
        """Get risk level for a tool call."""
        return RISK_MAP.get(tool_name, RISK_MEDIUM)

    def should_auto_execute(self, tool_name: str) -> bool:
        """Determine if a tool can be auto-executed without confirmation."""
        return self.get_risk_level(tool_name) == RISK_LOW

    def suggest_next_actions(self, context: Dict) -> List[Dict]:
        """Suggest next best actions based on current context.

        Args:
            context: Dict with emails, events, files, recent_action

        Returns:
            List of suggested actions with priority and reason
        """
        emails        = context.get("emails", [])
        recent_action = context.get("recent_action", "")
        events        = context.get("events", [])

        suggestions = []

        # Check for unreplied emails
        action_required = [e for e in emails if e.get("intent") == "action_required"]
        if action_required:
            suggestions.append({
                "priority": "high",
                "action": "reply",
                "description": f"Reply to {len(action_required)} email(s) requiring action",
                "emails": [e.get("subject","") for e in action_required[:3]],
            })

        # Check for meeting requests
        meeting_requests = [e for e in emails if e.get("intent") == "meeting_request"]
        if meeting_requests:
            suggestions.append({
                "priority": "high",
                "action": "schedule_meeting",
                "description": f"Schedule meeting requested by {meeting_requests[0].get('sender','')}",
                "email_id": meeting_requests[0].get("id",""),
            })

        # Check for upcoming events needing prep
        from datetime import datetime, timedelta
        now = datetime.now()
        for event in events[:3]:
            start = event.get("start","")
            if start and "T" in start:
                try:
                    event_dt = datetime.fromisoformat(start.replace("Z","+00:00"))
                    hours_until = (event_dt - now).total_seconds() / 3600
                    if 0 < hours_until < 24:
                        suggestions.append({
                            "priority": "medium",
                            "action": "prepare_briefing",
                            "description": f"Prepare for '{event.get('title','')}' in {int(hours_until)}h",
                            "event": event.get("title",""),
                        })
                except Exception:
                    pass

        return suggestions[:5]  # top 5 suggestions

    def evaluate_email_response(self, email: Dict, draft_reply: str) -> Dict:
        """Evaluate a draft reply before sending.

        Returns:
            {approved: bool, issues: list, improved_draft: str}
        """
        prompt = (
            f"Review this email reply for professionalism and appropriateness.\n\n"
            f"Original email subject: {email.get('subject','')}\n"
            f"From: {email.get('sender','')}\n\n"
            f"Draft reply:\n{draft_reply}\n\n"
            f"Return JSON: {{\"approved\": true/false, \"issues\": [\"issue1\"], \"score\": 1-10}}"
        )

        try:
            raw = ask_bedrock(prompt, max_tokens=200)
            m = re.search(r'\{.*\}', raw, re.DOTALL)
            if m:
                return json.loads(m.group())
        except Exception as e:
            logger.error(f"evaluate_email_response error: {e}")

        return {"approved": True, "issues": [], "score": 7}

    def classify_action_risk(self, action: str, params: Dict) -> Dict:
        """Classify the risk of a specific action with its parameters.

        Returns:
            {risk: low/medium/high, reason: str, requires_confirmation: bool}
        """
        tool = action
        base_risk = self.get_risk_level(tool)

        # Escalate risk based on params
        if tool == "delete_emails":
            count = params.get("max_results", 0)
            if count > 20:
                return {
                    "risk": RISK_HIGH,
                    "reason": f"Deleting {count}+ emails is irreversible",
                    "requires_confirmation": True
                }

        if tool == "send_email":
            to = params.get("to","")
            if not to or "undefined" in to.lower():
                return {
                    "risk": RISK_HIGH,
                    "reason": "Recipient email address is missing or invalid",
                    "requires_confirmation": True
                }

        return {
            "risk": base_risk,
            "reason": f"Standard {base_risk}-risk operation",
            "requires_confirmation": base_risk in (RISK_MEDIUM, RISK_HIGH)
        }
