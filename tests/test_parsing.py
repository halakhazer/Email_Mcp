"""Tests for Gmail MIME parsing, pure, no network."""

from __future__ import annotations

from email_mcp.providers.gmail import parsing
from fixtures.gmail_payloads import (
    HTML_ONLY_MESSAGE,
    MULTIPART_MESSAGE,
    PLAIN_TEXT_MESSAGE,
)


def test_plain_text_body():
    body = parsing.extract_body(PLAIN_TEXT_MESSAGE["payload"])
    assert "plain text email" in body
    assert "Second line" in body


def test_html_only_body_is_converted():
    body = parsing.extract_body(HTML_ONLY_MESSAGE["payload"])
    # html2text strips tags; the text content survives, the tags do not.
    assert "Hello there" in body
    assert "<p>" not in body
    assert "<html>" not in body


def test_multipart_prefers_plain_over_html():
    body = parsing.extract_body(MULTIPART_MESSAGE["payload"])
    assert "Plain version" in body
    assert "HTML version" not in body


def test_extract_headers_is_case_insensitive():
    headers = parsing.extract_headers(PLAIN_TEXT_MESSAGE["payload"])
    assert headers["from"] == "Alice <alice@example.com>"
    assert headers["subject"] == "Hello"


def test_parse_addresses_handles_multiple_and_display_names():
    addrs = parsing.parse_addresses("bob@example.com, Dave <dave@example.com>")
    assert addrs == ["bob@example.com", "dave@example.com"]


def test_parse_addresses_empty():
    assert parsing.parse_addresses("") == []


def test_is_unread_reads_labels():
    assert parsing.is_unread(PLAIN_TEXT_MESSAGE) is True
    assert parsing.is_unread(HTML_ONLY_MESSAGE) is False


def test_decode_b64url_handles_missing_padding():
    import base64

    raw = base64.urlsafe_b64encode(b"hello world").decode().rstrip("=")
    assert parsing.decode_b64url(raw) == "hello world"


def test_extract_body_never_raises_on_empty():
    assert parsing.extract_body({}) == ""

def test_extract_attachments():
    atts = parsing.extract_attachments(MULTIPART_MESSAGE["payload"])
    assert len(atts) == 1
    assert atts[0]["filename"] == "report.pdf"
    assert atts[0]["mime_type"] == "application/pdf"
    assert atts[0]["size_bytes"] == 12345


def test_no_attachments_on_plain_message():
    atts = parsing.extract_attachments(PLAIN_TEXT_MESSAGE["payload"])
    assert atts == []