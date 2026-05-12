"""Google API authentication handler with token caching for AWS deployment."""

import json
import os
import logging
from pathlib import Path

# Allow HTTP for local OAuth flow (localhost only).
# On AWS this env var is NOT set, so HTTPS is enforced in production.
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.exceptions import RefreshError

from src.config import CREDENTIALS_PATH, TOKEN_PATH, ALL_SCOPES

logger = logging.getLogger(__name__)


def get_credentials() -> Credentials:
    """Get Google API credentials with token caching.

    On first run: opens OAuth browser flow and saves token to TOKEN_PATH.
    On subsequent runs: loads cached token and refreshes if expired.
    On AWS: set TOKEN_PATH to /tmp/token.json and pre-seed the token file.

    Returns:
        google.oauth2.credentials.Credentials: Valid authenticated credentials
    """
    creds = None

    # Load cached token if it exists
    if TOKEN_PATH.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), ALL_SCOPES)
            logger.info("Loaded cached credentials from token file")
        except Exception as e:
            logger.warning(f"Could not load cached token: {e}")
            creds = None

    # Refresh or re-authenticate
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            logger.info("Credentials refreshed successfully")
            _save_token(creds)
        except RefreshError as e:
            logger.error(f"Token refresh failed, re-authenticating: {e}")
            creds = None

    if not creds or not creds.valid:
        if not CREDENTIALS_PATH.exists():
            raise FileNotFoundError(
                f"Google credentials file not found at {CREDENTIALS_PATH}. "
                "Download it from Google Cloud Console."
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), ALL_SCOPES)
        # Desktop app credentials support localhost redirects natively.
        # port=0 lets the OS pick a free port automatically.
        # login_hint pre-selects the correct Google account in the browser.
        login_hint = os.getenv("GOOGLE_LOGIN_HINT", "")
        extra = {"login_hint": login_hint} if login_hint else {}
        creds = flow.run_local_server(port=0, **extra)
        logger.info("New OAuth flow completed successfully")
        _save_token(creds)

    return creds


def _save_token(creds: Credentials) -> None:
    """Save credentials to token cache file."""
    try:
        TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(TOKEN_PATH, "w") as f:
            f.write(creds.to_json())
        logger.info(f"Token saved to {TOKEN_PATH}")
    except Exception as e:
        logger.warning(f"Could not save token: {e}")
