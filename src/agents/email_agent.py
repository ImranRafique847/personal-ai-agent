"""
EmailAgent — intelligent email processing with intent classification,
follow-up detection, and contact memory.
"""

import logging
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional, Any

from src.bedrock_handler import ask_bedrock
from src.memory.vector_store import get_store
from src.memory.session_memory import get_session

logger = logging.getLogger(__name__)


class EmailAgent:
    """
    Wraps GmailHandler with intelligence:
    - Classifies email intent
    - Detects follow-up needs
    - Stores interactions in long-term memory
    - Generates contextual replies
    """

    INTENT_LABELS = [
        "interested",           # prospect showing interest
        "meeting_request",      # wants to schedule a meeting
        "pricing_request",      # asking about pricing/cost
        "follow_up_needed",     # no reply in 48h, needs follow-up
        "application",          # job application / submission
        "notification",         # automated notification, no action needed
        "newsletter",           # marketing/newsletter
        "action_required",      # requires your action
        "general",              # general conversation
    ]

    def __init__(self, gmail_handler):
        self.gmail   = gmail_handler
        self.store   = get_store()
        self.session = get_session()

    def classify_intent(self, email: Dict) -> Dict[str, Any]:
        """Classify the intent of an email using Claude.

        Returns:
            {intent, confidence, urgency, suggested_action}
        """
        subject = email.get("subject","")
        sender  = email.get("sender","")
        preview = (email.get("body") or email.get("preview",""))[:500]

        prompt = (
            f"Classify this email and return JSON only.\n\n"
            f"From: {sender}\nSubject: {subject}\nPreview: {preview}\n\n"
            f"Return this exact JSON:\n"
            f'{{"intent": "<one of: interested|meeting_request|pricing_request|follow_up_needed|application|notification|newsletter|action_required|general>", '
            f'"urgency": "<high|medium|low>", '
            f'"suggested_action": "<one sentence: what should the recipient do>", '
            f'"key_info": "<extracted key info: date, amount, name, etc. or empty string>"}}'
        )

        try:
            raw = ask_bedrock(prompt, max_tokens=200)
            import json, re
            m = re.search(r'\{.*\}', raw, re.DOTALL)
            if m:
                result = json.loads(m.group())
                return result
        except Exception as e:
            logger.error(f"Intent classification error: {e}")

        return {
            "intent": "general",
            "urgency": "low",
            "suggested_action": "Review this email",
            "key_info": ""
        }

    def classify_batch(self, emails: List[Dict]) -> List[Dict]:
        """Classify a list of emails. Returns emails with intent added."""
        results = []
        for email in emails:
            classification = self.classify_intent(email)
            results.append({**email, **classification})
        return results

    def detect_unreplied(self, hours: int = 48) -> List[Dict]:
        """Find sent emails that haven't received a reply in N hours."""
        try:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
            sent_emails = self.gmail.get_emails(query="in:sent", max_results=20)

            unreplied = []
            for email in sent_emails:
                try:
                    from email.utils import parsedate_to_datetime
                    sent_dt = parsedate_to_datetime(email["date"])
                    if sent_dt.tzinfo is None:
                        sent_dt = sent_dt.replace(tzinfo=timezone.utc)

                    if sent_dt < cutoff:
                        # Check if there's a reply in the thread
                        thread_query = f"subject:\"{email['subject'][:30]}\" in:inbox"
                        replies = self.gmail.get_emails(query=thread_query, max_results=3)
                        if not replies:
                            unreplied.append({
                                **email,
                                "hours_since_sent": int((datetime.now(timezone.utc) - sent_dt).total_seconds() / 3600),
                                "suggested_action": f"Follow up with {email.get('to_email','them')} — no reply in {hours}h"
                            })
                except Exception:
                    continue

            return unreplied
        except Exception as e:
            logger.error(f"detect_unreplied error: {e}")
            return []

    def generate_reply(self, email: Dict, instruction: str = "") -> str:
        """Generate a contextual professional reply to an email.

        Args:
            email: Email dict with sender, subject, body
            instruction: Optional instruction like "decline politely" or "ask for more details"

        Returns:
            Draft reply text
        """
        from src.config import YOUR_NAME

        body    = email.get("body","")[:2000]
        sender  = email.get("sender","")
        subject = email.get("subject","")

        # Check long-term memory for context about this contact
        contact_context = ""
        sender_email = email.get("sender_email","")
        if sender_email:
            memories = self.store.search(sender_email, top_k=3, filter_type="email_interaction")
            if memories:
                contact_context = f"\nPrevious interactions with {sender}:\n" + \
                    "\n".join(f"- {m.get('text','')[:100]}" for m in memories)

        instruction_text = f"\nInstruction: {instruction}" if instruction else ""

        prompt = (
            f"Write a professional email reply. Sign as {YOUR_NAME}.\n"
            f"Original email:\nFrom: {sender}\nSubject: {subject}\n\n{body}"
            f"{contact_context}"
            f"{instruction_text}\n\n"
            f"Write only the reply body, no subject line, no 'Subject:' prefix."
        )

        return ask_bedrock(prompt, max_tokens=500)

    def store_interaction(self, email: Dict, action_taken: str = ""):
        """Store email interaction in long-term memory."""
        try:
            text = (
                f"Email from {email.get('sender','')} <{email.get('sender_email','')}> "
                f"Subject: {email.get('subject','')} "
                f"Date: {email.get('date','')[:20]} "
                f"Action: {action_taken}"
            )
            self.store.add(text, {
                "type": "email_interaction",
                "sender": email.get("sender",""),
                "sender_email": email.get("sender_email",""),
                "subject": email.get("subject",""),
                "date": email.get("date",""),
                "action": action_taken,
            })
        except Exception as e:
            logger.error(f"store_interaction error: {e}")

    def get_contact_history(self, email_address: str) -> List[Dict]:
        """Get all past interactions with a contact from long-term memory."""
        return self.store.search(email_address, top_k=10, filter_type="email_interaction")

    def summarize_thread(self, emails: List[Dict]) -> str:
        """Summarize an email thread."""
        if not emails:
            return "No emails to summarize."

        thread_text = "\n\n".join([
            f"From: {e.get('sender','')} ({e.get('date','')[:20]})\n{(e.get('body') or '')[:500]}"
            for e in emails
        ])

        prompt = (
            f"Summarize this email thread in 3-5 bullet points. "
            f"Include: key decisions, action items, and current status.\n\n{thread_text}"
        )
        return ask_bedrock(prompt, max_tokens=400)
