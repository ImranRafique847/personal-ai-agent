#!/usr/bin/env python3
"""
Local test suite for the Personal AI Agent MCP server.

Three test modes:
  python test_server.py config    → Check config, credentials file, env vars
  python test_server.py auth      → Run Google OAuth + smoke-test all 3 APIs
  python test_server.py server    → Start server then test all MCP tools via HTTP

Run in order: config → auth → server
"""

import asyncio
import base64
import json
import sys
import os
import time
from pathlib import Path

# ── Helpers ───────────────────────────────────────────────────────────────────

GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
RESET  = "\033[0m"

def ok(msg):   print(f"  {GREEN}✓{RESET} {msg}")
def fail(msg): print(f"  {RED}✗{RESET} {msg}")
def info(msg): print(f"  {YELLOW}→{RESET} {msg}")
def header(msg): print(f"\n{CYAN}{'─'*55}\n  {msg}\n{'─'*55}{RESET}")


# ══════════════════════════════════════════════════════════════════════════════
# MODE 1 — Config check (no network, no auth)
# ══════════════════════════════════════════════════════════════════════════════

def test_config():
    """Verify environment variables and credential files are in place."""
    header("CONFIG CHECK")
    errors = 0

    # Load .env
    from dotenv import load_dotenv
    load_dotenv()
    ok(".env file loaded")

    # Check credentials file
    creds_path = Path(os.getenv("GOOGLE_CREDENTIALS_JSON", "credentials.json"))
    if creds_path.exists():
        ok(f"Credentials file found: {creds_path.name}")
        # Validate it's valid JSON with expected keys
        try:
            data = json.loads(creds_path.read_text())
            if "installed" in data or "web" in data:
                ok("Credentials file is valid OAuth2 format")
            else:
                fail("Credentials file missing 'installed' or 'web' key — wrong file type?")
                errors += 1
        except json.JSONDecodeError:
            fail("Credentials file is not valid JSON")
            errors += 1
    else:
        fail(f"Credentials file NOT found at: {creds_path}")
        info("Download it from Google Cloud Console → APIs & Services → Credentials")
        errors += 1

    # Check token cache
    token_path = Path(os.getenv("GOOGLE_TOKEN_PATH", "token.json"))
    if token_path.exists():
        ok(f"Cached token found: {token_path.name} (auth already done)")
    else:
        info("No cached token yet — first run will open browser for Google login")

    # Check Bedrock config
    region = os.getenv("BEDROCK_REGION", "")
    model  = os.getenv("BEDROCK_MODEL_ID", "")
    if region:
        ok(f"Bedrock region: {region}")
    else:
        info("BEDROCK_REGION not set — defaulting to us-east-1")

    if model:
        ok(f"Bedrock model: {model}")
    else:
        info("BEDROCK_MODEL_ID not set — defaulting to amazon.nova-lite-v1:0")

    # Check Drive folder
    folder = os.getenv("DRIVE_RESUME_FOLDER_ID", "")
    if folder:
        ok(f"Drive resume folder ID set: {folder}")
    else:
        info("DRIVE_RESUME_FOLDER_ID not set — uploads will go to Drive root")

    # Check imports
    print()
    info("Checking Python imports...")
    required = [
        ("mcp.server.fastmcp", "mcp"),
        ("googleapiclient.discovery", "google-api-python-client"),
        ("google_auth_oauthlib.flow", "google-auth-oauthlib"),
        ("dotenv", "python-dotenv"),
        ("boto3", "boto3"),
        ("httpx", "httpx"),
    ]
    for module, package in required:
        try:
            __import__(module)
            ok(f"{package}")
        except ImportError:
            fail(f"{package} not installed — run: pip install {package}")
            errors += 1

    print()
    if errors == 0:
        ok("All config checks passed — run 'python test_server.py auth' next")
    else:
        fail(f"{errors} issue(s) found — fix them before proceeding")
    return errors == 0


# ══════════════════════════════════════════════════════════════════════════════
# MODE 2 — Google Auth + live API smoke test
# ══════════════════════════════════════════════════════════════════════════════

