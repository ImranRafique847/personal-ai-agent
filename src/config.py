"""Configuration management for the personal AI agent."""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Project directories
PROJECT_ROOT = Path(__file__).parent.parent

# Auth paths
CREDENTIALS_PATH = Path(os.getenv("GOOGLE_CREDENTIALS_JSON", str(PROJECT_ROOT / "credentials.json")))
TOKEN_PATH = Path(os.getenv("GOOGLE_TOKEN_PATH", str(PROJECT_ROOT / "token.json")))

# Server
SERVER_NAME = os.getenv("SERVER_NAME", "personal-ai-agent")
SERVER_HOST = os.getenv("SERVER_HOST", "localhost")
SERVER_PORT = int(os.getenv("SERVER_PORT", 8000))
DEBUG = os.getenv("DEBUG", "False").lower() == "true"
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# Email
EMAIL_CHECK_INTERVAL = int(os.getenv("EMAIL_CHECK_INTERVAL", 300))
SUMMARY_TIME = os.getenv("SUMMARY_TIME", "08:00")

# Drive
DRIVE_RESUME_FOLDER_ID = os.getenv("DRIVE_RESUME_FOLDER_ID", "")

# Calendar
CALENDAR_ID = os.getenv("CALENDAR_ID", "primary")
TIMEZONE     = os.getenv("TIMEZONE", "Asia/Karachi")
YOUR_NAME    = os.getenv("YOUR_NAME", "Imran Rafique")  # Pakistan Standard Time (GMT+5)

# AWS Bedrock
BEDROCK_REGION = os.getenv("BEDROCK_REGION", "us-east-1")
# Amazon Nova Lite — cheapest, fast, great for summaries
# Swap to "anthropic.claude-3-haiku-20240307-v1:0" for higher quality
BEDROCK_MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")

# Google API scopes
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
DRIVE_SCOPES = [
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/drive",
]
CALENDAR_SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar",
]
ALL_SCOPES = GMAIL_SCOPES + DRIVE_SCOPES + CALENDAR_SCOPES
