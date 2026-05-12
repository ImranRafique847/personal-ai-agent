"""
PlannerAgent — breaks complex multi-step user requests into
an ordered list of tool calls, then executes them in sequence.

Example:
  Input: "Find emails from Amal about admission, save attachments to Drive, 
          and create a calendar reminder for the deadline"
  
  Plan:
    1. read_emails(query="Amal admission")
    2. save_attachments_to_drive(email_ids=[...], folder_name="Amal")
    3. get_email_body(email_id=...) → extract deadline
    4. create_calendar_event(title="Amal Deadline", date_time=...)
"""

import json
import logging
import re
from typing import List, Dict, Any, Optional

from src.bedrock_handler import ask_bedrock

logger = logging.getLogger(__name__)


PLANNER_SYSTEM = """You are a task planner for a personal AI assistant that controls Gmail, Google Drive, and Google Calendar.

Given a user request, break it into an ordered list of steps. Each step calls one tool.

Available tools:
- read_emails(query, max_results)
- get_email_body(email_id)
- send_email(to, subject, body)
- reply_to_email(email_id, reply_text)
- save_attachments_to_drive(email_ids, folder_name)
- search_drive_files(keyword)
- list_files_in_folder(folder_name)
- read_drive_file(file_id, summarize)
- create_calendar_event(title, date_time, description, reminder_minutes)
- list_upcoming_events(days)
- classify_email_intent(email_id)
- detect_unreplied_emails(hours)
- generate_reply(email_id, instruction)
- memory_search(query)
- memory_store(text, type)

Return a JSON array of steps:
[
  {"step": 1, "tool": "tool_name", "params": {}, "reason": "why this step"},
  {"step": 2, "tool": "tool_name", "params": {}, "reason": "why this step", "depends_on": 1}
]

Use "depends_on" when a step needs results from a previous step.
For dependent params, use placeholders like "{{step_1_result}}" — the orchestrator will fill them.
Return ONLY the JSON array, no other text."""


class PlannerAgent:
    """Decomposes complex requests into executable step plans."""

    def plan(self, user_request: str, context: str = "") -> List[Dict]:
        """Generate an execution plan for a user request.

        Args:
            user_request: Natural language request
            context: Current session context (emails in memory, etc.)

        Returns:
            List of step dicts with tool, params, reason
        """
        prompt = f"{PLANNER_SYSTEM}\n\nContext:\n{context}\n\nUser request: {user_request}\n\nReturn JSON array only:"

        try:
            raw = ask_bedrock(prompt, max_tokens=800)
            raw = raw.strip()

            # Extract JSON array
            m = re.search(r'\[.*\]', raw, re.DOTALL)
            if m:
                steps = json.loads(m.group())
                logger.info(f"Plan generated: {len(steps)} steps")
                return steps
        except Exception as e:
            logger.error(f"PlannerAgent.plan error: {e}")

        # Fallback — single step
        return [{"step": 1, "tool": "read_emails", "params": {"query": user_request}, "reason": "Direct search"}]

    def is_complex(self, user_request: str) -> bool:
        """Only trigger multi-agent planning for genuinely cross-service requests
        with explicit chaining language. Single-service requests always use normal flow."""
        request_lower = user_request.lower()

        # These always go through normal flow — never orchestrate
        single_service_patterns = [
            "show", "read", "body", "write", "draft", "compose", "generate reply",
            "reply", "send", "summarize", "classify", "mark", "move", "upload",
            "create event", "list events", "delete event", "search", "find"
        ]
        # If it's a single clear action, skip orchestrator
        word_count = len(request_lower.split())
        if word_count <= 8:
            return False

        # Explicit multi-step chaining words required
        chaining_words = [
            "and then save", "and then upload", "and then create",
            "after that", "then add to", "then set calendar",
            "save to drive and", "upload to drive and",
            "and create a calendar", "and schedule a meeting"
        ]
        has_chaining = any(w in request_lower for w in chaining_words)
        if not has_chaining:
            return False

        # Must span at least 2 different services
        services = sum([
            any(w in request_lower for w in ["email", "gmail", "inbox", "sent"]),
            any(w in request_lower for w in ["drive", "file", "folder", "upload"]),
            any(w in request_lower for w in ["calendar", "event", "meeting", "schedule"]),
        ])

        return services >= 2

    def explain_plan(self, steps: List[Dict]) -> str:
        """Generate a human-readable explanation of the plan."""
        if not steps:
            return "No steps planned."
        lines = ["Here's my plan:"]
        for step in steps:
            lines.append(f"  {step['step']}. {step.get('reason', step['tool'])}")
        return "\n".join(lines)
