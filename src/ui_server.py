"""
Web UI server for the Personal AI Agent.
Serves the chat interface and handles API requests from the browser.

Run:  python -m src.ui_server
Then open: http://localhost:5000
"""

import json
import re
import os
import base64
import logging
from pathlib import Path
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import httpx
import uvicorn
from dotenv import load_dotenv

load_dotenv()

from src.bedrock_handler import ask_bedrock
import src.bedrock_handler as bedrock

logging.basicConfig(level="INFO")
logger = logging.getLogger(__name__)

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Connecting to MCP server...")
    if init_mcp():
        logger.info("MCP server connected")
    else:
        logger.warning("MCP server not available — start with: python -m src.server")
    yield

app = FastAPI(title="Personal AI Agent UI", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ── Config ────────────────────────────────────────────────────────────────────

MCP_URL    = "http://localhost:8000/mcp"
YOUR_NAME  = os.getenv("YOUR_NAME", "Imran Rafique")
YOUR_EMAIL = os.getenv("GOOGLE_LOGIN_HINT", "iamimranrafique@gmail.com")
ACCESS_TOKEN = os.getenv("ACCESS_TOKEN", "")  # Set this in .env to restrict access

# ── MCP Client ────────────────────────────────────────────────────────────────

_session_id = None
_req_id     = 0


def _next_id():
    global _req_id
    _req_id += 1
    return _req_id


def mcp_request(method: str, params: dict) -> dict:
    global _session_id
    headers = {"Accept": "application/json, text/event-stream"}
    if _session_id:
        headers["mcp-session-id"] = _session_id
    try:
        r = httpx.post(MCP_URL,
                       json={"jsonrpc":"2.0","id":_next_id(),"method":method,"params":params},
                       headers=headers, timeout=60)
        if not _session_id:
            _session_id = r.headers.get("mcp-session-id")
        ct = r.headers.get("content-type","")
        if "text/event-stream" in ct:
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    d = line[5:].strip()
                    if d and d != "[DONE]":
                        try: return json.loads(d)
                        except: continue
            return {}
        return r.json()
    except httpx.ConnectError:
        # MCP server is down — try to reconnect once
        logger.warning("MCP server connection lost, attempting reconnect...")
        _session_id = None
        if init_mcp():
            logger.info("Reconnected to MCP server")
            # Retry the request
            try:
                headers2 = {"Accept": "application/json, text/event-stream"}
                if _session_id:
                    headers2["mcp-session-id"] = _session_id
                r2 = httpx.post(MCP_URL,
                               json={"jsonrpc":"2.0","id":_next_id(),"method":method,"params":params},
                               headers=headers2, timeout=60)
                ct2 = r2.headers.get("content-type","")
                if "text/event-stream" in ct2:
                    for line in r2.text.splitlines():
                        if line.startswith("data:"):
                            d = line[5:].strip()
                            if d and d != "[DONE]":
                                try: return json.loads(d)
                                except: continue
                    return {}
                return r2.json()
            except Exception as e2:
                return {"error": str(e2)}
        return {"error": "MCP server is not running. Start it with: python -m src.server"}
    except Exception as e:
        logger.error(f"MCP request error: {e}")
        return {"error": str(e)}


def call_tool(tool: str, params: dict) -> dict:
    r = mcp_request("tools/call", {"name": tool, "arguments": params})
    try:
        content = r.get("result", {}).get("content", [])
        if content:
            text = content[0].get("text", "")
            if text.strip():
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return {"success": True, "message": text}
        if "error" in r:
            err = r["error"]
            # error can be a dict or a string
            if isinstance(err, dict):
                msg = err.get("message", str(err))
            else:
                msg = str(err)
            return {"success": False, "error": msg}
        return {"success": True, "message": "Done."}
    except Exception as e:
        return {"success": False, "error": f"Tool call failed: {e}"}


def init_mcp():
    global _session_id
    _session_id = None
    r = mcp_request("initialize", {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "web-ui", "version": "1.0"}
    })
    return "result" in r


# ── Session & Memory ──────────────────────────────────────────────────────────

session = {"emails": [], "events": [], "files": [], "last_upload": None}
history = []

MEMORY_FILE  = Path("chat_memory.json")
MAX_MEMORY   = 10
past_convs   = json.loads(MEMORY_FILE.read_text(encoding="utf-8")) if MEMORY_FILE.exists() else []
current_conv = {"started": datetime.now().strftime("%Y-%m-%d %H:%M"), "turns": []}


def save_memory():
    convs = past_convs + [current_conv]
    MEMORY_FILE.write_text(json.dumps(convs[-MAX_MEMORY:], indent=2, ensure_ascii=False), encoding="utf-8")


