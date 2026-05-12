"""
MemoryAgent — manages both short-term session memory and
long-term vector memory. Provides context enrichment for
other agents.
"""

import logging
from datetime import datetime
from typing import List, Dict, Optional, Any

from src.memory.vector_store import get_store
from src.memory.session_memory import get_session
from src.bedrock_handler import ask_bedrock

logger = logging.getLogger(__name__)


class MemoryAgent:
    """Manages memory storage and retrieval across sessions."""

    def __init__(self):
        self.store   = get_store()
        self.session = get_session()

    # ── Storage ───────────────────────────────────────────────────────────────

    def remember_email(self, email: Dict, action: str = "read"):
        """Store an email interaction in long-term memory."""
        text = (
            f"Email interaction: {action}\n"
            f"From: {email.get('sender','')} <{email.get('sender_email','')}>\n"
            f"Subject: {email.get('subject','')}\n"
            f"Date: {email.get('date','')[:20]}\n"
            f"Preview: {(email.get('body') or email.get('preview',''))[:200]}"
        )
        self.store.add(text, {
            "type": "email_interaction",
            "sender": email.get("sender",""),
            "sender_email": email.get("sender_email",""),
            "subject": email.get("subject",""),
            "action": action,
            "date": email.get("date",""),
        })

    def remember_contact(self, name: str, email: str, notes: str = ""):
        """Store contact information."""
        text = f"Contact: {name} <{email}> — {notes}"
        self.store.add(text, {
            "type": "contact",
            "name": name,
            "email": email,
            "notes": notes,
        })

    def remember_decision(self, decision: str, context: str = ""):
        """Store a decision or action taken."""
        text = f"Decision: {decision}\nContext: {context}"
        self.store.add(text, {
            "type": "decision",
            "decision": decision,
            "context": context,
        })

    def remember_preference(self, preference: str):
        """Store a user preference."""
        text = f"User preference: {preference}"
        self.store.add(text, {
            "type": "preference",
            "preference": preference,
        })

    # ── Retrieval ─────────────────────────────────────────────────────────────

    def recall(self, query: str, top_k: int = 5, memory_type: str = "") -> List[Dict]:
        """Search long-term memory for relevant context."""
        return self.store.search(query, top_k=top_k, filter_type=memory_type)

    def get_contact_context(self, email_address: str) -> str:
        """Get all known context about a contact."""
        memories = self.store.search(email_address, top_k=5)
        if not memories:
            return ""
        lines = [f"Known context about {email_address}:"]
        for m in memories:
            lines.append(f"  - [{m.get('type','')}] {m.get('text','')[:100]}")
        return "\n".join(lines)

    def get_preferences(self) -> List[str]:
        """Get stored user preferences."""
        prefs = self.store.get_by_type("preference", limit=20)
        return [p.get("preference","") for p in prefs]

    def get_recent_decisions(self, limit: int = 10) -> List[Dict]:
        """Get recent decisions from memory."""
        return self.store.get_by_type("decision", limit=limit)

    # ── Context Building ──────────────────────────────────────────────────────

    def build_context_for_email(self, email: Dict) -> str:
        """Build rich context for responding to an email."""
        sender_email = email.get("sender_email","")
        subject      = email.get("subject","")

        context_parts = []

        # Contact history
        contact_ctx = self.get_contact_context(sender_email)
        if contact_ctx:
            context_parts.append(contact_ctx)

        # Similar past emails
        similar = self.recall(subject, top_k=3, memory_type="email_interaction")
        if similar:
            context_parts.append("Similar past emails:")
            for s in similar:
                context_parts.append(f"  - {s.get('text','')[:100]}")

        # User preferences
        prefs = self.get_preferences()
        if prefs:
            context_parts.append(f"User preferences: {'; '.join(prefs[:3])}")

        return "\n".join(context_parts) if context_parts else ""

    def summarize_memory(self) -> str:
        """Generate a summary of what's in long-term memory."""
        total = self.store.count()
        if total == 0:
            return "Long-term memory is empty."

        contacts   = len(self.store.get_by_type("contact"))
        emails     = len(self.store.get_by_type("email_interaction"))
        decisions  = len(self.store.get_by_type("decision"))
        prefs      = len(self.store.get_by_type("preference"))

        return (
            f"Long-term memory: {total} total entries\n"
            f"  - {contacts} contacts\n"
            f"  - {emails} email interactions\n"
            f"  - {decisions} decisions\n"
            f"  - {prefs} preferences"
        )

    # ── Learning ──────────────────────────────────────────────────────────────

    def learn_from_conversation(self, history: List[Dict]):
        """Extract and store learnings from a conversation."""
        if len(history) < 2:
            return

        # Build conversation text
        conv = "\n".join([
            f"{m['role'].upper()}: {m['content'][:200]}"
            for m in history[-6:]
        ])

        prompt = (
            f"Extract key facts to remember from this conversation. "
            f"Return a JSON array of strings, each a fact to remember. "
            f"Focus on: user preferences, contact info, decisions made, important dates. "
            f"Return [] if nothing worth remembering.\n\n{conv}"
        )

        try:
            import json, re
            raw = ask_bedrock(prompt, max_tokens=300)
            m = re.search(r'\[.*\]', raw, re.DOTALL)
            if m:
                facts = json.loads(m.group())
                for fact in facts[:5]:  # max 5 facts per conversation
                    if isinstance(fact, str) and len(fact) > 10:
                        self.remember_preference(fact)
                        logger.info(f"Learned: {fact[:60]}")
        except Exception as e:
            logger.error(f"learn_from_conversation error: {e}")
