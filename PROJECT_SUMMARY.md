# Personal AI Agent — Project Summary

## What Is This Project?

A personal AI assistant that you interact with through a chat interface (web browser or terminal). You type or speak natural language instructions, and the agent performs real actions on your Gmail, Google Drive, and Google Calendar — no manual clicking required.

**You talk to it like a person. It acts like a smart assistant.**

---

## How It Works (Architecture)

```
You (Browser Chat UI)
        ↓  type or speak
Claude Haiku 4.5 (Amazon Bedrock)
        ↓  understands intent, picks the right tool
MCP Server (Python, port 8000)
        ↓  executes the action
Gmail API / Drive API / Calendar API (Google Cloud)
        ↓  returns data
Claude formats the response
        ↓
You see the result in the chat
```

**Three servers run together:**
- `python -m src.server` → MCP server (port 8000) — handles all Google API calls
- `python -m src.ui_server` → Web UI (port 5000) — the chat interface you see in browser
- Amazon Bedrock (Claude Haiku 4.5) → AI brain — understands your instructions

---

## What You Can Do

### 📧 Gmail (11 capabilities)

| What you say | What happens |
|---|---|
| "show me my last 10 emails" | Lists recent emails with sender, email, subject, date, preview |
| "show me emails from Amal" | Searches all 4000+ emails by sender name |
| "show me emails from last hour" | Time-based filter (last 1-24 hours) |
| "show me unread emails" | Unread only |
| "show me emails with attachments" | Emails that have files |
| "find emails about job offers" | AI-powered concept search (scans 200 emails) |
| "show me the body of email 3" | Full email content |
| "summarize email 1" | AI summary |
| "send email to x@gmail.com saying..." | Sends email (asks confirm first) |
| "reply to email 2 saying..." | Replies in thread (asks confirm first) |
| "mark email 3 as read" | Marks read/unread |
| "move email to Work label" | Moves to Gmail label |
| "save attachment from this email to Resumes folder" | Downloads attachment → uploads to Drive |

### 💾 Google Drive (12 capabilities)

| What you say | What happens |
|---|---|
| "show me recent drive files" | Lists 10 most recently added files with links |
| "show me folders in my drive" | Lists all folders with names |
| "show files in Resumes folder" | Lists files inside a named folder |
| "find files named resume" | Searches by filename keyword |
| "find files about machine learning" | AI reads file content to find matches |
| "show files shared with me" | Files others shared with you |
| "show image files" | Filter by file type |
| "read this PDF file" | Extracts and shows text from PDF/DOCX/Google Doc |
| "summarize this file" | AI summary of file content |
| "upload this file to Resumes folder" | Upload via 📎 button |
| "create a folder called Projects" | Creates new folder |
| "make this file public and give me the link" | Makes file publicly accessible |

### 📅 Google Calendar (3 capabilities)

| What you say | What happens |
|---|---|
| "set a meeting on May 10 at 3pm called Team Sync" | Creates event with 30-min reminder |
| "show my events this week" | Lists upcoming events in PKT timezone |
| "delete event 2" | Deletes a calendar event |

---

## Key Technical Features

### Natural Language Understanding
- Uses **Claude Haiku 4.5** (Amazon Bedrock) — not rule-based, not keyword matching
- Understands context: "show me the body of that email" knows which email you mean
- Switches between Gmail/Drive/Calendar in the same conversation
- Remembers EMAIL_1, EMAIL_2... EVENT_1... FILE_1... across the conversation

### Session Memory
- Fetched emails stored as EMAIL_1, EMAIL_2... — reference them by number
- Fetched events stored as EVENT_1, EVENT_2...
- Last uploaded file remembered — "give me its link" works after upload
- Conversation history kept for last 6 turns (context window)

### Persistent Memory
- Last 10 conversations saved to `chat_memory.json`
- View history via 📋 History button in UI

### Voice Input
- Click 🎤 or hold Space to speak
- Browser speech API transcribes → Claude corrects errors ("redmi" → "resume")
- Text appears in input box for review before sending

### Security
- Password-protected UI (`ACCESS_TOKEN` in `.env`)
- Send/reply requires explicit confirmation (Confirm/Cancel buttons)
- Delete operations move to Trash only (recoverable 30 days) — permanent delete disabled
- Google OAuth token cached locally, never sent to third parties

### File Reading
- **PDF** — text extracted with pypdf
- **DOCX** — text extracted with python-docx
- **Google Docs** — exported as plain text
- **Images/scanned PDFs** — cannot extract text (limitation)

---

## Technology Stack

| Component | Technology |
|---|---|
| AI Brain | Claude Haiku 4.5 via Amazon Bedrock |
| MCP Server | Python + FastMCP |
| Web UI Server | Python + FastAPI + Uvicorn |
| Chat Frontend | HTML + JavaScript (no framework) |
| Gmail | Google Gmail API v1 |
| Drive | Google Drive API v3 |
| Calendar | Google Calendar API v3 |
| Authentication | Google OAuth 2.0 |
| PDF Reading | pypdf |
| DOCX Reading | python-docx |
| Timezone | Asia/Karachi (GMT+5, PKT) |

---

## Cost (Monthly)

| Service | Cost |
|---|---|
| Google APIs (Gmail, Drive, Calendar) | **$0** — free for personal use |
| Amazon Bedrock (Claude Haiku 4.5) | **~$2-5/month** at personal usage |
| AWS IAM | **$0** |
| Local hosting | **$0** |
| **Total** | **~$2-5/month** |

---

## How to Run

**Terminal 1:**
```bash
python -m src.server
```

**Terminal 2:**
```bash
python -m src.ui_server
```

**Browser:** `http://localhost:5000`
**Login:** token from `ACCESS_TOKEN` in `.env`

---

## Project Files

```
personal-ai-agent/
├── src/
│   ├── server.py          # MCP server — 25 tools for Gmail/Drive/Calendar
│   ├── ui_server.py       # Web UI server — chat interface backend
│   ├── gmail_handler.py   # Gmail API operations
│   ├── drive_handler.py   # Drive API operations
│   ├── calendar_handler.py # Calendar API operations
│   ├── bedrock_handler.py # Amazon Bedrock (Claude) integration
│   ├── auth.py            # Google OAuth with token caching
│   └── config.py          # Environment configuration
├── static/
│   └── index.html         # Chat UI (single page app)
├── chat.py                # Terminal chat interface (alternative to browser)
├── test_server.py         # Test suite for all MCP tools
├── .env                   # Your credentials and settings
└── chat_memory.json       # Saved conversation history
```

---

## What's Not Supported (Limitations)

- Permanent email delete (safety — only Trash)
- Reading scanned PDFs (images of documents need OCR)
- Editing existing Drive files
- Moving files between Drive folders
- Google Meet / video call creation
- Email scheduling (send later)
- Bulk operations on all 4000 emails at once (semantic search limited to 200)