def test_auth():
    """Run OAuth flow and smoke-test Gmail, Drive, and Calendar APIs."""
    header("GOOGLE AUTH + API SMOKE TEST")
    info("This will open a browser window for Google login on first run...")
    print()

    try:
        from src.auth import get_credentials
        creds = get_credentials()
        ok("Google OAuth completed successfully")
        ok(f"Token valid: {creds.valid}")
    except FileNotFoundError as e:
        fail(str(e))
        return False
    except Exception as e:
        fail(f"Auth failed: {e}")
        return False

    # Gmail
    print()
    info("Testing Gmail API...")
    try:
        from src.gmail_handler import GmailHandler
        gmail = GmailHandler(creds)
        emails = gmail.get_emails(query="", max_results=3)
        ok(f"Gmail API working — fetched {len(emails)} recent emails")
        if emails:
            e = emails[0]
            ok(f"  Sample: From '{e['sender']}' <{e['sender_email']}> — {e['subject'][:50]}")
    except Exception as e:
        fail(f"Gmail API error: {e}")

    # Drive
    print()
    info("Testing Drive API...")
    try:
        from src.drive_handler import DriveHandler
        drive = DriveHandler(creds)
        files = drive.list_files(max_results=3)
        ok(f"Drive API working — found {len(files)} files")
        if files:
            ok(f"  Sample: '{files[0]['name']}'")

        # Test search
        results = drive.search_files(keyword="test", max_results=3)
        ok(f"Drive search working — {len(results)} results for 'test'")

        # Test last added file
        last = drive.get_last_added_file()
        if last:
            ok(f"Last added file: '{last['name']}' ({last.get('createdTime', '')[:10]})")
    except Exception as e:
        fail(f"Drive API error: {e}")

    # Calendar
    print()
    info("Testing Calendar API...")
    try:
        from src.calendar_handler import CalendarHandler
        from datetime import datetime, timedelta
        cal = CalendarHandler(creds)
        time_min = datetime.utcnow().isoformat() + "Z"
        time_max = (datetime.utcnow() + timedelta(days=7)).isoformat() + "Z"
        events = cal.list_events(time_min=time_min, time_max=time_max, max_results=3)
        ok(f"Calendar API working — {len(events)} events in next 7 days")
        if events:
            ok(f"  Next: '{events[0].get('summary', 'Untitled')}'")
    except Exception as e:
        fail(f"Calendar API error: {e}")

    # Bedrock (local mock — only tests if AWS creds are configured)
    print()
    info("Testing Bedrock (skipped if no AWS credentials configured locally)...")
    try:
        import boto3
        from botocore.exceptions import NoCredentialsError, ClientError
        client = boto3.client("bedrock-runtime", region_name=os.getenv("BEDROCK_REGION", "us-east-1"))
        # Just check the client initializes — don't make a real call to avoid cost
        ok("boto3 Bedrock client initialized")
        info("Bedrock calls will be tested on AWS — skipping live call locally to avoid cost")
    except Exception as e:
        info(f"Bedrock not configured locally (expected): {e}")
        info("Bedrock will work on AWS where IAM role provides credentials")

    print()
    ok("Auth + API smoke tests done — run 'python test_server.py server' next")
    return True


# ══════════════════════════════════════════════════════════════════════════════
# MODE 3 — Full MCP server test via HTTP
# ══════════════════════════════════════════════════════════════════════════════

class MCPClient:
    """Minimal MCP HTTP client for testing."""

    def __init__(self, base_url="http://localhost:8000"):
        self.base_url = base_url
        self.session_id = None
        self._req_id = 0

    def _next_id(self):
        self._req_id += 1
        return self._req_id

    async def initialize(self):
        import httpx
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                f"{self.base_url}/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0", "id": self._next_id(),
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "local-test", "version": "1.0"}
                    }
                }
            )
            self.session_id = r.headers.get("mcp-session-id")
            return r.json()

    async def list_tools(self):
        import httpx
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                f"{self.base_url}/mcp",
                headers={"Accept": "application/json, text/event-stream", "mcp-session-id": self.session_id or ""},
                json={"jsonrpc": "2.0", "id": self._next_id(), "method": "tools/list", "params": {}}
            )
            return r.json()

    async def call_tool(self, name, arguments=None):
        import httpx
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(
                f"{self.base_url}/mcp",
                headers={"Accept": "application/json, text/event-stream", "mcp-session-id": self.session_id or ""},
                json={
                    "jsonrpc": "2.0", "id": self._next_id(),
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments or {}}
                }
            )
            return r.json()


