# Personal AI Agent — MCP Server

A conversational AI assistant that controls your Gmail, Google Drive, and Google Calendar through natural language. Type or speak your instructions — the agent executes real actions on your Google Workspace.

---

## ⚠️ Important Limitations

### 1. Works Only for Authorized Google Account
This agent is tied to a **specific Google Cloud project and OAuth credentials**. It only works for the Google account that was used during OAuth setup (`iamimranrafique@gmail.com`).

To use it with a different Google account, you must:
- Create your own Google Cloud project
- Enable Gmail, Drive, and Calendar APIs
- Download your own `credentials.json`
- Complete the OAuth flow with your account
- Set `GOOGLE_LOGIN_HINT` in `.env` to your email

### 2. Secrets Not Included
The following files are **excluded from this repository** and must be provided by you:
```
.env                    ← your credentials and settings
credentials.json        ← Google OAuth Desktop app credentials
token.json              ← cached OAuth token (auto-generated on first login)
client_secret_*.json    ← original Google client secret file
chat_memory.json        ← your conversation history
```

### 3. AWS Bedrock Required
The AI brain uses **Amazon Bedrock (Claude Haiku 4.5)**. You need:
- An AWS account with Bedrock access
- IAM user with `AmazonBedrockFullAccess`
- AWS Access Key ID and Secret Access Key

### 4. Access Token Protected
The web UI requires a personal access token set in `.env`:
```
ACCESS_TOKEN=your_secret_token
```
Without this, no one can use the agent even if they find the URL.

---

## What This Agent Can Do

### 📧 Gmail
- Read, search, and filter emails (all 4000+ emails)
- Show email body, summarize with AI
- Send emails and replies (with confirmation)
- Mark as read/unread, move to labels
- Save email attachments to Google Drive
- Classify email intent (interested, meeting request, etc.)
- Detect unreplied emails
- Generate contextual AI replies with iterative improvement

### 💾 Google Drive
- List files and folders
- Search files by name or content (AI-powered)
- Read PDF, DOCX, Google Docs
- Upload files via chat UI
- Make files public and get shareable links
- Save email attachments directly to Drive folders

### 📅 Google Calendar
- Create events with reminders (Pakistan Standard Time)
- List upcoming events
- Delete events

### 🧠 AI & Memory (Phase 1)
- Long-term memory with FAISS vector store
- Email intent classification
- Contextual reply generation with iterative improvement
- Multi-step task planning
- Learn from conversations

---

## Architecture

```
Browser Chat UI (port 5000)
        ↓
Claude Haiku 4.5 (Amazon Bedrock) — understands intent
        ↓
MCP Server (port 8000) — executes actions
        ↓
Gmail API / Drive API / Calendar API (Google Cloud)
```

---

## Setup Instructions

### 1. Clone the repository
```bash
git clone https://github.com/YOUR_USERNAME/personal-ai-agent.git
cd personal-ai-agent
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```
Or:
```bash
pip install mcp[cli] google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client python-dotenv boto3 pypdf python-docx fastapi uvicorn python-multipart httpx pytz faiss-cpu
```