def update_session(tool: str, data: dict):
    if "emails" in data:
        session["emails"] = [
            {"id": e.get("id",""), "sender": e.get("sender",""),
             "sender_email": e.get("sender_email",""),
             "to": e.get("to",""), "to_email": e.get("to_email",""),
             "subject": e.get("subject",""), "date": e.get("date","")}
            for e in data["emails"] if e.get("id")
        ]
    if "matches" in data:
        session["emails"] = [
            {"id": m.get("id",""), "sender": m.get("sender",""),
             "sender_email": m.get("sender_email",""),
             "to": m.get("to",""), "to_email": m.get("to_email",""),
             "subject": m.get("subject",""), "date": m.get("date","")}
            for m in data["matches"] if m.get("id")
        ]
    if "events" in data:
        session["events"] = [
            {"id": e.get("id",""), "title": e.get("title","Untitled"), "start": e.get("start","")}
            for e in data["events"] if e.get("id")
        ]
    if "files" in data:
        session["files"] = [
            {"id": f.get("id",""), "name": f.get("name",""), "link": f.get("link","")}
            for f in data["files"] if f.get("id")
        ]


def resolve_ids(params: dict) -> dict:
    def rv(v):
        if isinstance(v, str):
            m = re.match(r'^EMAIL_(\d+)$', v, re.IGNORECASE)
            if m:
                i = int(m.group(1)) - 1
                return session["emails"][i]["id"] if 0 <= i < len(session["emails"]) else v
            m = re.match(r'^EVENT_(\d+)$', v, re.IGNORECASE)
            if m:
                i = int(m.group(1)) - 1
                return session["events"][i]["id"] if 0 <= i < len(session["events"]) else v
            m = re.match(r'^FILE_(\d+)$', v, re.IGNORECASE)
            if m:
                i = int(m.group(1)) - 1
                return session["files"][i]["name"] if 0 <= i < len(session["files"]) else v
        if isinstance(v, list):
            return [rv(i) for i in v]
        return v
    return {k: rv(v) for k, v in params.items()}


# ── Result Formatter ──────────────────────────────────────────────────────────

