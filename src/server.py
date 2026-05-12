"""Personal AI Agent — MCP Server.

Tools exposed:
  Gmail:    read_emails, delete_emails
  Drive:    search_drive_files, upload_file_to_drive, delete_drive_file,
            get_last_drive_file
  Calendar: create_calendar_event, list_upcoming_events, delete_calendar_event
  Agent:    initialize_agent (re-auth / health check)
"""

import logging
from mcp.server.fastmcp import FastMCP

from src.config import SERVER_NAME, SERVER_HOST, SERVER_PORT, LOG_LEVEL, DRIVE_RESUME_FOLDER_ID
from src.auth import get_credentials
from src.gmail_handler import GmailHandler
from src.drive_handler import DriveHandler
from src.calendar_handler import CalendarHandler
import src.bedrock_handler as bedrock

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

mcp = FastMCP(
    SERVER_NAME,
    instructions=(
        "Personal AI Agent. Manages Gmail, Google Drive, and Google Calendar. "
        "Use natural language — the agent maps your request to the right tool."
    ),
    json_response=True,
    host=SERVER_HOST,
    port=SERVER_PORT,
)

# Handlers — initialized once at startup, reused for every request (no per-request auth overhead)
_gmail: GmailHandler = None
_drive: DriveHandler = None
_calendar: CalendarHandler = None


def _ensure_initialized():
    """Auto-initialize handlers if not already done. Re-initializes on connection errors."""
    global _gmail, _drive, _calendar
    if _gmail is None:
        creds = get_credentials()
        _gmail = GmailHandler(creds)
        _drive = DriveHandler(creds)
        _calendar = CalendarHandler(creds)
        logger.info("Handlers initialized")


def _reset_handlers():
    """Reset all handlers to force re-initialization on next call."""
    global _gmail, _drive, _calendar
    _gmail = _drive = _calendar = None


# ─── Gmail Tools ──────────────────────────────────────────────────────────────