### 3. Set up Google Cloud (one-time)
1. Go to [console.cloud.google.com](https://console.cloud.google.com)
2. Create a new project
3. Enable: **Gmail API**, **Google Drive API**, **Google Calendar API**
4. Go to **APIs & Services → Credentials**
5. Create **OAuth 2.0 Client ID** → Application type: **Desktop app**
6. Download the JSON → save as `credentials.json` in project root
7. Go to **OAuth consent screen → Audience → Add test users** → add your Gmail

### 4. Set up AWS Bedrock (one-time)
1. Go to [console.aws.amazon.com](https://console.aws.amazon.com)
2. Create IAM user with `AmazonBedrockFullAccess`
3. Create access keys for the user
4. Go to **Amazon Bedrock → Model access** → enable **Claude Haiku 4.5**

### 5. Configure environment
```bash
cp .env.example .env
```
Edit `.env` and fill in:
```env
GOOGLE_CREDENTIALS_JSON=./credentials.json
GOOGLE_LOGIN_HINT=your.email@gmail.com
YOUR_NAME=Your Full Name
AWS_ACCESS_KEY_ID=AKIA...
AWS_SECRET_ACCESS_KEY=...
BEDROCK_REGION=us-east-1
BEDROCK_MODEL_ID=us.anthropic.claude-haiku-4-5-20251001-v1:0
ACCESS_TOKEN=your_secret_password
TIMEZONE=Asia/Karachi
```

### 6. First-time Google authentication
```bash
python test_server.py auth
```
A browser window opens → log in with your Google account → approve permissions → `token.json` is saved automatically.

---

## Running the Agent

**Terminal 1 — MCP Server:**
```bash
python -m src.server
```

**Terminal 2 — Web UI:**
```bash
python -m src.ui_server
```

**Open browser:** `http://localhost:5000`

**Login** with your `ACCESS_TOKEN` from `.env`

---

## Project Structure

```
personal-ai-agent/
├── src/
│   ├── agents/
│   │   ├── email_agent.py       # Email intent classification, reply generation
│   │   ├── planner_agent.py     # Multi-step task planning
│   │   ├── decision_agent.py    # Risk assessment, next action suggestions
│   │   ├── memory_agent.py      # Long-term memory management
│   │   └── orchestrator_agent.py # Multi-agent coordination
│   ├── memory/
│   │   ├── vector_store.py      # FAISS vector store for long-term memory
│   │   └── session_memory.py    # Short-term session state
│   ├── auth.py                  # Google OAuth with token caching
│   ├── bedrock_handler.py       # Amazon Bedrock (Claude) integration
│   ├── calendar_handler.py      # Google Calendar API
│   ├── config.py                # Environment configuration
│   ├── drive_handler.py         # Google Drive API
│   ├── gmail_handler.py         # Gmail API
│   ├── server.py                # MCP server — 30+ tools
│   └── ui_server.py             # Web UI server (FastAPI)
├── static/
│   └── index.html               # Chat UI (voice + text)
├── chat.py                      # Terminal chat interface
├── test_server.py               # Test suite
├── .env.example                 # Environment template
├── .gitignore                   # Excludes secrets
└── pyproject.toml               # Dependencies
```

---

## Cost

| Service | Cost |
|---|---|
| Google APIs (Gmail, Drive, Calendar) | **$0** — free for personal use |
| Amazon Bedrock (Claude Haiku 4.5) | **~$2-5/month** at personal usage |
| AWS IAM | **$0** |
| **Total** | **~$2-5/month** |

---

## Future Integrations (Planned)

The MCP architecture makes it easy to add new platforms:
- **Slack** — read/send messages, search conversations
- **WhatsApp** — send/receive messages via Twilio
- **Notion** — read/write pages, create tasks
- **Trello/Jira** — task management
- **HubSpot/Salesforce** — CRM integration
- **GitHub** — issues, PRs, repositories
- **Zoom** — create meetings, get recordings

---

## Security Notes

- `credentials.json`, `token.json`, and `.env` are in `.gitignore` — never committed
- The web UI requires `ACCESS_TOKEN` — unauthorized users cannot access it
- Send/reply actions require explicit confirmation before executing
- Delete operations move to Trash only (recoverable) — permanent delete is disabled
- OAuth token is stored locally and never sent to third parties

---

## License

MIT

## References

- [Model Context Protocol](https://modelcontextprotocol.io/)
- [Google Drive API](https://developers.google.com/drive/api/guides/about-sdk)
- [Gmail API](https://developers.google.com/gmail/api/guides)
- [Google Calendar API](https://developers.google.com/calendar/api/guides/overview)
- [Amazon Bedrock](https://aws.amazon.com/bedrock/)
