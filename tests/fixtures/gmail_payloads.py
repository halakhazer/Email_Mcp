"""Real-shaped Gmail API payloads for parsing tests.

Base64url-encoded bodies, built here so the fixtures are self-contained.
"""

from __future__ import annotations

import base64


def _b64(text: str) -> str:
    """Encode as Gmail does: url-safe base64, and strip padding to mimic the API."""
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


# A simple single-part plain-text message: body sits directly on payload.body.
PLAIN_TEXT_MESSAGE = {
    "id": "msg_plain",
    "threadId": "thread_1",
    "labelIds": ["INBOX", "UNREAD"],
    "snippet": "This is a plain text email",
    "internalDate": "1721811600000",  # 2024-07-24 in ms
    "payload": {
        "mimeType": "text/plain",
        "headers": [
            {"name": "From", "value": "Alice <alice@example.com>"},
            {"name": "To", "value": "bob@example.com"},
            {"name": "Subject", "value": "Hello"},
            {"name": "Date", "value": "Wed, 24 Jul 2024 09:00:00 +0000"},
        ],
        "body": {"data": _b64("This is a plain text email.\nSecond line.")},
    },
}

# HTML-only message: no text/plain part, body must be converted from HTML.
HTML_ONLY_MESSAGE = {
    "id": "msg_html",
    "threadId": "thread_2",
    "labelIds": ["INBOX"],
    "snippet": "HTML newsletter",
    "internalDate": "1721811600000",
    "payload": {
        "mimeType": "text/html",
        "headers": [
            {"name": "From", "value": "News <news@example.com>"},
            {"name": "To", "value": "bob@example.com"},
            {"name": "Subject", "value": "Newsletter"},
        ],
        "body": {"data": _b64("<html><body><h1>Title</h1><p>Hello there.</p></body></html>")},
    },
}

# Multipart/alternative: both plain and HTML parts; parser should prefer plain.
MULTIPART_MESSAGE = {
    "id": "msg_multi",
    "threadId": "thread_3",
    "labelIds": ["INBOX", "UNREAD"],
    "snippet": "Multipart message",
    "internalDate": "1721811600000",
    "payload": {
        "mimeType": "multipart/alternative",
        "headers": [
            {"name": "From", "value": "Carol <carol@example.com>"},
            {"name": "To", "value": "bob@example.com, dave@example.com"},
            {"name": "Cc", "value": "eve@example.com"},
            {"name": "Subject", "value": "Meeting"},
            {"name": "Message-ID", "value": "<original-msg-id@example.com>"},
        ],
        "body": {},  
        "parts": [
            {
                "mimeType": "text/plain",
                "headers": [],
                "body": {"data": _b64("Plain version of the meeting note.")},
            },
            {
                "mimeType": "text/html",
                "headers": [],
                "body": {"data": _b64("<p>HTML version of the meeting note.</p>")},
            },
            {
                "mimeType": "application/pdf",
                "filename": "report.pdf",
                "headers": [],
                "body": {"size": 12345, "attachmentId": "att1"},
            },
        ],
    },
}

# A list response: only ids, as messages.list actually returns.
LIST_RESPONSE = {
    "messages": [
        {"id": "msg_plain", "threadId": "thread_1"},
        {"id": "msg_multi", "threadId": "thread_3"},
    ],
    "nextPageToken": "next_page_abc",
    "resultSizeEstimate": 2,
}