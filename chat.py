#!/usr/bin/env python3
"""
Personal AI Agent — Chat Interface
Routes all requests through the MCP server.

Start MCP server first:  python -m src.server
Then run:                python chat.py
"""

import json
import re
import sys
import os
import httpx
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

YOUR_NAME  = os.getenv("YOUR_NAME", "Imran Rafique")
YOUR_EMAIL = os.getenv("GOOGLE_LOGIN_HINT", "iamimranrafique@gmail.com")

from src.bedrock_handler import ask_bedrock

# ── MCP Client ────────────────────────────────────────────────────────────────

MCP_URL     = "http://localhost:8000/mcp"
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
        r = httpx.post(MCP_URL, json={"jsonrpc":"2.0","id":_next_id(),"method":method,"params":params},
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
        print("\n  [ERROR] MCP server not running. Start with: python -m src.server\n")
        sys.exit(1)
    except Exception as e:
        return {"error": str(e)}


def mcp_init() -> bool:
    r = mcp_request("initialize", {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "chat", "version": "1.0"}
    })
    return "result" in r


def call_tool(tool: str, params: dict) -> dict:
    """Call MCP tool, return parsed data dict."""
    r = mcp_request("tools/call", {"name": tool, "arguments": params})
    try:
        content = r.get("result", {}).get("content", [])
        if content:
            text = content[0].get("text", "")
            if text:
                return json.loads(text)
        if "error" in r:
            return {"success": False, "error": r["error"].get("message", str(r["error"]))}
        return {"success": True, "message": "Done."}
    except Exception as e:
        return {"success": False, "error": f"Parse error: {e}"}


# ── Session memory ────────────────────────────────────────────────────────────
# Stores last results so user can say "the first one", "that email", etc.

session = {
    "emails": [],   # [{id, sender, sender_email, to, to_email, subject, date}]
    "events": [],   # [{id, title, start}]
    "files":  [],   # [{id, name, link}]
}


def update_session(tool: str, data: dict):
    """Extract and store IDs from tool results for later reference."""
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
            {"id": e.get("id",""), "title": e.get("title","Untitled"),
             "start": e.get("start","")}
            for e in data["events"] if e.get("id")
        ]
    if "files" in data:
        session["files"] = [
            {"id": f.get("id",""), "name": f.get("name",""),
             "link": f.get("link","")}
            for f in data["files"] if f.get("id")
        ]


def resolve_ids(params: dict) -> dict:
    """Replace EMAIL_N / EVENT_N / FILE_N tokens with real IDs."""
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


# ── Generic result formatter ──────────────────────────────────────────────────
# No tool-specific logic. Bedrock formats the result naturally.

