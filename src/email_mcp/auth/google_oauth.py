"""Google OAuth token management for the Gmail MCP server.

Responsibilities:
  * Load a previously authorized token from disk.
  * Detect when the access token is expired and refresh it using the
    refresh token, WITHOUT triggering a new browser consent.
  * Persist the refreshed token back to disk so the refresh happens
    at most once per expiry window, not on every call.

This module deliberately does NOT perform the interactive consent flow.
That lives in scripts/oauth_bootstrap.py and runs once, by hand. By the
time the server imports this module, token.json is expected to exist.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from email_mcp.errors import AuthError

logger = logging.getLogger(__name__)

# Keep in sync with scripts/oauth_bootstrap.py and Google Auth Platform -> Data Access.
SCOPES: list[str] = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]


class AuthNotBootstrapped(AuthError):
    """token.json is missing, the one-time consent flow has not been run."""


class TokenStore:
    """Loads Gmail OAuth credentials, refreshing and persisting as needed.

    Thread-safe: a lock guards the refresh-and-persist section so two
    concurrent tool calls can't both refresh and race on the file write.
    """

    def __init__(self, credentials_file: Path, token_file: Path) -> None:
        self._credentials_file = Path(credentials_file)
        self._token_file = Path(token_file)
        self._lock = threading.Lock()

    def load(self) -> Credentials:
        """Read token.json into a Credentials object.

        Raises:
            AuthNotBootstrapped: if token.json does not exist yet.
            AuthError: if token.json exists but is malformed.
        """
        if not self._token_file.exists():
            raise AuthNotBootstrapped(
                f"No token at {self._token_file}. "
                f"Run: python scripts/oauth_bootstrap.py"
            )
        try:
            return Credentials.from_authorized_user_file(
                str(self._token_file), SCOPES
            )
        except (ValueError, KeyError) as exc:
            raise AuthError(
                f"token.json at {self._token_file} is malformed: {exc}. "
                f"Delete it and re-run scripts/oauth_bootstrap.py."
            ) from exc

    def get_valid_credentials(self) -> Credentials:
        """Return credentials guaranteed valid, refreshing if needed.

        Raises:
            AuthNotBootstrapped: if no token exists.
            AuthError: if the token is expired and cannot be refreshed
                (e.g. the refresh token was revoked or itself expired).
        """
        creds = self.load()

        if creds.valid:
            return creds

        with self._lock:
            # Re-load inside the lock: another thread may have refreshed
            # while we were waiting for it.
            creds = self.load()
            if creds.valid:
                return creds

            if creds.expired and creds.refresh_token:
                logger.info("Access token expired; refreshing.")
                try:
                    creds.refresh(Request())
                except RefreshError as exc:
                    raise AuthError(
                        "Token refresh failed, the refresh token may be "
                        "revoked or expired. Re-run scripts/oauth_bootstrap.py. "
                        f"({exc})"
                    ) from exc
                self._persist(creds)
                logger.info("Token refreshed and persisted.")
                return creds

            # Not valid, and we can't refresh it.
            raise AuthError(
                "Credentials are invalid and cannot be refreshed. "
                "Re-run scripts/oauth_bootstrap.py."
            )

    def _persist(self, creds: Credentials) -> None:
        """Write refreshed credentials back to token.json atomically.

        Writing to a temp file then replacing avoids leaving a truncated
        token.json if the process dies mid-write.
        """
        tmp = self._token_file.with_suffix(self._token_file.suffix + ".tmp")
        tmp.write_text(creds.to_json())
        tmp.replace(self._token_file)

    async def access_token(self) -> str:
        """Return a currently-valid bearer token string for the Gmail API."""
        return self.get_valid_credentials().token