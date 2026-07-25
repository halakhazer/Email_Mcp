"""Tests for reply threading."""

from __future__ import annotations

import base64
from email import message_from_bytes

from email_mcp.providers.gmail import compose


def _decode_raw(raw: str):
    """Turn a base64url `raw` string back into an email.message for inspection."""
    padding = "=" * (-len(raw) % 4)
    return message_from_bytes(base64.urlsafe_b64decode(raw + padding))


ORIGINAL_HEADERS = {
    "from": "Sarah <sarah@example.com>",
    "to": "me@example.com",
    "cc": "team@example.com",
    "subject": "Q3 Budget Review",
    "message-id": "<original-msg-id@example.com>",
    "references": "<older-msg@example.com>",
}


def test_reply_sets_in_reply_to():
    raw = compose.build_reply(original_headers=ORIGINAL_HEADERS, body="Sure.")
    msg = _decode_raw(raw)
    assert msg["In-Reply-To"] == "<original-msg-id@example.com>"


def test_reply_references_chains_prior_and_current():
    raw = compose.build_reply(original_headers=ORIGINAL_HEADERS, body="Sure.")
    msg = _decode_raw(raw)
    refs = msg["References"]
    assert "<older-msg@example.com>" in refs
    assert "<original-msg-id@example.com>" in refs


def test_reply_subject_gets_re_prefix():
    raw = compose.build_reply(original_headers=ORIGINAL_HEADERS, body="Sure.")
    msg = _decode_raw(raw)
    assert msg["Subject"] == "Re: Q3 Budget Review"


def test_reply_subject_not_double_prefixed():
    headers = {**ORIGINAL_HEADERS, "subject": "Re: Already a reply"}
    raw = compose.build_reply(original_headers=headers, body="Ok.")
    msg = _decode_raw(raw)
    assert msg["Subject"] == "Re: Already a reply"


def test_reply_goes_to_original_sender():
    raw = compose.build_reply(original_headers=ORIGINAL_HEADERS, body="Sure.")
    msg = _decode_raw(raw)
    assert "sarah@example.com" in msg["To"]


def test_new_message_validates_recipients():
    import pytest

    from email_mcp.errors import ValidationError

    with pytest.raises(ValidationError):
        compose.build_new_message(to=["not-an-email"], subject="x", body="y")


def test_new_message_valid_recipient_ok():
    raw = compose.build_new_message(
        to=["good@example.com"], subject="Hi", body="Body"
    )
    msg = _decode_raw(raw)
    assert msg["To"] == "good@example.com"
    assert msg["Subject"] == "Hi"