def format_result(tool: str, data: dict) -> str:
    """
    Generic formatter — converts any tool result to readable text.
    Uses Bedrock to intelligently present the data.
    """
    if not data.get("success", True):
        return f"Error: {data.get('error', 'Something went wrong.')}"

    # Remove internal fields
    clean = {k: v for k, v in data.items() if k not in ("success",)}

    if not clean or clean == {"message": "Done."}:
        return data.get("message", "Done.")

    # Simple cases — just a message
    if list(clean.keys()) == ["message"]:
        return clean["message"]

    # For email lists — format directly (fast, no Bedrock needed)
    if "emails" in clean and isinstance(clean["emails"], list):
        emails = clean["emails"]
        if not emails:
            return clean.get("message", "No emails found.")
        lines = []
        for i, e in enumerate(emails, 1):
            # Sent email: show To. Received: show From.
            my_email = YOUR_EMAIL
            if e.get("to_email") and e.get("sender_email","").lower() == my_email:
                contact = f"To: {e.get('to') or e.get('to_email','')} <{e.get('to_email','')}>"
            else:
                contact = f"From: {e.get('sender','')} <{e.get('sender_email','')}>"
            lines.append(
                f"{i}. {contact}\n"
                f"   Subject: {e.get('subject','(no subject)')}\n"
                f"   Date: {e.get('date','')[:25]}"
            )
        result = "\n\n".join(lines)
        if "summary" in clean:
            result = clean["summary"] + "\n\n" + result
        return result

    # For semantic search matches
    if "matches" in clean and isinstance(clean["matches"], list):
        matches = clean["matches"]
        if not matches:
            return clean.get("message", "No emails found.")
        lines = []
        for i, m in enumerate(matches, 1):
            lines.append(
                f"{i}. From: {m.get('sender','')} <{m.get('sender_email','')}>\n"
                f"   Subject: {m.get('subject','')}\n"
                f"   Date: {m.get('date','')[:25]}"
            )
        return f"Found {len(matches)} emails:\n\n" + "\n\n".join(lines)

    # For calendar events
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
                    display = dt.astimezone(pk_tz).strftime("%Y-%m-%d %I:%M %p PKT")
                else:
                    display = raw[:16]
            except Exception:
                display = raw[:16]
            lines.append(f"{i}. {e.get('title','Untitled')} | {display}")
        return "\n".join(lines)

    # For drive files
    if "files" in clean and isinstance(clean["files"], list):
        files = clean["files"]
        if not files:
            return clean.get("message", "No files found.")
        return "\n".join(
            f"{i}. {f.get('name','')} | {f.get('created','')[:10]} | {f.get('link','')}"
            for i, f in enumerate(files, 1)
        )

    # For single file (get_last_drive_file)
    if "file" in clean and isinstance(clean["file"], dict):
        f = clean["file"]
        result = (f"Name: {f.get('name','')}\n"
                  f"Added: {f.get('created','')[:10]}\n"
                  f"Link: {f.get('link','')}")
        if "summary" in clean:
            result += f"\n\nSummary:\n{clean['summary']}"
        return result

    # For email body
    if "body" in clean:
        if "summary" in clean:
            return f"Summary:\n{clean['summary']}"
        return (
            f"From: {clean.get('sender','')} <{clean.get('sender_email','')}>\n"
            f"Subject: {clean.get('subject','')}\n"
            f"Date: {clean.get('date','')}\n"
            f"Attachments: {', '.join(clean.get('attachments',[])) or 'None'}\n"
            f"{'─'*50}\n"
            f"{clean.get('body','')}"
        )

    # For deleted emails list
    if "deleted_emails" in clean:
        deleted = clean["deleted_emails"]
        lines = [f"  - {e.get('sender','')} | {e.get('subject','')}" for e in deleted]
        return f"{clean.get('message','')}\n" + "\n".join(lines)

    # Fallback — let Bedrock format it naturally
    prompt = (
        f"Convert this JSON data into a clean, readable plain text response for the user.\n"
        f"Be concise. No JSON, no code blocks.\n\n"
        f"{json.dumps(clean, indent=2)[:2000]}"
    )
    return ask_bedrock(prompt, max_tokens=400)


# ── Persistent memory ─────────────────────────────────────────────────────────

MEMORY_FILE  = Path("chat_memory.json")
MAX_MEMORY   = 10
past_convs   = json.loads(MEMORY_FILE.read_text(encoding="utf-8")) if MEMORY_FILE.exists() else []
current_conv = {"started": datetime.now().strftime("%Y-%m-%d %H:%M"), "turns": []}


def save_memory():
    convs = past_convs + [current_conv]
    MEMORY_FILE.write_text(
        json.dumps(convs[-MAX_MEMORY:], indent=2, ensure_ascii=False),
        encoding="utf-8"
    )


# ── Conversation history ──────────────────────────────────────────────────────

history = []

# ── System prompt ─────────────────────────────────────────────────────────────