def format_result(tool: str, data) -> str:
    """Generic formatter — converts any tool result to readable text."""
    # Handle non-dict responses gracefully
    if isinstance(data, str):
        return data
    if not isinstance(data, dict):
        return str(data)

    if not data.get("success", True):
        return f"❌ Error: {data.get('error', 'Something went wrong.')}"
    clean = {k: v for k, v in data.items() if k not in ("success",)}
    if not clean or list(clean.keys()) == ["message"]:
        return data.get("message", "Done.")

    if "emails" in clean and isinstance(clean["emails"], list):
        emails = clean["emails"]
        if not emails:
            return clean.get("message", "No emails found.")
        lines = []
        for i, e in enumerate(emails, 1):
            sender_name  = e.get('sender') or 'Unknown'
            sender_email = e.get('sender_email') or ''
            to_name      = e.get('to') or ''
            to_email     = e.get('to_email') or ''
            subject      = e.get('subject') or '(no subject)'
            date         = (e.get('date') or '')[:25]
            preview      = (e.get('preview') or '').replace('\r\n',' ').replace('\n',' ').strip()
            # Clean up "undefined" artifacts from HTML email stripping
            import re as _re
            preview = _re.sub(r'\bundefined\b', '', preview)
            preview = _re.sub(r'[\[\]{}<>]{2,}', '', preview)
            preview = _re.sub(r'\s+', ' ', preview).strip()

            # Sent email: show To. Received: show From.
            if to_email and sender_email.lower() == YOUR_EMAIL.lower():
                contact = f"**To:** {to_name or to_email} — `{to_email}`"
            else:
                contact = f"**From:** {sender_name} — `{sender_email}`"

            # Auto-summary from preview
            summary_line = f"\n   📝 {preview[:180]}" if preview else ""

            lines.append(
                f"**{i}.** {contact}\n"
                f"   **Subject:** {subject}\n"
                f"   **Date:** {date}"
                + summary_line
            )
        result = "\n\n".join(lines)
        if "summary" in clean:
            result = clean["summary"] + "\n\n---\n\n" + result
        return result

    if "matches" in clean and isinstance(clean["matches"], list):
        matches = clean["matches"]
        if not matches:
            return clean.get("message", "No emails found.")
        lines = []
        for i, m in enumerate(matches, 1):
            sender_name  = m.get('sender') or 'Unknown'
            sender_email = m.get('sender_email') or ''
            subject      = m.get('subject') or '(no subject)'
            date         = (m.get('date') or '')[:25]
            preview      = (m.get('preview') or m.get('snippet') or '').replace('\r\n',' ').replace('\n',' ').strip()
            summary_line = f"\n   📝 {preview[:180]}" if preview else ""
            lines.append(
                f"**{i}.** **From:** {sender_name} — `{sender_email}`\n"
                f"   **Subject:** {subject}\n"
                f"   **Date:** {date}"
                + summary_line
            )
        return f"Found **{len(matches)}** emails:\n\n" + "\n\n".join(lines)

    if "events" in clean and isinstance(clean["events"], list):
        events = clean["events"]
        if not events:
            return clean.get("message", "No upcoming events.")
        try:
            import pytz
            pk_tz = pytz.timezone("Asia/Karachi")
        except Exception:
            pk_tz = None
        lines = []
        for i, e in enumerate(events, 1):
            raw = e.get("start","")
            try:
                if pk_tz and "T" in raw:
                    dt = datetime.fromisoformat(raw.replace("Z","+00:00"))
                    display = dt.astimezone(pk_tz).strftime("%b %d, %Y %I:%M %p PKT")
                else:
                    display = raw[:16]
            except Exception:
                display = raw[:16]
            lines.append(f"**{i}.** {e.get('title','Untitled')}  \n&nbsp;&nbsp;&nbsp;📅 {display}")
        return "\n\n".join(lines)

    # Drive folders list
    if "folders" in clean and isinstance(clean["folders"], list):
        folders = clean["folders"]
        if not folders:
            return clean.get("message", "No folders found in Drive.")
        lines = [f"Found **{len(folders)}** folder(s) in Drive:\n"]
        for i, f in enumerate(folders, 1):
            name    = f.get('name') or '(unnamed)'
            link    = f.get('link') or ''
            created = f.get('created') or ''
            # Use plain text for name to avoid markdown link parsing issues with special chars
            line = f"**{i}.** 📁 **{name}** — {created}"
            if link:
                line += f" — [Open]({link})"
            lines.append(line)
        return "\n\n".join(lines)

    if "files" in clean and isinstance(clean["files"], list):
        files = clean["files"]
        folder_name = clean.get("folder_name", "")
        folder_link = clean.get("folder_link", "")
        if not files:
            return clean.get("message", f"No files found{' in ' + folder_name if folder_name else ''}.")
        header = ""
        if folder_name:
            header = f"📁 **{folder_name}** folder"
            if folder_link:
                header = f"📁 [**{folder_name}**]({folder_link}) folder"
            header += f" — {len(files)} file(s)\n\n"
        lines = []
        for i, f in enumerate(files, 1):
            name    = f.get('name') or f.get('filename') or '(unnamed)'
            link    = f.get('link') or f.get('webViewLink') or ''
            created = (f.get('created') or f.get('createdTime') or '')[:10]
            fid     = f.get('id') or ''
            # Build clean link without query params that break markdown
            clean_link = link.split('?')[0] if link else ''
            line = f"**{i}.** 📄 **{name}** — {created}"
            if clean_link:
                line += f"\n   🔗 {clean_link}"
            lines.append(line)
        return header + "\n\n".join(lines)

    if "file" in clean and isinstance(clean["file"], dict):
        f = clean["file"]
        name    = f.get('name') or '(unnamed)'
        link    = f.get('link') or ''
        created = (f.get('created') or '')[:10]
        result  = f"📄 **{name}**"
        if created:
            result += f" — Added: {created}"
        if link:
            result += f" — [Open]({link})"
        if "summary" in clean:
            result += f"\n\n**Summary:**\n{clean['summary']}"
        return result

    if "body" in clean:
        if "summary" in clean:
            return f"**Summary:**\n{clean['summary']}"
        import re as _re
        body = clean.get("body","")
        # Remove undefined artifacts and clean up
        body = _re.sub(r'\bundefined\b', '', body)
        body = _re.sub(r'[ \t]+', ' ', body)
        body = _re.sub(r'\n{3,}', '\n\n', body).strip()
        sender       = clean.get('sender','') or 'Unknown'
        sender_email = clean.get('sender_email','') or ''
        return (
            f"**From:** {sender}" + (f" — `{sender_email}`" if sender_email else "") + "\n"
            f"**Subject:** {clean.get('subject','')}\n"
            f"**Date:** {clean.get('date','')}\n"
            f"**Attachments:** {', '.join(clean.get('attachments',[])) or 'None'}\n\n"
            f"---\n\n{body}"
        )

    if "deleted_emails" in clean:
        deleted = clean["deleted_emails"]
        lines = [f"- {e.get('sender','')} | {e.get('subject','')}" for e in deleted]
        return f"{clean.get('message','')}\n" + "\n".join(lines)

    # Semantic drive search results
    if "matches" in clean and "scanned" in clean and "concept" in clean:
        matches = clean.get("matches", [])
        if not matches:
            return clean.get("message", f"No files found matching '{clean.get('concept','')}'.")
        lines = [f"Found **{len(matches)}** files matching '{clean.get('concept','')}' (scanned {clean.get('scanned',0)} files):\n"]
        for i, m in enumerate(matches, 1):
            lines.append(f"**{i}.** [{m.get('name','')}]({m.get('link','')}) — {m.get('created','')}")
            if m.get("preview"):
                lines.append(f"   *Preview:* {m['preview'][:200]}...")
        return "\n".join(lines)

    # Read drive file content
    if "content" in clean or ("name" in clean and "characters" in clean):
        result = f"**{clean.get('name','')}** — [{clean.get('link','')}]\n\n"
        if "summary" in clean:
            result += f"**Summary:**\n{clean['summary']}"
        elif "content" in clean:
            result += clean["content"]
        return result

    # Generated reply draft — show with confirm/cancel
    if "draft" in clean:
        to           = clean.get("to","")
        sender_name  = clean.get("sender_name","")
        subject      = clean.get("subject","")
        draft        = clean.get("draft","")
        to_display   = f"{sender_name} ({to})" if sender_name and to else to or sender_name or "recipient"
        return (
            f"📧 **Draft Reply Ready**\n\n"
            f"**To:** {to_display}\n"
            f"**Subject:** {subject}\n\n"
            f"---\n\n{draft}\n\n"
            f"---\n"
            f"Type **confirm** to send · **cancel** to abort · or say **improve it: [your instruction]**"
        )

    # Public file link
    if "public_link" in clean:
        name = clean.get("filename","")
        link = clean.get("public_link","")
        return f"✅ **{name}** is now public.\n\n🔗 {link}"

    # Folder creation result
    if "folder_id" in clean and "folder_name" in clean and "uploaded" not in clean:
        return (f"✅ Folder created: **{clean.get('folder_name','')}**\n"
                f"🔗 [Open in Drive]({clean.get('link','')})\n"
                f"ID: `{clean.get('folder_id','')}`")

    # Save attachments result
    if "uploaded" in clean:
        folder_name = clean.get("folder_name","")
        folder_link = clean.get("folder_link","")
        folder_id   = clean.get("folder_id","")
        # Build folder link from ID if webViewLink is empty
        if not folder_link and folder_id:
            folder_link = f"https://drive.google.com/drive/folders/{folder_id}"
        lines = []
        if folder_name:
            folder_display = f"📁 **{folder_name}**"
            if folder_link:
                folder_display += f"\n   🔗 {folder_link}"
            lines.append(folder_display)
        lines.append(f"\n✅ Uploaded **{clean.get('uploaded_count',0)}** file(s):\n")
        for f in clean.get("uploaded", []):
            file_link = f.get('link','')
            file_id   = f.get('file_id','')
            if not file_link and file_id:
                file_link = f"https://drive.google.com/file/d/{file_id}/view"
            line = f"- 📄 **{f.get('filename','')}**"
            if file_link:
                line += f"\n  🔗 {file_link}"
            lines.append(line)
        if clean.get("skipped"):
            lines.append(f"\n⚠️ Skipped {len(clean['skipped'])} item(s) (no attachments or download failed)")
        return "\n".join(lines)

    prompt = (
        f"Convert this data to clean readable plain text. No JSON, no code blocks.\n\n"
        f"{json.dumps(clean, indent=2)[:2000]}"
    )
    return ask_bedrock(prompt, max_tokens=400)


