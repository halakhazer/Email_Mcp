"""Preflight check, verifies the environment is ready before you run the app.

    python scripts/doctor.py

Runs a series of checks and prints a clear fix for anything that's wrong,
so setup problems surface here instead of as a confusing error mid-run.
Exit code is 0 if everything passes, 1 otherwise.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
RESET = "\033[0m"


def ok(msg: str) -> None:
    print(f"{GREEN}[ok]{RESET}   {msg}")


def fail(msg: str, fix: str) -> None:
    print(f"{RED}[fail]{RESET} {msg}")
    print(f"       -> {fix}")


def warn(msg: str) -> None:
    print(f"{YELLOW}[warn]{RESET} {msg}")


# -- individual checks; each returns True on pass ---------------------------


def check_python() -> bool:
    v = sys.version_info
    if (v.major, v.minor) >= (3, 11):
        ok(f"Python {v.major}.{v.minor}.{v.micro}")
        return True
    fail(
        f"Python {v.major}.{v.minor} is too old.",
        "Use Python 3.11 or newer (py -3.11 -m venv .venv).",
    )
    return False


def check_imports() -> bool:
    missing = []
    for mod in ("fastmcp", "httpx", "google.auth", "langchain",
                "langchain_mcp_adapters", "pydantic_settings"):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if not missing:
        ok("Dependencies installed")
        return True
    fail(
        f"Missing packages: {', '.join(missing)}",
        'Run: pip install -r requirements.lock.txt && pip install -e ".[dev]"',
    )
    return False


def check_settings():
    """Load settings; return the object or None."""
    try:
        from email_mcp.config import settings
        ok("Configuration loaded (.env)")
        return settings
    except Exception as exc:  # noqa: BLE001 - report any failure
        fail(f"Could not load settings: {exc}",
             "Copy .env.example to .env and fill it in.")
        return None


def check_credentials(settings) -> bool:
    path = Path(settings.google_credentials_file)
    if path.exists():
        ok(f"credentials.json found ({path})")
        return True
    fail(
        "credentials.json not found.",
        "See README 'Authentication'. Option B: download your OAuth client "
        "(Desktop app) and save it as credentials.json at the repo root.",
    )
    return False


def check_token(settings) -> bool:
    path = Path(settings.google_token_file)
    if path.exists():
        ok(f"token.json found ({path})")
        return True
    fail(
        "token.json not found.",
        "Run: python scripts/oauth_bootstrap.py  (opens a browser for consent).",
    )
    return False


def check_llm_key(settings) -> bool:
    key = settings.llm_api_key
    provider = settings.llm_provider
    if not key:
        fail(
            f"No API key for provider {provider!r}.",
            f"Set {provider.upper()}_API_KEY in .env.",
        )
        return False
    if key.endswith("xxxxx") or "xxxx" in key:
        fail(
            "API key looks like the placeholder from .env.example.",
            f"Put your real {provider} key in .env.",
        )
        return False
    ok(f"LLM key configured ({provider})")
    return True


async def check_token_refresh(settings) -> bool:
    """Load credentials and force a validity check / refresh."""
    try:
        from email_mcp.auth.google_oauth import TokenStore
        store = TokenStore(settings.google_credentials_file,
                           settings.google_token_file)
        token = await store.access_token()
        if token:
            ok("Token is valid (refreshed if needed)")
            return True
        fail("Token could not be obtained.",
             "Re-run scripts/oauth_bootstrap.py.")
        return False
    except Exception as exc:  # noqa: BLE001 - report any failure
        fail(f"Token refresh failed: {exc}",
             "Re-run scripts/oauth_bootstrap.py.")
        return False


async def check_gmail(settings) -> bool:
    """Hit the Gmail profile endpoint to confirm end-to-end access."""
    try:
        import httpx

        from email_mcp.auth.google_oauth import TokenStore
        store = TokenStore(settings.google_credentials_file,
                           settings.google_token_file)
        token = await store.access_token()
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                "https://gmail.googleapis.com/gmail/v1/users/me/profile",
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code == 200:
            addr = resp.json().get("emailAddress", "?")
            ok(f"Gmail API reachable (mailbox: {addr})")
            return True
        fail(f"Gmail API returned {resp.status_code}.",
             "Check scopes and that the mailbox authorized the app.")
        return False
    except Exception as exc:  # noqa: BLE001 - report any failure
        fail(f"Could not reach Gmail: {exc}",
             "Check your network and credentials.")
        return False


async def main() -> int:
    print("Running preflight checks...\n")

    results = [check_python(), check_imports()]
    settings = check_settings()

    if settings is None:
        print("\nCannot continue without settings.")
        return 1

    results.append(check_credentials(settings))
    results.append(check_token(settings))
    results.append(check_llm_key(settings))

    # Only attempt live checks if the files exist.
    if Path(settings.google_token_file).exists():
        results.append(await check_token_refresh(settings))
        results.append(await check_gmail(settings))

    print()
    if all(results):
        print(f"{GREEN}All checks passed. Run: python -m email_agent.cli{RESET}")
        return 0
    print(f"{RED}Some checks failed — fix the items above and re-run.{RESET}")
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))