SYSTEM = """You are a personal AI assistant controlling Gmail, Google Drive, and Google Calendar.

CORE RULE: Do exactly what the user asks. Nothing more. Never add summaries, suggestions, or extra content unless explicitly asked.

REFERENCING RESULTS:
- Use EMAIL_1, EMAIL_2 ... to reference emails from the current session
- Use EVENT_1, EVENT_2 ... for calendar events
- Use FILE_1, FILE_2 ... for drive files
- The system resolves these tokens to real IDs automatically
- Never invent IDs

MULTI-STEP REASONING:
When the user asks for something that requires finding an email first, do it in one step:
- "show me body of email sent to X" → use read_emails(query="to:X in:sent") first, NOT get_email_body
- "show me body of email from X" → use read_emails(query="from:X") first
- Only use get_email_body when you already have an email ID in session memory (EMAIL_1, EMAIL_2 etc.)
- If no emails are in memory yet, always fetch them first with read_emails

ANSWERING FROM CONTEXT:
If the user asks a question about content already shown in the conversation, answer directly using "answer" — do NOT call a tool again.
Examples:
- "what email address did they mention" → answer from email body already in conversation
- "what is the deadline" → answer from content already shown
- "what did they say about X" → answer from conversation history

GMAIL QUERY GUIDE:
- Any name or keyword → read_emails with that as query (Gmail searches all 4000+ emails)
- "in:sent" → sent emails
- "is:unread" → unread only (use ONLY if user says unread)
- "from:email@x.com" → from specific address
- "has:attachment" → emails with attachments
- "after:2026/04/01" → after a date
- "before:2026/04/01" → before a date
- Concept/idea (not a keyword) → semantic_search_emails
- NEVER add filters the user didn't ask for

TOOLS:
read_emails(query, max_results, summarize)
semantic_search_emails(concept, batch_size)
semantic_delete_emails(concept, batch_size)
delete_emails(query, max_results)
get_email_body(email_id, summarize)
send_email(to, subject, body)
reply_to_email(email_id, reply_text)
search_drive_files(keyword, max_results)
get_last_drive_file(summarize)
delete_drive_file(filename)
create_drive_folder(folder_name, parent_folder_id)
save_attachments_to_drive(email_ids, folder_id, folder_name)
upload_file_to_drive(filename, file_data_base64, folder_id, mime_type)
create_calendar_event(title, date_time, description, reminder_minutes, duration_hours)
list_upcoming_events(days)
delete_calendar_event(event_id)
initialize_agent()

WHEN TO USE EACH ACTION:
- "tool" → user wants to DO something with Gmail/Drive/Calendar
- "answer" → general knowledge, explaining content already fetched, or anything not requiring a tool call
- "clarify" → genuinely unclear request

SAFETY:
- Only call send_email or reply_to_email when user explicitly says "send", "reply", "respond"
- "talk about", "discuss", "what does this mean" → use "answer", never send anything
- When composing emails, always sign off with the user's real name (provided above), never use [Your Name]
- When replying to an email, use the full context of that email (subject, sender, body from conversation history) to write a relevant, context-aware reply

OUTPUT: raw JSON only, no markdown
{"action":"tool","tool":"TOOL_NAME","params":{},"brief":"one line"}
{"action":"answer","message":"plain text"}
{"action":"clarify","message":"what you need"}"""


# ── Chat ──────────────────────────────────────────────────────────────────────

