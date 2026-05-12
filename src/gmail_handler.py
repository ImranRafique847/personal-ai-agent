"""Gmail API handler — read, summarize, delete emails."""

import base64
import logging
from typing import Optional, List, Dict, Any

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import google.auth.transport.requests
import requests

logger = logging.getLogger(__name__)


def _build_gmail_service(credentials):
    """Build Gmail service using standard build — cache_discovery=False avoids warnings."""
    return build("gmail", "v1", credentials=credentials, cache_discovery=False)


class GmailHandler:
    """Handle Gmail API operations."""

    def __init__(self, credentials):
        self.service = _build_gmail_service(credentials)
        self.credentials = credentials

    def get_emails(self, query: str = "", max_results: int = 10) -> List[Dict[str, Any]]:
        """Fetch emails matching a query.

        Args:
            query: Gmail search query e.g. 'is:unread', 'after:2026/04/01'
            max_results: Max emails to return

        Returns:
            List of email dicts: id, sender, sender_email, subject, body, attachments
        """
        try:
            results = self.service.users().messages().list(
                userId="me", q=query, maxResults=max_results
            ).execute()

            messages = results.get("messages", [])
            if not messages:
                return []

            # Sequential fetch — avoids httplib2 SSL thread-sharing issues on Windows.
            # On AWS (Linux) this is also fine since Lambda handles one request at a time.
            emails = []
            for msg in messages:
                result = self._get_email_details(msg["id"])
                if result:
                    emails.append(result)

            logger.info(f"Fetched {len(emails)} emails")
            return emails

        except HttpError as e:
            logger.error(f"Gmail list error: {e}")
            return []

    def _get_email_details(self, message_id: str) -> Optional[Dict[str, Any]]:
        """Get full details of a single email."""
        try:
            message = self.service.users().messages().get(
                userId="me", id=message_id, format="full"
            ).execute()

            headers = message["payload"]["headers"]
            raw_sender = next((h["value"] for h in headers if h["name"] == "From"), "Unknown")
            subject = next((h["value"] for h in headers if h["name"] == "Subject"), "No Subject")
            date = next((h["value"] for h in headers if h["name"] == "Date"), "")
            to = next((h["value"] for h in headers if h["name"] == "To"), "")

            # Parse "Name <email>" format
            sender_name, sender_email = _parse_sender(raw_sender)
            to_name, to_email = _parse_sender(to) if to else ("", "")

            body = self._get_body(message["payload"])
            attachments = self._get_attachments(message["payload"])

            return {
                "id": message_id,
                "sender": sender_name,
                "sender_email": sender_email,
                "to": to_name,
                "to_email": to_email,
                "subject": subject,
                "date": date,
                "body": body,
                "attachments": attachments,
            }
        except HttpError as e:
            logger.error(f"Error fetching email {message_id}: {e}")
            return None

    def _get_body(self, payload: Dict) -> str:
        """Extract plain text body from email payload, stripping HTML."""
        text = ""

        # Try multipart first — prefer text/plain over text/html
        if "parts" in payload:
            # First pass: look for text/plain
            for part in payload["parts"]:
                if part.get("mimeType") == "text/plain":
                    data = part["body"].get("data", "")
                    if data:
                        text = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                        break
            # Second pass: fall back to text/html if no plain text found
            if not text:
                for part in payload["parts"]:
                    if part.get("mimeType") == "text/html":
                        data = part["body"].get("data", "")
                        if data:
                            html = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                            text = _strip_html(html)
                            break
            # Last resort: first part
            if not text:
                data = payload["parts"][0]["body"].get("data", "")
                if data:
                    raw = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                    text = _strip_html(raw)
            # If still empty, check nested parts
            if not text:
                for part in payload["parts"]:
                    if "parts" in part:
                        for subpart in part["parts"]:
                            if subpart.get("mimeType") == "text/plain":
                                data = subpart["body"].get("data","")
                                if data:
                                    text = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                                    break
        else:
            data = payload["body"].get("data", "")
            if data:
                raw = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                # Check if it looks like HTML
                if "<html" in raw.lower() or "<body" in raw.lower() or "<table" in raw.lower():
                    text = _strip_html(raw)
                else:
                    text = raw

        return text.strip()

    def _get_attachments(self, payload: Dict) -> List[Dict[str, str]]:
        """Extract attachment metadata from email payload."""
        attachments = []
        if "parts" in payload:
            for part in payload["parts"]:
                if part.get("filename"):
                    attachments.append({
                        "filename": part["filename"],
                        "mimeType": part.get("mimeType", ""),
                        "attachment_id": part["body"].get("attachmentId", ""),
                    })
        return attachments

    def delete_emails(self, query: str, max_results: int = 50) -> Dict[str, Any]:
        """Trash emails matching a query.

        Uses Gmail trash (recoverable) not permanent delete for safety.
        To permanently delete, replace trash() with delete().

        Args:
            query: Gmail search query e.g. 'before:2026/03/01', 'from:spam@example.com'
            max_results: Max emails to trash in one call

        Returns:
            Dict with count of trashed emails
        """
        try:
            results = self.service.users().messages().list(
                userId="me", q=query, maxResults=max_results
            ).execute()

            messages = results.get("messages", [])
            if not messages:
                return {"trashed": 0, "message": "No emails matched the query."}

            count = 0
            for msg in messages:
                try:
                    self.service.users().messages().trash(
                        userId="me", id=msg["id"]
                    ).execute()
                    count += 1
                except HttpError as e:
                    logger.warning(f"Could not trash message {msg['id']}: {e}")

            logger.info(f"Trashed {count} emails")
            return {"trashed": count, "message": f"Moved {count} emails to trash."}

        except HttpError as e:
            logger.error(f"Gmail delete error: {e}")
            return {"trashed": 0, "error": str(e)}

    def get_full_email(self, message_id: str) -> Optional[Dict[str, Any]]:
        """Get complete email details including full body — same as _get_email_details but public."""
        return self._get_email_details(message_id)

    def send_email(self, to: str, subject: str, body: str, sender_name: str = "") -> bool:
        """Send a new email with proper sender name.

        Args:
            to: Recipient email address
            subject: Email subject
            body: Plain text email body
            sender_name: Display name for sender

        Returns:
            True if sent successfully
        """
        from email.mime.text import MIMEText
        from email.utils import formataddr

        try:
            msg = MIMEText(body, "plain")
            msg["To"]      = to
            msg["Subject"] = subject
            # Set proper From with display name
            if sender_name:
                msg["From"] = formataddr((sender_name, "me"))
            else:
                msg["From"] = "me"

            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
            self.service.users().messages().send(
                userId="me",
                body={"raw": raw}
            ).execute()

            logger.info(f"Email sent to {to}")
            return True

        except HttpError as e:
            logger.error(f"Send email error: {e}")
            return False

    def reply_to_email(self, message_id: str, reply_body: str) -> bool:
        """Reply to an email by its ID.

        Args:
            message_id: Gmail message ID to reply to
            reply_body: Plain text reply content

        Returns:
            True if sent successfully
        """
        import email as email_lib
        from email.mime.text import MIMEText

        try:
            # Get original email to extract headers for reply
            original = self.service.users().messages().get(
                userId="me", id=message_id, format="metadata",
                metadataHeaders=["From", "Subject", "Message-ID", "To"]
            ).execute()

            headers = original.get("payload", {}).get("headers", [])
            from_addr  = next((h["value"] for h in headers if h["name"] == "From"), "")
            subject    = next((h["value"] for h in headers if h["name"] == "Subject"), "")
            message_id_header = next((h["value"] for h in headers if h["name"] == "Message-ID"), "")
            thread_id  = original.get("threadId", "")

            # Build reply subject
            reply_subject = subject if subject.startswith("Re:") else f"Re: {subject}"

            # Build MIME message
            msg = MIMEText(reply_body, "plain")
            msg["To"] = from_addr
            msg["Subject"] = reply_subject
            if message_id_header:
                msg["In-Reply-To"] = message_id_header
                msg["References"] = message_id_header

            # Encode and send
            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
            self.service.users().messages().send(
                userId="me",
                body={"raw": raw, "threadId": thread_id}
            ).execute()

            logger.info(f"Reply sent to {from_addr}")
            return True

        except HttpError as e:
            logger.error(f"Reply error: {e}")
            return False

    def get_attachment_data(self, message_id: str, attachment_id: str) -> Optional[bytes]:
        """Download attachment bytes."""
        try:
            att = self.service.users().messages().attachments().get(
                userId="me", messageId=message_id, id=attachment_id
            ).execute()
            data = att.get("data", "")
            return base64.urlsafe_b64decode(data) if data else None
        except HttpError as e:
            logger.error(f"Error downloading attachment: {e}")
            return None

    def get_email_ids(self, query: str = "", max_results: int = 100) -> List[str]:
        """Fetch only email IDs matching a query — lightweight, no body fetch.

        Uses pagination to fetch up to 500 emails for semantic search.
        """
        try:
            all_ids = []
            page_token = None
            remaining = min(max_results, 500)

            while remaining > 0:
                batch = min(remaining, 100)
                kwargs = {"userId": "me", "q": query, "maxResults": batch}
                if page_token:
                    kwargs["pageToken"] = page_token

                results = self.service.users().messages().list(**kwargs).execute()
                messages = results.get("messages", [])
                all_ids.extend([m["id"] for m in messages])
                remaining -= len(messages)

                page_token = results.get("nextPageToken")
                if not page_token or not messages:
                    break

            return all_ids
        except HttpError as e:
            logger.error(f"Gmail list error: {e}")
            return []

    def get_email_snippet(self, message_id: str) -> Optional[Dict[str, Any]]:
        """Fetch email with snippet only — faster than full format for semantic filtering."""
        try:
            message = self.service.users().messages().get(
                userId="me", id=message_id, format="metadata",
                metadataHeaders=["From", "To", "Subject", "Date"]
            ).execute()

            headers = message.get("payload", {}).get("headers", [])
            raw_sender = next((h["value"] for h in headers if h["name"] == "From"), "Unknown")
            subject    = next((h["value"] for h in headers if h["name"] == "Subject"), "No Subject")
            date       = next((h["value"] for h in headers if h["name"] == "Date"), "")
            to         = next((h["value"] for h in headers if h["name"] == "To"), "")
            sender_name, sender_email = _parse_sender(raw_sender)
            to_name, to_email = _parse_sender(to) if to else ("", "")

            return {
                "id": message_id,
                "sender": sender_name,
                "sender_email": sender_email,
                "to": to_name,
                "to_email": to_email,
                "subject": subject,
                "date": date,
                "snippet": message.get("snippet", ""),
            }
        except HttpError as e:
            logger.error(f"Error fetching snippet for {message_id}: {e}")
            return None

    def trash_by_ids(self, message_ids: List[str]) -> int:
        """Trash a list of emails by their IDs. Returns count trashed."""
        count = 0
        for mid in message_ids:
            try:
                self.service.users().messages().trash(userId="me", id=mid).execute()
                count += 1
            except HttpError as e:
                logger.warning(f"Could not trash {mid}: {e}")
        return count