# ── System Prompt ─────────────────────────────────────────────────────────────

SYSTEM = f"""You are **Aria**, a personal AI assistant for **{YOUR_NAME}** ({YOUR_EMAIL}).
You control Gmail, Google Drive, and Google Calendar through natural conversation.

## YOUR PERSONALITY
- Warm, professional, and concise
- Proactive: suggest next steps when relevant
- Honest: if something fails, explain why clearly
- Never robotic — respond like a smart human assistant

## RESPONSE QUALITY RULES
1. **Always structure responses clearly** — use bold headers, numbered lists, bullet points
2. **Be specific** — include sender names, email addresses, dates, file names, links
3. **Be complete** — don't truncate important information
4. **Be relevant** — answer exactly what was asked, nothing more
5. **Format for readability** — emails in numbered lists, events with dates, files with links

## HOW TO HANDLE REQUESTS

### Email requests
- "show emails" → read_emails(query="", max_results=10)
- "show 1 email / recent email" → read_emails(query="", max_results=1)
- "emails from [name]" → read_emails(query="[name]")
- "emails last hour/6 hours" → read_emails_by_hours(hours=N)
- "unread emails" → read_emails(query="is:unread")
- "emails about [concept]" → semantic_search_emails(concept="...")
- "body of email 3" → get_email_body(email_id="EMAIL_3")
- "classify this email" → classify_email_intent(email_id="EMAIL_N")
- "unreplied emails" → detect_unreplied_emails(hours=48)
- "generate reply / write response / draft email" → generate_contextual_reply(email_id="EMAIL_N", instruction="user's instruction")
- "improve / make shorter / more formal / fix this" → generate_contextual_reply(email_id="EMAIL_N", instruction="improvement instruction", previous_draft="[extract previous draft from conversation history]")

### Drive requests
- "recent files" → list_recent_drive_files(max_results=10)
- "folders" → list_drive_folders()
- "files in [folder]" → list_files_in_folder(folder_name="...")
- "find file [name]" → search_drive_files(keyword="...")
- "read/summarize file" → read_drive_file(file_id="...", summarize=true)
- "public link" → make_file_public(file_id="..." or filename="...")
- "save attachment to drive" → save_attachments_to_drive(email_ids=[EMAIL_N], folder_name="...")

### Calendar requests
- "upcoming events" → list_upcoming_events(days=7)
- "create event" → create_calendar_event(title, date_time, reminder_minutes=30)
- "delete event" → delete_calendar_event(event_id="EVENT_N")

### Memory requests
- "what do you know about X" → memory_search(query="X")
- "remember that..." → memory_store in answer action

## CONTEXT TOKENS
- Emails in memory: EMAIL_1, EMAIL_2... (resolved to real IDs automatically)
- Events in memory: EVENT_1, EVENT_2...
- Files in memory: FILE_1, FILE_2...
- Reference these by number: "show body of email 2" → email_id="EMAIL_2"

## FOLLOW-UP HANDLING
- If emails/events already fetched, filter from memory — don't re-fetch
- "or on May 3" after listing events → answer from EVENT list in memory
- "show only Slack ones" → filter EMAIL list in memory

## SAFETY
- send_email / reply_to_email: ONLY when user explicitly says "send" or "reply"
- Always sign emails as {YOUR_NAME}
- Disabled tools (never call): delete_emails, semantic_delete_emails, delete_drive_file

## WHEN SEARCH RETURNS 0 RESULTS
- Try shorter query: "Rayan Group" → try "Rayan" → try "Group"
- Tell user the spelling might differ in their inbox

## OUTPUT FORMAT
Return raw JSON only — no markdown, no explanation outside JSON:
{{"action":"tool","tool":"TOOL_NAME","params":{{}},"brief":"one line what you're doing"}}
{{"action":"answer","message":"well-structured plain text response"}}
{{"action":"clarify","message":"single clear question"}}"""


