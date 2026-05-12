"""
Short-term session memory — tracks current conversation context,
recent actions, and temporary state within a single session.
"""

from datetime import datetime
from typing import List, Dict, Any, Optional


class SessionMemory:
    """In-memory session state for a single conversation."""

    def __init__(self):
        self.emails:       List[Dict] = []   # fetched emails this session
        self.events:       List[Dict] = []   # fetched calendar events
        self.files:        List[Dict] = []   # fetched drive files
        self.last_upload:  Optional[Dict] = None
        self.history:      List[Dict] = []   # conversation turns
        self.actions_taken: List[Dict] = []  # log of actions this session
        self.contacts_seen: Dict[str, Dict] = {}  # email → contact info
        self.started_at = datetime.now().isoformat()

    def add_turn(self, role: str, content: str):
        self.history.append({
            "role": role,
            "content": content,
            "time": datetime.now().strftime("%H:%M")
        })
        # Keep last 10 turns in short-term memory
        if len(self.history) > 20:
            self.history = self.history[-20:]

    def log_action(self, action_type: str, details: Dict):
        self.actions_taken.append({
            "type": action_type,
            "details": details,
            "time": datetime.now().isoformat()
        })

    def update_emails(self, emails: List[Dict]):
        self.emails = emails
        # Track contacts seen
        for e in emails:
            email_addr = e.get("sender_email","")
            if email_addr and email_addr not in self.contacts_seen:
                self.contacts_seen[email_addr] = {
                    "name": e.get("sender",""),
                    "email": email_addr,
                    "first_seen": datetime.now().isoformat(),
                    "interaction_count": 0
                }
            if email_addr in self.contacts_seen:
                self.contacts_seen[email_addr]["interaction_count"] += 1

    def get_recent_history(self, turns: int = 6) -> List[Dict]:
        return self.history[-turns:]

    def clear(self):
        self.emails.clear()
        self.events.clear()
        self.files.clear()
        self.last_upload = None
        self.history.clear()
        self.actions_taken.clear()
        self.contacts_seen.clear()


# Global session instance (one per server process)
_session = SessionMemory()


def get_session() -> SessionMemory:
    return _session
