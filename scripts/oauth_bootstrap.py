"""One-time OAuth consent for the Gmail sandbox mailbox.

Run this by hand, once, on a machine with a browser:

    python scripts/oauth_bootstrap.py

A browser window opens. Sign in AS THE MAILBOX YOU'RE TESTING AGAINST, approve the
requested scopes, and this writes token.json to the repo root.

The server never runs this. It only reads the token.json produced here.
"""

from __future__ import annotations

import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

# Import the single source of truth for scopes so this can never drift
# from what the server expects.
from email_mcp.auth.google_oauth import SCOPES
from email_mcp.config import Settings


def main() -> int:
    settings = Settings()
    creds_file = settings.google_credentials_file
    token_file = settings.google_token_file

    if not creds_file.exists():
        print(
            f"ERROR: {creds_file} not found.\n"
            f"Download the OAuth client (Desktop app) from Google Auth "
            f"Platform -> Clients and save it as credentials.json at the repo root.",
            file=sys.stderr,
        )
        return 1

    print("Requesting these scopes:")
    for scope in SCOPES:
        print(f"  - {scope}")
    print("\nA browser window will open. Sign in as the SANDBOX/throwaway mailbox.\n")

    flow = InstalledAppFlow.from_client_secrets_file(str(creds_file), SCOPES)
    # port=0 lets the OS pick a free port for the local redirect listener.
    creds = flow.run_local_server(port=0)

    token_file.write_text(creds.to_json())
    print(f"\nSuccess. Token written to {token_file}")
    print("This file is gitignored.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())