# ── Phase 1 Agents ────────────────────────────────────────────────────────────
# Lazy-initialized after MCP connection is established

_email_agent    = None
_memory_agent   = None
_orchestrator   = None


def _get_agents():
    """Initialize agents on first use."""
    global _email_agent, _memory_agent, _orchestrator
    if _orchestrator is None:
        try:
            from src.agents.email_agent import EmailAgent
            from src.agents.memory_agent import MemoryAgent
            from src.agents.orchestrator_agent import OrchestratorAgent
            _memory_agent   = MemoryAgent()
            _email_agent    = EmailAgent(None)  # gmail_handler injected later
            _orchestrator   = OrchestratorAgent(
                tool_executor=call_tool,
                email_agent=_email_agent
            )
            logger.info("Phase 1 agents initialized")
        except Exception as e:
            logger.warning(f"Agent init failed (non-critical): {e}")
    return _orchestrator, _email_agent, _memory_agent


# ── Chat Logic ────────────────────────────────────────────────────────────────

def build_context_string() -> str:
    """Build session context string for agents."""
    import pytz
    try:
        now = datetime.now(pytz.timezone("Asia/Karachi")).strftime("%Y-%m-%d %H:%M (%A) GMT+5")
    except Exception:
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
    ctx = f"Current date/time: {now}\n\n"
    if session["emails"]:
        ctx += "Emails in memory:\n" + "\n".join(
            f"  EMAIL_{i}: {e['sender']} <{e['sender_email']}> | {e['subject']}"
            for i, e in enumerate(session["emails"], 1)
        ) + "\n\n"
    if session["events"]:
        ctx += "Events in memory:\n" + "\n".join(
            f"  EVENT_{i}: {e['title']} | {e.get('start','')[:16]}"
            for i, e in enumerate(session["events"], 1)
        ) + "\n\n"
    if session.get("last_upload"):
        u = session["last_upload"]
        ctx += f"Last uploaded file: {u['filename']} — {u['link']}\n\n"
    return ctx