def chat(user_message: str) -> str:
    history.append({"role": "user", "content": user_message})

    # Current time
    try:
        import pytz
        now = datetime.now(pytz.timezone("Asia/Karachi")).strftime("%Y-%m-%d %H:%M (%A) GMT+5")
    except Exception:
        now = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Session context
    ctx = f"Current date/time: {now}\n\n"
    if session["emails"]:
        ctx += "Emails in memory:\n" + "\n".join(
            f"  EMAIL_{i}: {e['sender']} <{e['sender_email']}>"
            + (f" → To: {e['to_email']}" if e.get('to_email') else "")
            + f" | {e['subject']}"
            for i, e in enumerate(session["emails"], 1)
        ) + "\n\n"
    if session["events"]:
        ctx += "Events in memory:\n" + "\n".join(
            f"  EVENT_{i}: {e['title']} | {e.get('start','')[:16]}"
            for i, e in enumerate(session["events"], 1)
        ) + "\n\n"
    if session["files"]:
        ctx += "Files in memory:\n" + "\n".join(
            f"  FILE_{i}: {f['name']}"
            for i, f in enumerate(session["files"], 1)
        ) + "\n\n"

    conv = "".join(
        f"{'User' if m['role']=='user' else 'Assistant'}: {m['content']}\n\n"
        for m in history[-6:]
    )

    prompt = f"{SYSTEM}\n\nYour name: {YOUR_NAME}\nYour email: {YOUR_EMAIL}\n\n{ctx}Conversation:\n{conv}Respond with JSON only."
    raw = ask_bedrock(prompt, max_tokens=800)

    # Parse JSON — handle all Nova Pro quirks
    decision = None
    try:
        raw_s = raw.strip()
        # Strip markdown code blocks
        raw_s = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw_s, flags=re.MULTILINE).strip()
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

    # Nova Pro fix: tool name in action field
    if action not in {"tool", "answer", "clarify"} and "params" in decision:
        decision["tool"] = action
        decision["action"] = "tool"
        action = "tool"

    # Safety: never send/reply without explicit instruction
    SEND_WORDS = ("send", "reply", "respond", "write back", "email them", "answer them")
    if action == "tool" and decision.get("tool") in ("reply_to_email", "send_email"):
        if not any(w in user_message.lower() for w in SEND_WORDS):
            decision = {"action": "answer", "message":
                "It looks like you want to discuss this. What would you like to know?\n"
                "If you want to send a reply, say: 'reply to this email saying...'"}
            action = "answer"

    if action == "tool":
        tool  = decision.get("tool", "")
        params = resolve_ids(decision.get("params", {}))
        brief  = decision.get("brief", tool)
        print(f"  [{brief}]\n")

        data   = call_tool(tool, params)
        update_session(tool, data)
        final  = format_result(tool, data)

    elif action == "clarify":
        final = decision.get("message", "Could you clarify?")
    else:
        msg = decision.get("message", raw)
        if isinstance(msg, str) and msg.strip().startswith("{"):
            try:
                inner = json.loads(msg)
                msg = inner.get("message", inner.get("text", msg))
            except Exception:
                pass
        final = msg

    history.append({"role": "assistant", "content": final})
    current_conv["turns"].append({
        "user": user_message,
        "agent": final,
        "time": datetime.now().strftime("%H:%M")
    })
    save_memory()
    return final


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print("Connecting to MCP server...")
    if not mcp_init():
        print("Failed. Start server with: python -m src.server")
        sys.exit(1)
    print("Connected.\n")

    print("=" * 55)
    print("  Personal AI Agent")
    print("  'quit' exit | 'clear' reset | 'history' past chats")
    print("=" * 55)
    if past_convs:
        print(f"  {len(past_convs)} past conversation(s) in memory")
    print()

    while True:
        try:
            user_input = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nGoodbye!")
            break

        if not user_input:
            continue
        if user_input.lower() in ("quit", "exit", "bye"):
            print("Goodbye!")
            break
        if user_input.lower() == "clear":
            history.clear()
            session["emails"].clear()
            session["events"].clear()
            session["files"].clear()
            session["last_upload"] = None
            print("Session cleared.\n")
            continue
        if user_input.lower() == "history":
            if not past_convs:
                print("No past conversations.\n")
            else:
                for i, c in enumerate(past_convs[-MAX_MEMORY:], 1):
                    print(f"\n── Conversation {i} — {c.get('started','')} ──")
                    for t in c.get("turns", []):
                        print(f"  [{t.get('time','')}] You: {t['user']}")
                        print(f"  [{t.get('time','')}] Agent: {t['agent'][:80]}{'...' if len(t['agent'])>80 else ''}")
                print()
            continue

        print()
        print(f"Agent: {chat(user_input)}")
        print()


if __name__ == "__main__":
    main()