@mcp.tool()
async def read_emails_by_hours(hours: int = 24, max_results: int = 50, summarize: bool = False) -> dict:
    """Read emails received in the last N hours.

    Use this when user says 'last hour', 'last 12 hours', 'last 6 hours' etc.
    Gmail API doesn't support time filtering, so this fetches recent emails
    and filters by timestamp in Python.

    Args:
        hours: Number of hours to look back (default 24)
        max_results: Max emails to return
        summarize: If True, returns AI summary

    Returns:
        Emails received within the last N hours
    """
    try:
        _ensure_initialized()
        from datetime import datetime, timedelta, timezone

        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

        # Fetch more than needed since we'll filter by time
        emails = _gmail.get_emails(query="", max_results=min(max_results * 3, 100))

        # Filter by time
        filtered = []
        for e in emails:
            try:
                from email.utils import parsedate_to_datetime
                email_dt = parsedate_to_datetime(e["date"])
                if email_dt.tzinfo is None:
                    email_dt = email_dt.replace(tzinfo=timezone.utc)
                if email_dt >= cutoff:
                    filtered.append(e)
            except Exception:
                continue

        if not filtered:
            return {
                "success": True,
                "message": f"No emails received in the last {hours} hour(s).",
                "emails": []
            }

        email_list = [
            {
                "id": e["id"],
                "sender": e.get("sender", ""),
                "sender_email": e.get("sender_email", ""),
                "to": e.get("to", ""),
                "to_email": e.get("to_email", ""),
                "subject": e.get("subject", ""),
                "date": e.get("date", ""),
                "preview": (e.get("body") or "")[:200],
                "has_attachments": len(e.get("attachments", [])) > 0,
            }
            for e in filtered[:max_results]
        ]

        result = {"success": True, "count": len(email_list), "hours": hours, "emails": email_list}
        if summarize:
            result["summary"] = bedrock.summarize_emails(filtered[:max_results])
        return result

    except Exception as e:
        logger.error(f"read_emails_by_hours error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def mark_emails_read(query: str = "", email_ids: list = [], mark_as: str = "read") -> dict:
    """Mark emails as read or unread.

    Args:
        query: Gmail search query to find emails to mark (e.g. 'from:slack.com', 'is:unread')
        email_ids: List of specific email IDs to mark (from previous search results)
        mark_as: 'read' or 'unread'

    Returns:
        Count of emails marked
    """
    try:
        _ensure_initialized()
        ids = list(email_ids)
        if query and not ids:
            emails = _gmail.get_emails(query=query, max_results=50)
            ids = [e["id"] for e in emails]
        if not ids:
            return {"success": False, "error": "No emails found to mark."}
        result = _gmail.mark_emails(ids, mark_as)
        return {"success": True, **result}
    except Exception as e:
        logger.error(f"mark_emails_read error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def list_gmail_labels() -> dict:
    """List all Gmail labels and folders.

    Returns:
        List of all labels with their names
    """
    try:
        _ensure_initialized()
        labels = _gmail.list_labels()
        return {"success": True, "count": len(labels), "labels": labels}
    except Exception as e:
        logger.error(f"list_gmail_labels error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def move_emails_to_label(query: str = "", email_ids: list = [], label_name: str = "") -> dict:
    """Move emails to a Gmail label/folder.

    Args:
        query: Gmail search query to find emails to move
        email_ids: List of specific email IDs to move
        label_name: Name of the Gmail label to move emails to (e.g. 'Work', 'Personal')

    Returns:
        Count of emails moved
    """
    try:
        _ensure_initialized()
        if not label_name:
            return {"success": False, "error": "Please specify a label name to move emails to."}
        ids = list(email_ids)
        if query and not ids:
            emails = _gmail.get_emails(query=query, max_results=50)
            ids = [e["id"] for e in emails]
        if not ids:
            return {"success": False, "error": "No emails found to move."}
        result = _gmail.move_emails(ids, label_name)
        return {"success": True, **result}
    except Exception as e:
        logger.error(f"move_emails_to_label error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def classify_email_intent(email_id: str) -> dict:
    """Classify the intent of an email using AI.

    Returns intent (interested/meeting_request/pricing_request/action_required/notification/etc),
    urgency level, and suggested action.

    Args:
        email_id: Email ID to classify

    Returns:
        Intent classification with urgency and suggested action
    """
    try:
        _ensure_initialized()
        from src.agents.email_agent import EmailAgent
        agent = EmailAgent(_gmail)

        email = _gmail.get_full_email(email_id)
        if not email:
            return {"success": False, "error": "Email not found"}

        classification = agent.classify_intent(email)
        return {"success": True, **classification}
    except Exception as e:
        logger.error(f"classify_email_intent error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def detect_unreplied_emails(hours: int = 48) -> dict:
    """Find emails you sent that haven't received a reply.

    Useful for follow-up reminders in sales or professional communication.

    Args:
        hours: Check for unreplied emails older than this many hours (default 48)

    Returns:
        List of unreplied emails with suggested follow-up actions
    """
    try:
        _ensure_initialized()
        from src.agents.email_agent import EmailAgent
        agent = EmailAgent(_gmail)
        unreplied = agent.detect_unreplied(hours)
        return {
            "success": True,
            "count": len(unreplied),
            "unreplied": unreplied,
            "message": f"Found {len(unreplied)} unreplied email(s) older than {hours} hours."
        }
    except Exception as e:
        logger.error(f"detect_unreplied_emails error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def generate_contextual_reply(email_id: str, instruction: str = "", previous_draft: str = "") -> dict:
    """Generate or improve a professional contextual reply to an email.

    If previous_draft is provided, improves it based on instruction instead of starting fresh.
    This enables iterative refinement: user can say "make it shorter", "more formal", etc.

    Args:
        email_id: Email ID to reply to
        instruction: What to write or how to improve (e.g. 'decline politely', 'make shorter')
        previous_draft: Previous draft to improve (if user asked to refine)

    Returns:
        Draft reply text ready to review and send
    """
    try:
        _ensure_initialized()
        from src.config import YOUR_NAME

        email = _gmail.get_full_email(email_id)
        if not email:
            return {"success": False, "error": "Email not found"}

        sender_name  = email.get("sender","")
        sender_email = email.get("sender_email","")
        subject      = email.get("subject","")
        body         = (email.get("body") or "")[:2000]

        if previous_draft and instruction:
            # IMPROVE existing draft — don't start from scratch
            prompt = (
                f"Improve this email draft based on the instruction.\n\n"
                f"INSTRUCTION: {instruction}\n\n"
                f"ORIGINAL EMAIL:\nFrom: {sender_name} <{sender_email}>\n"
                f"Subject: {subject}\n\n{body}\n\n"
                f"CURRENT DRAFT TO IMPROVE:\n{previous_draft}\n\n"
                f"Return ONLY the improved draft body. Sign as {YOUR_NAME}. "
                f"Keep what's good, only change what the instruction asks."
            )
        else:
            # Generate fresh draft
            prompt = (
                f"Write a professional email reply. Sign as {YOUR_NAME}.\n\n"
                f"INSTRUCTION: {instruction if instruction else 'Write a professional reply'}\n\n"
                f"ORIGINAL EMAIL:\nFrom: {sender_name} <{sender_email}>\n"
                f"Subject: {subject}\n\n{body}\n\n"
                f"Write only the reply body. No subject line."
            )

        from src.bedrock_handler import ask_bedrock
        draft = ask_bedrock(prompt, max_tokens=600)

        return {
            "success": True,
            "draft": draft.strip(),
            "to": sender_email,
            "sender_name": sender_name,
            "subject": f"Re: {subject}",
            "message": "Draft ready. Type confirm to send, cancel to abort, or ask me to improve it."
        }
    except Exception as e:
        logger.error(f"generate_contextual_reply error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def memory_search(query: str, memory_type: str = "") -> dict:
    """Search long-term memory for relevant past interactions and context.

    Args:
        query: What to search for (contact name, topic, etc.)
        memory_type: Filter by type: email_interaction, contact, decision, preference

    Returns:
        Relevant memories from past sessions
    """
    try:
        from src.agents.memory_agent import MemoryAgent
        agent = MemoryAgent()
        memories = agent.recall(query, top_k=5, memory_type=memory_type)
        return {
            "success": True,
            "count": len(memories),
            "memories": [{"text": m.get("text",""), "type": m.get("type",""), "date": m.get("stored_at","")[:10]} for m in memories]
        }
    except Exception as e:
        logger.error(f"memory_search error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def memory_summary() -> dict:
    """Get a summary of what's stored in long-term memory.

    Returns:
        Count of stored contacts, interactions, decisions, and preferences
    """
    try:
        from src.agents.memory_agent import MemoryAgent
        agent = MemoryAgent()
        summary = agent.summarize_memory()
        return {"success": True, "summary": summary}
    except Exception as e:
        logger.error(f"memory_summary error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def read_emails(query: str = "", max_results: int = 10, summarize: bool = False) -> dict:
    """Read emails from Gmail and optionally summarize them with AI.

    Args:
        query: Gmail search query. Examples:
               'is:unread', 'after:2026/04/27', 'from:boss@company.com',
               'has:attachment', 'subject:invoice', 'in:sent'
               Leave empty for recent inbox emails.
        max_results: Number of emails to fetch (max 50)
        summarize: If True, uses AI to produce a concise summary.
                   Default False — returns raw email list.

    Returns:
        Email list always included. Summary added if summarize=True.
    """
    try:
        _ensure_initialized()
        emails = _gmail.get_emails(query=query, max_results=min(max_results, 50))

        # Retry once with fresh connection if empty (handles SSL drop)
        if not emails and not query:
            logger.warning("Empty result — retrying with fresh connection")
            _reset_handlers()
            _ensure_initialized()
            emails = _gmail.get_emails(query=query, max_results=min(max_results, 50))

        # Smart fallback: if no results, try progressively shorter queries
        if not emails and query and len(query.split()) > 1:
            words = query.split()
            # Try pairs of meaningful words first, then single words
            attempts = []
            # Try first two words
            if len(words) >= 2:
                attempts.append(" ".join(words[:2]))
            # Try first word only
            attempts.append(words[0])
            # Try last meaningful word (skip common words)
            skip = {"from", "the", "in", "on", "at", "to", "a", "an", "and", "or", "last", "year", "month", "week", "today"}
            meaningful = [w for w in words if w.lower() not in skip and len(w) > 3]
            if meaningful and meaningful[0] not in attempts:
                attempts.append(meaningful[0])

            for attempt in attempts:
                if attempt == query:
                    continue
                fallback = _gmail.get_emails(query=attempt, max_results=min(max_results, 50))
                if fallback:
                    emails = fallback
                    logger.info(f"Fallback '{attempt}' found {len(emails)} results")
                    break

        if not emails:
            return {"success": True, "message": "No emails found matching your query.", "emails": []}

        import re as _re
        email_list = [
            {
                "id": e["id"],
                "sender": e.get("sender", ""),
                "sender_email": e.get("sender_email", ""),
                "to": e.get("to", ""),
                "to_email": e.get("to_email", ""),
                "subject": e.get("subject", ""),
                "date": e.get("date", ""),
                "preview": _re.sub(r'\bundefined\b', '', (e.get("body") or "")[:300]).strip()[:200],
                "has_attachments": len(e.get("attachments", [])) > 0,
            }
            for e in emails
        ]

        result = {"success": True, "count": len(emails), "emails": email_list}

        if summarize:
            result["summary"] = bedrock.summarize_emails(emails)

        return result
    except Exception as e:
        logger.error(f"read_emails error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def delete_emails(query: str, max_results: int = 50) -> dict:
    """Move emails matching a query to Trash (recoverable).

    Args:
        query: Gmail search query to match emails for deletion. Examples:
               'before:2026/03/01'  → emails older than March 2026
               'from:newsletter@spam.com'
               'older_than:30d'     → emails older than 30 days
               'label:promotions before:2026/01/01'

    Returns:
        Count of emails moved to trash
    """
    try:
        _ensure_initialized()
        result = _gmail.delete_emails(query=query, max_results=min(max_results, 100))
        return {"success": True, **result}
    except Exception as e:
        logger.error(f"delete_emails error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def send_email(to: str, subject: str, body: str) -> dict:
    """Send a new email.

    Args:
        to: Recipient email address
        subject: Email subject line
        body: Email body text

    Returns:
        Success confirmation
    """
    try:
        _ensure_initialized()
        from src.config import YOUR_NAME
        # Validate recipient — never send to "undefined" or empty
        if not to or to.strip().lower() in ("undefined", "none", ""):
            return {"success": False, "error": "Cannot send email: recipient address is missing or invalid. Please provide a valid email address."}
        ok = _gmail.send_email(to=to, subject=subject, body=body, sender_name=YOUR_NAME)
        if ok:
            return {"success": True, "message": f"Email sent to {to}"}
        return {"success": False, "error": "Failed to send email."}
    except Exception as e:
        logger.error(f"send_email error: {e}")
        return {"success": False, "error": str(e)}


# ─── Drive Tools ──────────────────────────────────────────────────────────────

@mcp.tool()
async def create_drive_folder(folder_name: str, parent_folder_id: str = "") -> dict:
    """Create a new folder in Google Drive.

    Args:
        folder_name: Name of the folder to create
        parent_folder_id: Optional parent folder ID (leave empty for Drive root)

    Returns:
        Folder ID and link
    """
    try:
        _ensure_initialized()
        folder_id = _drive.create_folder(
            folder_name=folder_name,
            parent_id=parent_folder_id or None
        )
        if folder_id:
            # Get the folder link
            folder = _drive.service.files().get(
                fileId=folder_id,
                fields="id, name, webViewLink"
            ).execute()
            return {
                "success": True,
                "folder_id": folder_id,
                "folder_name": folder_name,
                "link": folder.get("webViewLink", ""),
                "message": f"Folder '{folder_name}' created in Drive."
            }
        return {"success": False, "error": "Failed to create folder."}
    except Exception as e:
        logger.error(f"create_drive_folder error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def save_attachments_to_drive(email_ids: list, folder_id: str = "", folder_name: str = "") -> dict:
    """Download attachments from emails and upload them to a Google Drive folder.

    Use this when user wants to save email attachments (like resumes, documents)
    to Google Drive. Can create a new folder or use an existing one.

    Args:
        email_ids: List of email IDs to extract attachments from
        folder_id: Existing Drive folder ID to upload to (leave empty to create new)
        folder_name: Name for new folder if folder_id is empty

    Returns:
        List of uploaded files with their Drive links
    """
    try:
        _ensure_initialized()

        # Find or create folder
        target_folder_id = folder_id
        created_folder_name = folder_name
        folder_link = ""

        if not target_folder_id and folder_name:
            # Try to find existing folder first
            existing = _drive.find_folder_by_name(folder_name)
            if existing:
                target_folder_id = existing["id"]
                folder_link = existing.get("webViewLink", "").split("?")[0]
                created_folder_name = existing.get("name", folder_name)
            else:
                # Create new folder
                target_folder_id = _drive.create_folder(folder_name=folder_name)
                if target_folder_id:
                    folder_info = _drive.service.files().get(
                        fileId=target_folder_id,
                        fields="webViewLink, name"
                    ).execute()
                    folder_link = folder_info.get("webViewLink", "").split("?")[0]
                    created_folder_name = folder_info.get("name", folder_name)

        # If we have folder_id but no link, fetch it
        if target_folder_id and not folder_link:
            try:
                folder_info = _drive.service.files().get(
                    fileId=target_folder_id,
                    fields="webViewLink, name"
                ).execute()
                folder_link = folder_info.get("webViewLink", "").split("?")[0]
                if not created_folder_name:
                    created_folder_name = folder_info.get("name", "")
            except Exception:
                pass

        uploaded = []
        skipped  = []

        for email_id in email_ids:
            email = _gmail.get_full_email(email_id)
            if not email:
                skipped.append({"email_id": email_id, "reason": "Email not found"})
                continue

            attachments = email.get("attachments", [])
            if not attachments:
                skipped.append({
                    "email_id": email_id,
                    "subject": email.get("subject",""),
                    "reason": "No attachments"
                })
                continue

            for att in attachments:
                att_id = att.get("attachment_id","")
                filename = att.get("filename","")
                mime_type = att.get("mimeType","application/octet-stream")

                if not att_id or not filename:
                    continue

                # Download attachment
                data = _gmail.get_attachment_data(email_id, att_id)
                if not data:
                    skipped.append({"filename": filename, "reason": "Download failed"})
                    continue

                # Upload to Drive
                file_id = _drive.upload_file(
                    file_data=data,
                    filename=filename,
                    folder_id=target_folder_id or None,
                    mime_type=mime_type
                )

                if file_id:
                    try:
                        file_info = _drive.service.files().get(
                            fileId=file_id,
                            fields="webViewLink, name"
                        ).execute()
                        # Use clean link without query params
                        raw_link = file_info.get("webViewLink","")
                        clean_link = raw_link.split("?")[0] if raw_link else f"https://drive.google.com/file/d/{file_id}/view"
                    except Exception:
                        clean_link = f"https://drive.google.com/file/d/{file_id}/view"
                    uploaded.append({
                        "filename": filename,
                        "file_id": file_id,
                        "link": clean_link,
                        "from_email": email.get("subject","")
                    })
                else:
                    skipped.append({"filename": filename, "reason": "Upload failed"})

        return {
            "success": True,
            "folder_name": created_folder_name,
            "folder_id": target_folder_id,
            "folder_link": folder_link,
            "uploaded_count": len(uploaded),
            "uploaded": uploaded,
            "skipped": skipped,
            "message": f"Uploaded {len(uploaded)} file(s) to '{created_folder_name}' folder."
        }

    except Exception as e:
        logger.error(f"save_attachments_to_drive error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def semantic_search_drive(concept: str, keyword: str = "", max_files: int = 20, folder_id: str = "") -> dict:
    """Scan multiple Drive files and find ones matching a concept or containing specific information.

    Use this when you want to find files based on their CONTENT, not just their name.
    Examples:
    - "find resumes that mention Python skills"
    - "which PDFs talk about machine learning"
    - "find documents that contain contact information"
    - "which files mention AWS certification"

    Args:
        concept: Natural language description of what to look for in file content
        keyword: Optional filename keyword to pre-filter files (e.g. "resume", "cv")
        max_files: How many files to scan (default 20, max 50)
        folder_id: Optional Drive folder ID to search in

    Returns:
        List of matching files with name, link, and relevant excerpt
    """
    try:
        _ensure_initialized()
        max_files = min(max_files, 50)

        # Step 1 — get candidate files (filter by name keyword if provided)
        if keyword:
            files = _drive.search_files(keyword=keyword, max_results=max_files)
        else:
            # List recent files — PDFs and docs only
            from googleapiclient.errors import HttpError
            query = "trashed=false and (mimeType='application/pdf' or mimeType='text/plain' or mimeType='application/vnd.google-apps.document')"
            if folder_id:
                query += f" and '{folder_id}' in parents"
            results = _drive.service.files().list(
                q=query,
                spaces="drive",
                fields="files(id, name, mimeType, createdTime, webViewLink)",
                pageSize=max_files,
                orderBy="createdTime desc"
            ).execute()
            files = results.get("files", [])

        if not files:
            return {"success": True, "message": "No files found to scan.", "matches": []}

        # Step 2 — extract text from each file
        file_ids = [f["id"] for f in files]
        file_meta = {f["id"]: f for f in files}
        batch_results = _drive.get_pdf_text_batch(file_ids, max_chars_per_file=2000)

        # Step 3 — use Bedrock to find which files match the concept
        readable = [r for r in batch_results if r["readable"] and r["text"].strip()]
        if not readable:
            return {"success": True, "message": "No readable text files found.", "matches": []}

        # Build prompt for Bedrock
        file_summaries = []
        for r in readable:
            file_summaries.append(
                f"FILE_ID:{r['id']} | Name:{r['name']}\n"
                f"Content preview: {r['text'][:500]}"
            )

        prompt = (
            f"You are a file classifier. I will give you a list of files with their content previews.\n"
            f"Return ONLY the FILE_IDs of files that match this description: '{concept}'\n"
            f"Return as comma-separated FILE_IDs on one line. If none match, return: NONE\n\n"
            f"Files:\n" + "\n\n".join(file_summaries)
        )

        response = bedrock.ask_bedrock(prompt, max_tokens=300)
        response = response.strip()

        if response.upper() == "NONE" or not response:
            return {
                "success": True,
                "message": f"No files found matching '{concept}' among {len(readable)} scanned files.",
                "scanned": len(readable),
                "matches": []
            }

        # Parse matched IDs
        matched_ids = []
        for part in response.split(","):
            part = part.strip()
            if part.startswith("FILE_ID:"):
                part = part[8:]
            if part:
                matched_ids.append(part.strip())

        # Build result
        matches = []
        for mid in matched_ids:
            meta = file_meta.get(mid, {})
            text_data = next((r for r in readable if r["id"] == mid), {})
            matches.append({
                "id": mid,
                "name": meta.get("name", text_data.get("name", "")),
                "link": meta.get("webViewLink", ""),
                "created": meta.get("createdTime", "")[:10],
                "preview": text_data.get("text", "")[:300],
            })

        return {
            "success": True,
            "concept": concept,
            "scanned": len(readable),
            "count": len(matches),
            "matches": matches,
        }

    except Exception as e:
        logger.error(f"semantic_search_drive error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def read_drive_file(file_id: str, summarize: bool = False) -> dict:
    """Read the full text content of a specific Drive file (PDF, Doc, or text).

    Args:
        file_id: Drive file ID (from search_drive_files or semantic_search_drive)
        summarize: If True, returns AI summary instead of full text

    Returns:
        File content or summary
    """
    try:
        _ensure_initialized()
        meta = _drive.service.files().get(
            fileId=file_id,
            fields="id, name, mimeType, webViewLink, createdTime"
        ).execute()

        mime = meta.get("mimeType", "")
        name = meta.get("name", "")
        content = _drive.get_file_text_content(file_id, mime)

        if not content:
            return {
                "success": False,
                "error": f"Cannot extract text from '{name}'. File may be a scanned image or unsupported format."
            }

        result = {
            "success": True,
            "name": name,
            "link": meta.get("webViewLink", ""),
            "created": meta.get("createdTime", "")[:10],
            "characters": len(content),
        }

        if summarize:
            result["summary"] = bedrock.summarize_document(content, name)
        else:
            result["content"] = content

        return result

    except Exception as e:
        logger.error(f"read_drive_file error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def query_drive_files(drive_query: str, max_results: int = 20) -> dict:
    """Search Google Drive files using advanced filters.

    Use this for queries that go beyond filename search:
    - Files shared with you: drive_query="sharedWithMe=true"
    - Image files: drive_query="mimeType contains 'image/'"
    - PDF files: drive_query="mimeType='application/pdf'"
    - Starred files: drive_query="starred=true"
    - Files in a folder: drive_query="'FOLDER_ID' in parents"
    - Recently modified: drive_query="modifiedTime > '2026-04-01T00:00:00'"

    Args:
        drive_query: Drive API query string
        max_results: Max files to return (default 20)

    Returns:
        List of matching files with name, type, and link
    """
    try:
        _ensure_initialized()
        files = _drive.search_files_by_query(
            drive_query=drive_query,
            max_results=min(max_results, 50)
        )
        if not files:
            return {"success": True, "message": f"No files found for query: {drive_query}", "files": []}
        return {
            "success": True,
            "count": len(files),
            "files": [
                {
                    "name": f["name"],
                    "type": f.get("mimeType", ""),
                    "created": f.get("createdTime", "")[:10],
                    "link": f.get("webViewLink", ""),
                    "id": f["id"],
                    "shared_by": f.get("sharingUser", {}).get("displayName", "") if f.get("sharingUser") else "",
                }
                for f in files
            ],
        }
    except Exception as e:
        logger.error(f"query_drive_files error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def list_files_in_folder(folder_name: str, max_results: int = 20) -> dict:
    """List all files inside a specific Google Drive folder by its name.

    Use this when user asks about files inside a named folder like:
    - "show files in Resumes folder"
    - "what's in the AMAL folder"
    - "list files in my Documents folder"

    Args:
        folder_name: Name of the folder to look inside
        max_results: Max files to return

    Returns:
        List of files in the folder
    """
    try:
        _ensure_initialized()

        # Step 1 — find the folder by name
        folder = _drive.find_folder_by_name(folder_name)
        if not folder:
            return {
                "success": False,
                "error": f"No folder named '{folder_name}' found in Drive. Check the exact folder name."
            }

        # Step 2 — list files inside it
        files = _drive.list_files(folder_id=folder["id"], max_results=max_results)
        if not files:
            return {
                "success": True,
                "folder_name": folder_name,
                "message": f"The '{folder_name}' folder is empty.",
                "files": []
            }

        return {
            "success": True,
            "folder_name": folder_name,
            "folder_link": folder.get("webViewLink", ""),
            "count": len(files),
            "files": [
                {
                    "name": f.get("name", ""),
                    "type": f.get("mimeType", ""),
                    "created": f.get("createdTime", "")[:10],
                    "link": f.get("webViewLink", ""),
                    "id": f.get("id", ""),
                }
                for f in files
            ]
        }
    except Exception as e:
        logger.error(f"list_files_in_folder error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def list_drive_folders(parent_folder_id: str = "") -> dict:
    """List all folders in Google Drive.

    Args:
        parent_folder_id: Optional parent folder ID to list subfolders.
                          Leave empty to list all folders in Drive root.

    Returns:
        List of folders with name and link
    """
    try:
        _ensure_initialized()
        folders = _drive.list_folders(
            parent_id=parent_folder_id or None,
            max_results=50
        )
        if not folders:
            return {"success": True, "message": "No folders found in Drive.", "folders": []}
        return {
            "success": True,
            "count": len(folders),
            "folders": [
                {
                    "id": f["id"],
                    "name": f["name"],
                    "created": f.get("createdTime", "")[:10],
                    "link": f.get("webViewLink", ""),
                }
                for f in folders
            ]
        }
    except Exception as e:
        logger.error(f"list_drive_folders error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def search_drive_files(keyword: str, max_results: int = 10) -> dict:
    """Search Google Drive files by title/name keyword.

    Args:
        keyword: Word or phrase to search in file names.
                 Example: 'Amal Resume', 'invoice', 'project plan'

    Returns:
        List of matching files with name, type, created date, and Drive link
    """
    try:
        _ensure_initialized()
        files = _drive.search_files(keyword=keyword, max_results=max_results)

        if not files:
            return {"success": True, "message": f"No files found matching '{keyword}'.", "files": []}

        return {
            "success": True,
            "count": len(files),
            "files": [
                {
                    "name": f["name"],
                    "type": f.get("mimeType", ""),
                    "created": f.get("createdTime", ""),
                    "link": f.get("webViewLink", ""),
                    "id": f["id"],
                }
                for f in files
            ],
        }
    except Exception as e:
        logger.error(f"search_drive_files error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def upload_file_to_drive(
    filename: str,
    file_data_base64: str,
    folder_id: str = "",
    mime_type: str = "application/octet-stream",
) -> dict:
    """Upload a file to Google Drive.

    Args:
        filename: Name to give the file in Drive (e.g., 'Amal_Resume.pdf')
        file_data_base64: Base64-encoded file content
        folder_id: Drive folder ID to upload into. Leave empty to use the
                   default DRIVE_RESUME_FOLDER_ID from config, or Drive root.
        mime_type: File MIME type. Common values:
                   'application/pdf', 'image/jpeg',
                   'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

    Returns:
        File ID and confirmation message
    """
    try:
        _ensure_initialized()
        import base64
        file_bytes = base64.b64decode(file_data_base64)

        target_folder = folder_id or DRIVE_RESUME_FOLDER_ID or None
        file_id = _drive.upload_file(
            file_data=file_bytes,
            filename=filename,
            folder_id=target_folder,
            mime_type=mime_type,
        )

        if file_id:
            return {"success": True, "file_id": file_id, "message": f"'{filename}' uploaded to Drive."}
        return {"success": False, "error": "Upload failed — no file ID returned."}

    except Exception as e:
        logger.error(f"upload_file_to_drive error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def delete_drive_file(filename: str, folder_id: str = "") -> dict:
    """Permanently delete a file from Google Drive by name.

    Args:
        filename: Exact name of the file to delete (e.g., 'old_resume.pdf')
        folder_id: Optional folder ID to narrow the search

    Returns:
        Success or error message
    """
    try:
        _ensure_initialized()
        result = _drive.delete_file_by_name(
            filename=filename,
            folder_id=folder_id or None,
        )
        return {"success": result.get("success", False), **result}
    except Exception as e:
        logger.error(f"delete_drive_file error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def make_file_public(file_id: str = "", filename: str = "") -> dict:
    """Make a Google Drive file publicly accessible and return a shareable link.

    Use this when user says 'share this file', 'give me public link', 'make it accessible'.

    Args:
        file_id: Drive file ID (from previous search results)
        filename: File name to search for if no ID provided

    Returns:
        Public shareable link
    """
    try:
        _ensure_initialized()

        # Find file by name if no ID
        if not file_id and filename:
            files = _drive.search_files(keyword=filename, max_results=1)
            if files:
                file_id = files[0]["id"]
                filename = files[0]["name"]

        if not file_id:
            return {"success": False, "error": "No file specified. Please provide a file name or ID."}

        link, name = _drive.make_file_public(file_id)
        if link:
            return {
                "success": True,
                "filename": name or filename,
                "public_link": link,
                "message": f"File is now publicly accessible."
            }
        return {"success": False, "error": "Could not make file public."}

    except Exception as e:
        logger.error(f"make_file_public error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def list_recent_drive_files(max_results: int = 10) -> dict:
    """List the most recently added files in Google Drive.

    Use this when user asks for 'recent files', 'latest files', 'show drive files' etc.

    Args:
        max_results: Number of recent files to return (default 10)

    Returns:
        List of recently added files with name, date, and link
    """
    try:
        _ensure_initialized()
        files = _drive.list_files(max_results=min(max_results, 50))
        if not files:
            return {"success": True, "message": "No files found in Drive.", "files": []}
        return {
            "success": True,
            "count": len(files),
            "files": [
                {
                    "name": f.get("name", ""),
                    "type": f.get("mimeType", ""),
                    "created": f.get("createdTime", "")[:10],
                    # Clean link — remove query params that break display
                    "link": f.get("webViewLink", "").split("?")[0] if f.get("webViewLink") else f"https://drive.google.com/file/d/{f.get('id','')}/view",
                    "id": f.get("id", ""),
                }
                for f in files
            ]
        }
    except Exception as e:
        logger.error(f"list_recent_drive_files error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def get_last_drive_file(summarize: bool = True) -> dict:
    """Get the most recently added file in Google Drive, with optional AI summary.

    Args:
        summarize: If True, uses AI to summarize the file content (works for
                   text files and Google Docs). PDFs/images return metadata only.

    Returns:
        File metadata and optional AI-generated content summary
    """
    try:
        _ensure_initialized()
        file = _drive.get_last_added_file()

        if not file:
            return {"success": True, "message": "No files found in Drive."}

        result = {
            "success": True,
            "file": {
                "name": file["name"],
                "type": file.get("mimeType", ""),
                "created": file.get("createdTime", ""),
                "link": file.get("webViewLink", ""),
            },
        }

        if summarize:
            content = _drive.get_file_text_content(file["id"], file.get("mimeType", ""))
            if content:
                result["summary"] = bedrock.summarize_document(content, file["name"])
            else:
                result["summary"] = (
                    "File content could not be extracted for summarization "
                    "(binary format like PDF or image). Metadata shown above."
                )

        return result

    except Exception as e:
        logger.error(f"get_last_drive_file error: {e}")
        return {"success": False, "error": str(e)}


# ─── Semantic Email Tools ─────────────────────────────────────────────────────

@mcp.tool()
async def semantic_search_emails(concept: str, batch_size: int = 200) -> dict:
    """Find emails that match a concept or idea — not just keywords.

    Use this when a keyword search won't work, e.g.:
    - "emails offering services"
    - "emails asking me for help"
    - "emails about course outlines"
    - "promotional or marketing emails"
    - "emails where someone is following up"

    Bedrock reads subject + preview of each email and identifies matches.

    Args:
        concept: Natural language description of what you're looking for
        batch_size: How many emails to scan (default 50, max 200)

    Returns:
        List of matching emails with sender, subject, date
    """
    try:
        _ensure_initialized()
        batch_size = min(batch_size, 200)

        ids = _gmail.get_email_ids(query="", max_results=batch_size)
        if not ids:
            return {"success": True, "message": "No emails found.", "matches": []}

        snippets = []
        for mid in ids:
            s = _gmail.get_email_snippet(mid)
            if s:
                snippets.append(s)

        matched_ids = bedrock.semantic_filter_emails(snippets, concept)

        if not matched_ids:
            return {
                "success": True,
                "message": f"No emails found matching '{concept}'.",
                "matches": []
            }

        snippet_map = {s["id"]: s for s in snippets}
        matches = [
            {
                "sender": snippet_map[mid]["sender"],
                "sender_email": snippet_map[mid]["sender_email"],
                "subject": snippet_map[mid]["subject"],
                "date": snippet_map[mid]["date"],
                "preview": snippet_map[mid]["snippet"],
                "id": mid,
            }
            for mid in matched_ids if mid in snippet_map
        ]

        return {
            "success": True,
            "concept": concept,
            "scanned": len(snippets),
            "count": len(matches),
            "matches": matches,
        }

    except Exception as e:
        logger.error(f"semantic_search_emails error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def semantic_delete_emails(concept: str, batch_size: int = 50) -> dict:
    """Find and trash emails matching a concept — no keyword needed.

    Use this for vague or concept-based deletions like:
    - "delete all emails offering services"
    - "delete promotional emails"
    - "delete emails asking me to buy something"
    - "delete cold outreach emails"

    Bedrock identifies matching emails then moves them to Trash (recoverable).

    Args:
        concept: Natural language description of emails to delete
        batch_size: How many emails to scan per run (default 50, max 200)

    Returns:
        Count of emails moved to trash and their details
    """
    try:
        _ensure_initialized()
        batch_size = min(batch_size, 200)

        ids = _gmail.get_email_ids(query="", max_results=batch_size)
        if not ids:
            return {"success": True, "message": "No emails found.", "trashed": 0}

        snippets = []
        for mid in ids:
            s = _gmail.get_email_snippet(mid)
            if s:
                snippets.append(s)

        matched_ids = bedrock.semantic_filter_emails(snippets, concept)

        if not matched_ids:
            return {
                "success": True,
                "message": f"No emails found matching '{concept}'. Nothing deleted.",
                "trashed": 0,
            }

        snippet_map = {s["id"]: s for s in snippets}
        to_delete = [snippet_map[mid] for mid in matched_ids if mid in snippet_map]

        trashed = _gmail.trash_by_ids(matched_ids)

        return {
            "success": True,
            "concept": concept,
            "scanned": len(snippets),
            "trashed": trashed,
            "message": f"Moved {trashed} emails to trash.",
            "deleted_emails": [
                {
                    "sender": e["sender"],
                    "subject": e["subject"],
                    "date": e["date"],
                }
                for e in to_delete
            ],
        }

    except Exception as e:
        logger.error(f"semantic_delete_emails error: {e}")
        return {"success": False, "error": str(e)}


# ─── Single Email Tools ───────────────────────────────────────────────────────

@mcp.tool()
async def get_email_body(email_id: str, summarize: bool = False) -> dict:
    """Get the full body of a specific email by its ID.

    Use this after finding an email with read_emails or semantic_search_emails
    to read its complete content.

    Args:
        email_id: The email ID (from read_emails or semantic_search_emails results)
        summarize: If True, returns an AI summary instead of raw body text

    Returns:
        Full email content with sender name, sender email, subject, date, body
    """
    try:
        _ensure_initialized()
        email = _gmail.get_full_email(email_id)

        if not email:
            return {"success": False, "error": "Email not found."}

        result = {
            "success": True,
            "sender": email["sender"],
            "sender_email": email["sender_email"],
            "subject": email["subject"],
            "date": email["date"],
            "body": email["body"],
            "has_attachments": len(email.get("attachments", [])) > 0,
            "attachments": [a["filename"] for a in email.get("attachments", [])],
        }

        if summarize:
            summary = bedrock.ask_bedrock(
                f"Summarize this email in 3-5 sentences. Include who sent it and the key points.\n\n"
                f"From: {email['sender']} <{email['sender_email']}>\n"
                f"Subject: {email['subject']}\n\n"
                f"{email['body'][:2000]}",
                max_tokens=300
            )
            result["summary"] = summary

        return result

    except Exception as e:
        logger.error(f"get_email_body error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def reply_to_email(email_id: str, reply_text: str) -> dict:
    """Reply to a specific email.

    Use this after finding an email to send a reply directly from your Gmail.

    Args:
        email_id: The email ID to reply to (from read_emails or semantic_search_emails)
        reply_text: The reply message text to send

    Returns:
        Success confirmation
    """
    try:
        _ensure_initialized()

        # Get email details first so we can confirm who we're replying to
        email = _gmail.get_email_snippet(email_id)
        if not email:
            return {"success": False, "error": "Email not found."}

        success = _gmail.reply_to_email(email_id, reply_text)

        if success:
            return {
                "success": True,
                "message": f"Reply sent to {email['sender']} <{email['sender_email']}>",
                "replied_to_subject": email["subject"],
            }
        return {"success": False, "error": "Failed to send reply."}

    except Exception as e:
        logger.error(f"reply_to_email error: {e}")
        return {"success": False, "error": str(e)}


# ─── Calendar Tools ───────────────────────────────────────────────────────────

@mcp.tool()
async def create_calendar_event(
    title: str,
    date_time: str,
    description: str = "",
    reminder_minutes: int = 30,
    duration_hours: float = 1.0,
) -> dict:
    """Create a Google Calendar event with a reminder alert.

    Args:
        title: Event title (e.g., 'Team Meeting', 'Doctor Appointment')
        date_time: Start date and time in ISO format: '2026-05-15T14:00:00'
        description: Optional event description or notes
        reminder_minutes: Minutes before the event to send a notification (default 30)
        duration_hours: Event duration in hours (default 1.0)

    Returns:
        Event ID and confirmation
    """
    try:
        _ensure_initialized()
        from datetime import datetime, timedelta

        start_dt = datetime.fromisoformat(date_time)
        end_dt = start_dt + timedelta(hours=duration_hours)

        event_id = _calendar.create_event(
            title=title,
            start_time=date_time,
            end_time=end_dt.isoformat(),
            description=description,
            reminder_minutes=reminder_minutes,
        )

        if event_id:
            return {
                "success": True,
                "event_id": event_id,
                "message": f"Event '{title}' created on {start_dt.strftime('%B %d, %Y at %I:%M %p')}.",
            }
        return {"success": False, "error": "Failed to create event."}

    except ValueError as e:
        return {"success": False, "error": f"Invalid date format. Use ISO format: 2026-05-15T14:00:00. Details: {e}"}
    except Exception as e:
        logger.error(f"create_calendar_event error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def list_upcoming_events(days: int = 7) -> dict:
    """List upcoming Google Calendar events.

    Args:
        days: How many days ahead to look (default 7)

    Returns:
        List of upcoming events with title, time, and description
    """
    try:
        _ensure_initialized()
        from datetime import datetime, timedelta

        time_min = datetime.utcnow().isoformat() + "Z"
        time_max = (datetime.utcnow() + timedelta(days=days)).isoformat() + "Z"

        events = _calendar.list_events(time_min=time_min, time_max=time_max, max_results=20)

        if not events:
            return {"success": True, "message": f"No events in the next {days} days.", "events": []}

        return {
            "success": True,
            "count": len(events),
            "events": [
                {
                    "title": e.get("summary", "Untitled"),
                    "start": e.get("start", {}).get("dateTime", e.get("start", {}).get("date", "")),
                    "end": e.get("end", {}).get("dateTime", e.get("end", {}).get("date", "")),
                    "description": e.get("description", ""),
                    "id": e.get("id", ""),
                }
                for e in events
            ],
        }
    except Exception as e:
        logger.error(f"list_upcoming_events error: {e}")
        return {"success": False, "error": str(e)}


@mcp.tool()
async def delete_calendar_event(event_id: str) -> dict:
    """Delete a Google Calendar event by its ID.

    Args:
        event_id: The event ID (get it from list_upcoming_events)

    Returns:
        Success or error message
    """
    try:
        _ensure_initialized()
        success = _calendar.delete_event(event_id=event_id)
        if success:
            return {"success": True, "message": f"Event {event_id} deleted."}
        return {"success": False, "error": "Could not delete event."}
    except Exception as e:
        logger.error(f"delete_calendar_event error: {e}")
        return {"success": False, "error": str(e)}


# ─── Agent Management ─────────────────────────────────────────────────────────

@mcp.tool()
async def initialize_agent(force_auth: bool = False) -> dict:
    """Initialize or re-initialize the agent and authenticate with Google APIs.

    Call this if you get authentication errors or want to force a fresh login.

    Args:
        force_auth: If True, clears cached token and forces a new OAuth flow

    Returns:
        Initialization status
    """
    global _gmail, _drive, _calendar
    try:
        if force_auth:
            from src.config import TOKEN_PATH
            if TOKEN_PATH.exists():
                TOKEN_PATH.unlink()
                logger.info("Cleared cached token for re-authentication")
            _gmail = _drive = _calendar = None

        _ensure_initialized()
        return {
            "success": True,
            "message": "Agent initialized — Gmail, Drive, and Calendar are ready.",
        }
    except Exception as e:
        logger.error(f"initialize_agent error: {e}")
        return {"success": False, "error": str(e)}


# ─── Startup ──────────────────────────────────────────────────────────────────

def main():
    """Run the MCP server. Handlers are initialized on first tool call."""
    logger.info(f"Starting {SERVER_NAME} on {SERVER_HOST}:{SERVER_PORT}")
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