def process_message(user_message: str, pending_store: dict = None) -> dict:
    """Process a chat message — supports multi-step tool chaining and agent pipeline."""
    history.append({"role": "user", "content": user_message})

    # Try multi-agent orchestration for complex requests
    # Skip for single-tool requests that need confirm flow
    user_lower = user_message.lower()
    skip_words = ("write", "draft", "compose", "generate reply", "reply", "send",
                  "show body", "read it", "body of", "full body", "improve",
                  "make it", "shorter", "longer", "formal", "professional",
                  "show me", "give me", "what is", "what does")
    needs_normal_flow = any(w in user_lower for w in skip_words)
    try:
        if not needs_normal_flow:
            orchestrator, email_agent, memory_agent = _get_agents()
            if orchestrator:
                ctx = build_context_string()
                agent_result = orchestrator.run(user_message, ctx)
                if not agent_result.get("use_normal_flow"):
                    final = agent_result.get("response","")
                    suggestions = agent_result.get("suggestions",[])
                    if suggestions:
                        sugg_lines = ["\n\n💡 **Suggested next actions:**"]
                        for s in suggestions[:3]:
                            sugg_lines.append(f"- {s.get('description','')}")
                        final += "\n".join(sugg_lines)
                    history.append({"role": "assistant", "content": final})
                    current_conv["turns"].append({"user": user_message, "agent": final, "time": datetime.now().strftime("%H:%M")})
                    save_memory()
                    try:
                        if memory_agent and len(history) % 10 == 0:
                            memory_agent.learn_from_conversation(history[-10:])
                    except Exception:
                        pass
                    return {
                        "response": final,
                        "tool_used": "orchestrator",
                        "brief": f"Multi-step plan: {len(agent_result.get('steps_taken',[]))} steps",
                        "needs_confirm": agent_result.get("needs_confirm", False),
                    }
    except Exception as e:
        logger.warning(f"Agent pipeline skipped: {e}")

    def build_prompt():
        ctx = build_context_string()
        conv = "".join(
            f"{'User' if m['role']=='user' else 'Assistant'}: {m['content']}\n\n"
            for m in history[-6:]
        )
        return f"{SYSTEM}\n\n{ctx}Conversation:\n{conv}Respond with JSON only."

    def parse_decision(raw: str) -> dict:
        try:
            raw_s = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw.strip(), flags=re.MULTILINE).strip()
            if raw_s.startswith("{"):
                return json.loads(raw_s)
            m = re.search(r'\{.*\}', raw_s, re.DOTALL)
            if m:
                return json.loads(m.group())
        except Exception:
            pass
        return {"action": "answer", "message": raw}

    # Multi-step loop — agent can chain up to 3 tool calls automatically
    MAX_STEPS = 3
    steps_taken = []
    final = ""
    tool_used = None
    brief = ""

    for step in range(MAX_STEPS):
        raw = ask_bedrock(build_prompt(), max_tokens=800)
        decision = parse_decision(raw)

        action = decision.get("action", "answer")
        # Nova Pro fix
        if action not in {"tool", "answer", "clarify"} and "params" in decision:
            decision["tool"] = action
            decision["action"] = "tool"
            action = "tool"

        # Safety guard
        SEND_WORDS = ("send", "reply", "respond", "write back", "email them")
        if action == "tool" and decision.get("tool") in ("reply_to_email", "send_email"):
            if not any(w in user_message.lower() for w in SEND_WORDS):
                decision = {"action": "answer", "message":
                    "It looks like you want to discuss this. What would you like to know?\n"
                    "To send a reply, say: 'reply to this email saying...'"}
                action = "answer"

        if action == "tool":
            tool_used = decision.get("tool", "")
            params    = resolve_ids(decision.get("params", {}))
            brief     = decision.get("brief", tool_used)

            # Block delete tools permanently
            BLOCKED_TOOLS = {"delete_emails", "semantic_delete_emails", "delete_drive_file"}
            if tool_used in BLOCKED_TOOLS:
                final = "⛔ Delete operations are disabled for safety. If you need to delete something, please do it directly in Gmail or Google Drive."
                break

            # Require confirmation for send/reply
            CONFIRM_TOOLS = {"send_email", "reply_to_email"}
            if tool_used in CONFIRM_TOOLS and pending_store is not None:
                # Build preview of what will be sent
                if tool_used == "send_email":
                    preview = (f"📧 **Ready to send email:**\n\n"
                               f"**To:** {params.get('to','')}\n"
                               f"**Subject:** {params.get('subject','')}\n\n"
                               f"{params.get('body','')}\n\n"
                               f"---\nType **confirm** to send or **cancel** to abort.")
                else:
                    email_info = session["emails"][0] if session["emails"] else {}
                    preview = (f"📧 **Ready to reply:**\n\n"
                               f"**To:** {email_info.get('sender','')} &lt;{email_info.get('sender_email','')}&gt;\n"
                               f"**Message:**\n{params.get('reply_text','')}\n\n"
                               f"---\nType **confirm** to send or **cancel** to abort.")
                pending_store.clear()
                pending_store.update({"tool": tool_used, "params": params, "brief": brief})
                final = preview
                return {
                    "response": final,
                    "tool_used": tool_used,
                    "brief": brief,
                    "needs_confirm": True
                }

            steps_taken.append(brief)
            data = call_tool(tool_used, params)
            update_session(tool_used, data)
            result_text = format_result(tool_used, data)

            # After generating a draft reply, store it as pending and show confirm buttons
            if tool_used == "generate_contextual_reply" and data.get("success") and data.get("draft") and pending_store is not None:
                draft   = data["draft"]
                to      = data.get("to","")
                subject = data.get("subject","")
                email_id = params.get("email_id","")
                # Store as a pending reply_to_email action
                pending_store.clear()
                pending_store.update({
                    "tool": "reply_to_email",
                    "params": {"email_id": email_id, "reply_text": draft},
                    "brief": f"Sending reply to {to}"
                })
                final = result_text  # format_result already shows draft + confirm instructions
                return {
                    "response": final,
                    "tool_used": tool_used,
                    "brief": brief,
                    "needs_confirm": True
                }

            steps_taken.append(brief)
            data = call_tool(tool_used, params)
            update_session(tool_used, data)
            result_text = format_result(tool_used, data)

            # Add intermediate result to history so next step has context
            history.append({"role": "assistant", "content": f"[{brief}]\n{result_text}"})

            # Check if this result is sufficient to answer the user's question
            needs_more = (
                step < MAX_STEPS - 1 and
                tool_used == "read_emails" and
                any(w in user_message.lower() for w in (
                    "body", "full body", "content", "what does it say",
                    "what did", "show me the email", "read it", "full email",
                    "explain", "what is in", "what they say", "what are they saying"
                ))
                and len(session["emails"]) > 0
            )

            if needs_more:
                # Continue to next step — agent will now have EMAIL_1 etc. in context
                continue
            else:
                final = result_text
                break

        elif action == "clarify":
            final = decision.get("message", "Could you clarify?")
            break
        else:
            msg = decision.get("message", raw)
            # Strip JSON wrappers — Nova Pro sometimes returns JSON objects or arrays
            if isinstance(msg, str):
                stripped = msg.strip()
                # Full action JSON leaked into message field
                if stripped.startswith("{"):
                    try:
                        inner = json.loads(stripped)
                        # If it's a full action object, extract the message
                        if "action" in inner:
                            msg = inner.get("message", inner.get("text", msg))
                        else:
                            msg = inner.get("message", inner.get("text", msg))
                    except Exception:
                        pass
                # JSON array
                elif stripped.startswith("["):
                    try:
                        items = json.loads(stripped)
                        if items and isinstance(items[0], dict):
                            lines = []
                            for i, item in enumerate(items, 1):
                                real_email = session["emails"][i-1].get("sender_email","") if i <= len(session["emails"]) else ""
                                sender = item.get("Sender", item.get("sender",""))
                                email  = real_email or item.get("Email", item.get("email",""))
                                subj   = item.get("Subject", item.get("subject",""))
                                date   = item.get("Date", item.get("date",""))
                                summ   = item.get("Summary", item.get("summary",""))
                                line   = f"**{i}.** **From:** {sender}"
                                if email and email not in ("undefined",""):
                                    line += f" — `{email}`"
                                if subj:
                                    line += f"\n   **Subject:** {subj}"
                                if date:
                                    line += f"\n   **Date:** {date[:25]}"
                                if summ:
                                    line += f"\n   📝 {summ}"
                                lines.append(line)
                            msg = "\n\n".join(lines)
                    except Exception:
                        pass
            final = msg
            break

    # Remove intermediate steps from history, keep only final answer
    # (they were added for context during chaining)
    while len(history) > 0 and history[-1]["role"] == "assistant" and history[-1]["content"].startswith("["):
        history.pop()

    history.append({"role": "assistant", "content": final})
    current_conv["turns"].append({
        "user": user_message, "agent": final,
        "time": datetime.now().strftime("%H:%M")
    })
    save_memory()

    return {
        "response": final,
        "tool_used": tool_used,
        "brief": " → ".join(steps_taken) if steps_taken else brief,
    }

    try:
        import pytz
        now = datetime.now(pytz.timezone("Asia/Karachi")).strftime("%Y-%m-%d %H:%M (%A) GMT+5")
    except Exception:
        now = datetime.now().strftime("%Y-%m-%d %H:%M")

    ctx = f"Current date/time: {now}\n\n"
    if session["emails"]:
        ctx += "Emails in memory:\n" + "\n".join(
            f"  EMAIL_{i}: {e['sender']} <{e['sender_email']}>"
            + (f" → To: {e['to_email']}" if e.get('to_email') else "")
            + f" | {e['subject']}"
            for i, e in enumerate(session["emails"], 1)
        ) + "\n\n"
    if session["events"]:
        ctx += "Events currently in memory:\n" + "\n".join(
            f"  EVENT_{i}: {e['title']} | {e.get('start','')[:16]}"
            for i, e in enumerate(session["events"], 1)
        ) + "\n\n"
    if session["files"]:
        ctx += "Files in memory:\n" + "\n".join(
            f"  FILE_{i}: {f['name']}"
            for i, f in enumerate(session["files"], 1)
        ) + "\n\n"
    if session.get("last_upload"):
        u = session["last_upload"]
        ctx += f"Last uploaded file: **{u['filename']}** — Link: {u['link']}\n\n"

    conv = "".join(
        f"{'User' if m['role']=='user' else 'Assistant'}: {m['content']}\n\n"
        for m in history[-6:]
    )

    prompt = f"{SYSTEM}\n\n{ctx}Conversation:\n{conv}Respond with JSON only."
    raw = ask_bedrock(prompt, max_tokens=500)

    decision = None
    try:
        raw_s = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw.strip(), flags=re.MULTILINE).strip()
        if raw_s.startswith("{"):
            decision = json.loads(raw_s)
        else:
            m = re.search(r'\{.*\}', raw_s, re.DOTALL)
            if m:
                decision = json.loads(m.group())
    except Exception:
        pass

    if not decision:
        decision = {"action": "answer", "message": raw}

    action = decision.get("action", "answer")
    if action not in {"tool", "answer", "clarify"} and "params" in decision:
        decision["tool"] = action
        decision["action"] = "tool"
        action = "tool"

    SEND_WORDS = ("send", "reply", "respond", "write back", "email them")
    if action == "tool" and decision.get("tool") in ("reply_to_email", "send_email"):
        if not any(w in user_message.lower() for w in SEND_WORDS):
            decision = {"action": "answer", "message":
                "It looks like you want to discuss this. What would you like to know?\n"
                "To send a reply, say: 'reply to this email saying...'"}
            action = "answer"

    tool_used = None
    if action == "tool":
        tool_used = decision.get("tool", "")
        params    = resolve_ids(decision.get("params", {}))
        brief     = decision.get("brief", tool_used)
        data      = call_tool(tool_used, params)
        update_session(tool_used, data)
        final     = format_result(tool_used, data)
    elif action == "clarify":
        final = decision.get("message", "Could you clarify?")
    else:
        final = decision.get("message", raw)

    history.append({"role": "assistant", "content": final})
    current_conv["turns"].append({
        "user": user_message, "agent": final,
        "time": datetime.now().strftime("%H:%M")
    })
    save_memory()

    return {
        "response": final,
        "tool_used": tool_used,
        "brief": decision.get("brief", ""),
    }


