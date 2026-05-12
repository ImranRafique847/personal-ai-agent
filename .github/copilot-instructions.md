<!-- Use this file to provide workspace-specific custom instructions to Copilot -->

# Personal AI Agent MCP Server - Development Guide

## Project Overview
A Python MCP (Model Context Protocol) server for personal AI email management, Google Drive integration, and calendar alerts.

## Technology Stack
- **Language**: Python 3.11+
- **Framework**: FastMCP (Model Context Protocol)
- **APIs**: Google Gmail, Drive, and Calendar
- **Transport**: Streamable HTTP (MCP)

## Setup Instructions

### 1. Python Environment
- Required: Python 3.11 or higher
- Use `uv` for dependency management: `uv add [package-name]`
- Or use `pip`: `pip install -r requirements.txt`

### 2. Google API Setup
- Create a Google Cloud project
- Enable Gmail, Drive, and Calendar APIs
- Download OAuth 2.0 credentials as `credentials.json`
- Place in project root before running

### 3. Dependencies
Install with: `uv add "mcp[cli]" google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client python-dotenv`

## Project Structure
```
src/
├── server.py          - Main MCP server with tools
├── auth.py            - Google API authentication
├── config.py          - Configuration management
├── gmail_handler.py   - Gmail operations
├── drive_handler.py   - Drive operations
├── calendar_handler.py - Calendar operations
└── __init__.py
```

## Running the Server

### Development Mode
```bash
python -m src.server
# OR
uv run mcp dev src/server.py
```

### Testing with MCP Inspector
```bash
npx -y @modelcontextprotocol/inspector
# Connect to http://localhost:8000/mcp
```

## Available Tools
1. `initialize_agent` - Authenticate with Google APIs
2. `read_emails` - Get emails from inbox
3. `get_email_summary` - Daily email summary
4. `detect_resumes_in_emails` - Find resume attachments
5. `upload_resume` - Upload file to Google Drive
6. `create_calendar_alert` - Create calendar event
7. `list_upcoming_events` - List calendar events

## Key Files
- [README.md](../README.md) - Full documentation
- [pyproject.toml](../pyproject.toml) - Dependencies and project config
- [.env.example](../.env.example) - Environment variables template
- [.vscode/mcp.json](mcp.json) - VS Code MCP server configuration

## Development Best Practices
1. Keep handlers modular in separate files
2. Use logging for debugging
3. Handle Google API errors gracefully
4. Test with MCP Inspector before production
5. Never commit credentials.json

## Next Steps
- [ ] Download credentials.json from Google Cloud Console
- [ ] Copy .env.example to .env
- [ ] Install Python extension in VS Code
- [ ] Run initialize_agent tool first
- [ ] Test with MCP Inspector
- [ ] Build frontend chat interface
- [ ] Add AWS voice integration

## Troubleshooting
- **Import errors**: Run `uv add [missing-package]`
- **Authentication fails**: Check credentials.json is in root
- **No Gmail access**: Verify Gmail API is enabled in GCP
- **Port already in use**: Change SERVER_PORT in .env