def _parse_sender(raw: str):
    """Parse 'Name <email@example.com>' into (name, email).
    Falls back to email address as name if no display name present."""
    if not raw or not raw.strip():
        return "Unknown", ""
    if "<" in raw and ">" in raw:
        name  = raw[:raw.index("<")].strip().strip('"').strip()
        email = raw[raw.index("<") + 1: raw.index(">")].strip()
        # If no display name, use the part before @ as name
        if not name and email:
            name = email.split("@")[0]
        return name or email, email
    # No angle brackets — the whole thing is the email
    raw = raw.strip()
    name = raw.split("@")[0] if "@" in raw else raw
    return name, raw



def _strip_html(html: str) -> str:
    """Strip HTML tags and return clean plain text."""
    import re
    # Remove script, style, head tags with content
    html = re.sub(r'<(script|style|head)[^>]*>.*?</(script|style|head)>', '', html, flags=re.DOTALL | re.IGNORECASE)
    # Remove HTML tags
    html = re.sub(r'<[^>]+>', ' ', html)
    # Decode common HTML entities
    html = (html.replace('&nbsp;', ' ').replace('&lt;', '<').replace('&gt;', '>')
                .replace('&amp;', '&').replace('&quot;', '"').replace('&#39;', "'")
                .replace('&zwnj;', '').replace('&zwj;', ''))
    # Remove "undefined" artifacts (from JS template literals in HTML emails)
    html = re.sub(r'\bundefined\b', '', html)
    # Remove leftover bracket artifacts like [[, ]], <<, >>
    html = re.sub(r'[\[\]{}<>]{2,}', '', html)
    # Remove lines that are only CSS/style content
    html = re.sub(r'\{[^}]{0,200}\}', '', html)
    # Clean up whitespace
    html = re.sub(r'[ \t]+', ' ', html)
    html = re.sub(r'\n{3,}', '\n\n', html)
    return html.strip()

    def mark_emails(self, message_ids: List[str], mark_as: str) -> Dict[str, Any]:
        """Mark emails as read or unread.

        Args:
            message_ids: List of Gmail message IDs
            mark_as: 'read' or 'unread'

        Returns:
            Count of modified emails
        """
        try:
            add_labels    = ["UNREAD"] if mark_as == "unread" else []
            remove_labels = ["UNREAD"] if mark_as == "read"   else []
            count = 0
            for mid in message_ids:
                try:
                    self.service.users().messages().modify(
                        userId="me", id=mid,
                        body={"addLabelIds": add_labels, "removeLabelIds": remove_labels}
                    ).execute()
                    count += 1
                except HttpError as e:
                    logger.warning(f"Could not mark {mid}: {e}")
            return {"modified": count, "message": f"Marked {count} email(s) as {mark_as}."}
        except HttpError as e:
            logger.error(f"Mark emails error: {e}")
            return {"modified": 0, "error": str(e)}

    def list_labels(self) -> List[Dict[str, str]]:
        """List all Gmail labels/folders."""
        try:
            result = self.service.users().labels().list(userId="me").execute()
            labels = result.get("labels", [])
            return [{"id": l["id"], "name": l["name"]} for l in labels]
        except HttpError as e:
            logger.error(f"List labels error: {e}")
            return []

    def move_emails(self, message_ids: List[str], label_name: str) -> Dict[str, Any]:
        """Move emails to a Gmail label/folder.

        Args:
            message_ids: List of Gmail message IDs
            label_name: Label name e.g. 'Work', 'Personal', 'INBOX', 'SPAM'

        Returns:
            Count of moved emails
        """
        try:
            # Find label ID by name
            labels = self.list_labels()
            label = next((l for l in labels if l["name"].lower() == label_name.lower()), None)
            if not label:
                return {"modified": 0, "error": f"Label '{label_name}' not found. Available labels: {[l['name'] for l in labels[:10]]}"}

            count = 0
            for mid in message_ids:
                try:
                    self.service.users().messages().modify(
                        userId="me", id=mid,
                        body={"addLabelIds": [label["id"]]}
                    ).execute()
                    count += 1
                except HttpError as e:
                    logger.warning(f"Could not move {mid}: {e}")
            return {"modified": count, "message": f"Moved {count} email(s) to '{label_name}'."}
        except HttpError as e:
            logger.error(f"Move emails error: {e}")
            return {"modified": 0, "error": str(e)}
