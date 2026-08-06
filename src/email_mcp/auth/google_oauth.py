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

import asyncio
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
        self._cached_creds: Credentials | None = None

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

        Cached in memory after the first load or refresh, so most calls
        (the common case: still-valid token) never touch disk.

        Raises:
            AuthNotBootstrapped: if no token exists.
            AuthError: if the token is expired and cannot be refreshed
                (e.g. the refresh token was revoked or itself expired).
        """
        creds = self._cached_creds or self.load()

        if creds.valid:
            self._cached_creds = creds
            return creds

        with self._lock:
            # Another thread may have refreshed while we waited for the
            # lock; re-check the in-memory copy before touching disk again.
            creds = self._cached_creds or creds
            if creds.valid:
                self._cached_creds = creds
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
                self._cached_creds = creds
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
        creds = await asyncio.to_thread(self.get_valid_credentials)
        return creds.token