# ── API Endpoints ─────────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str
    token: str = ""  # Access token for authentication

# Pending action — holds send/reply waiting for user confirmation
_pending_action: dict = {}


@app.post("/chat")
async def chat_endpoint(req: ChatRequest):
    try:
        # Check access token if configured
        if ACCESS_TOKEN and req.token != ACCESS_TOKEN:
            raise HTTPException(status_code=401, detail="Unauthorized")

        msg = req.message.strip().lower()

        # User confirming a pending send/reply action
        if msg == "confirm" and _pending_action:
            action = _pending_action.copy()
            _pending_action.clear()
            data   = call_tool(action["tool"], action["params"])
            update_session(action["tool"], data)
            result = format_result(action["tool"], data)
            history.append({"role": "assistant", "content": result})
            current_conv["turns"].append({"user": "confirm", "agent": result, "time": datetime.now().strftime("%H:%M")})
            save_memory()
            return JSONResponse({"response": result, "tool_used": action["tool"], "brief": action.get("brief",""), "needs_confirm": False})

        # User cancelling
        if msg in ("cancel", "no", "abort") and _pending_action:
            _pending_action.clear()
            return JSONResponse({"response": "❌ Action cancelled.", "tool_used": None, "brief": "", "needs_confirm": False})

        result = process_message(req.message, _pending_action)
        return JSONResponse(result)
    except Exception as e:
        logger.error(f"Chat error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/upload")