async def test_server():
    """Test all MCP tools against a running server."""
    header("MCP SERVER TOOL TESTS")
    info("Make sure the server is running: python -m src.server")
    print()

    import httpx

    # Wait for server to be ready
    info("Waiting for server at http://localhost:8000 ...")
    for attempt in range(10):
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                await client.get("http://localhost:8000/")
            break
        except Exception:
            if attempt == 9:
                fail("Server not reachable at http://localhost:8000")
                info("Start it with: python -m src.server")
                return False
            time.sleep(1)
    ok("Server is reachable")

    client = MCPClient()
    errors = 0

    # Initialize session
    print()
    info("Initializing MCP session...")
    try:
        result = await client.initialize()
        if "result" in result:
            ok(f"Session initialized (ID: {client.session_id})")
        else:
            fail(f"Init failed: {result}")
            errors += 1
    except Exception as e:
        fail(f"Could not connect: {e}")
        return False

    # List tools
    print()
    info("Listing tools...")
    try:
        result = await client.list_tools()
        tools = result.get("result", {}).get("tools", [])
        tool_names = [t["name"] for t in tools]
        expected = [
            "initialize_agent", "read_emails", "delete_emails",
            "search_drive_files", "upload_file_to_drive", "delete_drive_file",
            "get_last_drive_file", "create_calendar_event",
            "list_upcoming_events", "delete_calendar_event"
        ]
        for name in expected:
            if name in tool_names:
                ok(f"Tool registered: {name}")
            else:
                fail(f"Tool MISSING: {name}")
                errors += 1
    except Exception as e:
        fail(f"list_tools error: {e}")
        errors += 1

    # initialize_agent
    print()
    info("Testing initialize_agent...")
    try:
        result = await client.call_tool("initialize_agent", {})
        content = _extract_content(result)
        if content.get("success"):
            ok("initialize_agent → success")
        else:
            fail(f"initialize_agent failed: {content}")
            errors += 1
    except Exception as e:
        fail(f"initialize_agent error: {e}")
        errors += 1

    # read_emails (no summarize — avoids Bedrock call locally)
    print()
    info("Testing read_emails (summarize=false to skip Bedrock locally)...")
    try:
        result = await client.call_tool("read_emails", {"query": "", "max_results": 3, "summarize": False})
        content = _extract_content(result)
        if content.get("success"):
            ok(f"read_emails → {content.get('count', 0)} emails fetched")
            if content.get("emails"):
                e = content["emails"][0]
                ok(f"  Sample: From '{e['sender']}' — {e['subject'][:50]}")
        else:
            fail(f"read_emails failed: {content}")
            errors += 1
    except Exception as e:
        fail(f"read_emails error: {e}")
        errors += 1

    # search_drive_files
    print()
    info("Testing search_drive_files...")
    try:
        result = await client.call_tool("search_drive_files", {"keyword": "test", "max_results": 3})
        content = _extract_content(result)
        if content.get("success"):
            ok(f"search_drive_files → {content.get('count', 0)} files found")
        else:
            fail(f"search_drive_files failed: {content}")
            errors += 1
    except Exception as e:
        fail(f"search_drive_files error: {e}")
        errors += 1

    # get_last_drive_file (no summarize — avoids Bedrock)
    print()
    info("Testing get_last_drive_file (summarize=false)...")
    try:
        result = await client.call_tool("get_last_drive_file", {"summarize": False})
        content = _extract_content(result)
        if content.get("success"):
            f = content.get("file", {})
            ok(f"get_last_drive_file → '{f.get('name', 'N/A')}' ({f.get('created', '')[:10]})")
        else:
            fail(f"get_last_drive_file failed: {content}")
            errors += 1
    except Exception as e:
        fail(f"get_last_drive_file error: {e}")
        errors += 1

    # upload_file_to_drive — upload a small test text file
    print()
    info("Testing upload_file_to_drive (uploading a small test file)...")
    try:
        test_content = b"This is a test file uploaded by the local test suite."
        encoded = base64.b64encode(test_content).decode()
        result = await client.call_tool("upload_file_to_drive", {
            "filename": "agent_test_upload.txt",
            "file_data_base64": encoded,
            "mime_type": "text/plain"
        })
        content = _extract_content(result)
        if content.get("success"):
            ok(f"upload_file_to_drive → file ID: {content.get('file_id')}")
            # Clean up — delete the test file
            info("Cleaning up test file...")
            del_result = await client.call_tool("delete_drive_file", {"filename": "agent_test_upload.txt"})
            del_content = _extract_content(del_result)
            if del_content.get("success"):
                ok("delete_drive_file → test file cleaned up")
            else:
                info(f"Cleanup note: {del_content.get('message', del_content)}")
        else:
            fail(f"upload_file_to_drive failed: {content}")
            errors += 1
    except Exception as e:
        fail(f"upload_file_to_drive error: {e}")
        errors += 1

    # list_upcoming_events
    print()
    info("Testing list_upcoming_events...")
    try:
        result = await client.call_tool("list_upcoming_events", {"days": 7})
        content = _extract_content(result)
        if content.get("success"):
            ok(f"list_upcoming_events → {content.get('count', 0)} events in next 7 days")
        else:
            fail(f"list_upcoming_events failed: {content}")
            errors += 1
    except Exception as e:
        fail(f"list_upcoming_events error: {e}")
        errors += 1

    # create_calendar_event + delete it
    print()
    info("Testing create_calendar_event (creates then deletes a test event)...")
    try:
        from datetime import datetime, timedelta
        future_dt = (datetime.now() + timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)
        result = await client.call_tool("create_calendar_event", {
            "title": "Agent Test Event — DELETE ME",
            "date_time": future_dt.isoformat(),
            "description": "Created by local test suite",
            "reminder_minutes": 15
        })
        content = _extract_content(result)
        if content.get("success"):
            event_id = content.get("event_id")
            ok(f"create_calendar_event → event ID: {event_id}")
            # Clean up
            info("Cleaning up test event...")
            del_result = await client.call_tool("delete_calendar_event", {"event_id": event_id})
            del_content = _extract_content(del_result)
            if del_content.get("success"):
                ok("delete_calendar_event → test event cleaned up")
            else:
                fail(f"delete_calendar_event failed: {del_content}")
                errors += 1
        else:
            fail(f"create_calendar_event failed: {content}")
            errors += 1
    except Exception as e:
        fail(f"create_calendar_event error: {e}")
        errors += 1

    # Summary
    print()
    if errors == 0:
        ok(f"All MCP tool tests passed — server is ready for AWS deployment")
    else:
        fail(f"{errors} test(s) failed — check the errors above")

    return errors == 0


def _extract_content(mcp_response: dict) -> dict:
    """Extract the actual tool result from an MCP JSON-RPC response."""
    try:
        content = mcp_response.get("result", {}).get("content", [])
        if content and isinstance(content, list):
            text = content[0].get("text", "{}")
            return json.loads(text)
        return mcp_response.get("result", mcp_response)
    except Exception:
        return mcp_response


# ══════════════════════════════════════════════════════════════════════════════
# Entry point
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "config"

    if mode == "config":
        success = test_config()
        sys.exit(0 if success else 1)

    elif mode == "auth":
        success = test_auth()
        sys.exit(0 if success else 1)

    elif mode == "server":
        success = asyncio.run(test_server())
        sys.exit(0 if success else 1)

    else:
        print(f"Unknown mode: {mode}")
        print("Usage:")
        print("  python test_server.py config   # Check env + credentials")
        print("  python test_server.py auth     # Google OAuth + API smoke test")
        print("  python test_server.py server   # Full MCP tool tests (server must be running)")
        sys.exit(1)