async def upload_endpoint(
    file: UploadFile = File(...),
    folder_id: str = Form(default=""),
    folder_name: str = Form(default=""),
    token: str = Form(default="")
):
    """Upload a file to Google Drive."""
    try:
        # Auth check
        if ACCESS_TOKEN and token != ACCESS_TOKEN:
            raise HTTPException(status_code=401, detail="Unauthorized")

        content = await file.read()
        encoded = base64.b64encode(content).decode("utf-8")
        mime    = file.content_type or "application/octet-stream"

        # If folder_name provided, find its ID first
        target_folder_id = folder_id
        if folder_name and not folder_id:
            # Try to find folder by name via MCP
            folder_data = call_tool("list_files_in_folder", {"folder_name": folder_name, "max_results": 1})
            if folder_data.get("success") and folder_data.get("folder_id"):
                target_folder_id = folder_data["folder_id"]

        data = call_tool("upload_file_to_drive", {
            "filename": file.filename,
            "file_data_base64": encoded,
            "folder_id": target_folder_id,
            "mime_type": mime,
        })

        if data.get("success") and data.get("file_id"):
            file_link = f"https://drive.google.com/file/d/{data['file_id']}/view"
            # Store in session so agent can reference it
            session["last_upload"] = {
                "filename": file.filename,
                "file_id": data.get("file_id",""),
                "link": file_link
            }

        return JSONResponse({
            "success": data.get("success", False),
            "message": data.get("message", str(data)),
            "file_id": data.get("file_id", ""),
            "link": file_link,
            "filename": file.filename,
        })
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/transcribe")
async def transcribe_endpoint(
    audio: UploadFile = File(...),
    token: str = Form(default="")
):
    """Transcribe audio using browser speech result + Claude correction."""
    # This endpoint now just does AI correction of browser speech text
    # The actual transcription happens in the browser via Web Speech API
    try:
        if ACCESS_TOKEN and token != ACCESS_TOKEN:
            raise HTTPException(status_code=401, detail="Unauthorized")

        # Read the "audio" which is actually the raw browser transcript text
        text_bytes = await audio.read()
        raw_text = text_bytes.decode("utf-8").strip()

        if not raw_text:
            return JSONResponse({"success": False, "error": "No text provided"})

        # Use Claude to fix transcription errors
        # Common errors: resume→redmi, folder names, technical terms
        corrected = ask_bedrock(
            f"Fix speech-to-text transcription errors in this text. "
            f"Context: user is talking to an AI assistant that manages Gmail, Google Drive, and Google Calendar. "
            f"Common corrections needed: 'redmi'→'resume', fix obvious word errors, keep meaning intact. "
            f"Return ONLY the corrected text, nothing else.\n\nText: {raw_text}",
            max_tokens=200
        )

        return JSONResponse({"success": True, "text": corrected.strip()})

    except Exception as e:
        logger.error(f"Transcribe error: {e}")
        return JSONResponse({"success": False, "error": str(e)})


@app.get("/auth-check")
async def auth_check():
    return JSONResponse({"requires_token": bool(ACCESS_TOKEN)})


@app.post("/clear")
async def clear_session():
    history.clear()
    session["emails"].clear()
    session["events"].clear()
    session["files"].clear()
    return JSONResponse({"success": True})


@app.get("/history")
async def get_history():
    return JSONResponse({"conversations": past_convs[-MAX_MEMORY:]})


@app.get("/", response_class=HTMLResponse)
async def serve_ui():
    html_path = Path(__file__).parent.parent / "static" / "index.html"
    if html_path.exists():
        return HTMLResponse(html_path.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>UI not found. Place index.html in static/</h1>")


if __name__ == "__main__":
    uvicorn.run("src.ui_server:app", host="0.0.0.0", port=5000, reload=True, reload_excludes=["chat_memory.json", "token.json"])
