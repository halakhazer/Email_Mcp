"""Parse Gmail API message payloads into clean, readable data.

A Gmail `payload` is a recursive MIME tree. This module walks that tree and
pulls out the pieces the tools need, headers, a readable body, recipient
lists, without ever leaking the raw provider structure upward.

Payload shape:
    {
      "mimeType": "multipart/alternative",
      "headers": [{"name": "From", "value": "..."}, ...],
      "body": {"data": "<base64url>", "size": N},   # may be empty on containers
      "parts": [ {..nested MessagePart..}, ... ]     # only on container types
    }

Body data is base64url-encoded and may sit either directly on
payload.body.data (single-part messages) or on a nested part's body.data
(multipart). 
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from email.utils import getaddresses

import html2text

MAX_BODY_CHARS = 4000

_html_converter = html2text.HTML2Text()
_html_converter.ignore_links = False
_html_converter.body_width = 0  


def decode_b64url(data: str) -> str:
    """Decode a Gmail base64url body segment to a UTF-8 string.

    Gmail uses URL-safe base64 and often omits padding, so we re-add it.
    Undecodable bytes are replaced rather than raising, a slightly garbled
    body is better than a crashed tool.
    """
    if not data:
        return ""
    padding = "=" * (-len(data) % 4)
    raw = base64.urlsafe_b64decode(data + padding)
    return raw.decode("utf-8", errors="replace")


def walk_parts(payload: dict) -> Iterator[dict]:
    """Yield this part and every nested part, depth-first."""
    yield payload
    for part in payload.get("parts", []):
        yield from walk_parts(part)


def extract_headers(payload: dict) -> dict[str, str]:
    """Return a case-insensitive-keyed dict of the top-level headers.

    Keys are lowercased so lookups are predictable ('from', 'subject', ...).
    """
    result: dict[str, str] = {}
    for header in payload.get("headers", []):
        name = header.get("name", "").lower()
        if name:
            result[name] = header.get("value", "")
    return result


def _first_body_by_mime(payload: dict, mime_type: str) -> str | None:
    """Find the first part matching mime_type anywhere in the tree, decoded."""
    for part in walk_parts(payload):
        if part.get("mimeType") == mime_type:
            data = part.get("body", {}).get("data")
            if data:
                return decode_b64url(data)
    return None


def extract_body(payload: dict) -> str:
    """Extract a readable plain-text body from a message payload.

    Order of preference:
      1. text/plain anywhere in the tree.
      2. text/html anywhere, converted to readable text.
      3. body.data sitting directly on the payload (single-part message).
      4. empty string, never raise.

    The result is truncated to MAX_BODY_CHARS with a marker.
    """
    text = _first_body_by_mime(payload, "text/plain")

    if text is None:
        html = _first_body_by_mime(payload, "text/html")
        if html is not None:
            text = _html_converter.handle(html)

    if text is None:
        direct = payload.get("body", {}).get("data")
        text = decode_b64url(direct) if direct else ""

    text = text.strip()
    if len(text) > MAX_BODY_CHARS:
        text = text[:MAX_BODY_CHARS] + "\n\n[... body truncated ...]"

    return text

def extract_attachments(payload: dict) -> list[dict]:
    """Collect attachment metadata from a message payload.
 
    A part is an attachment if it has a non-empty filename. We return plain
    dicts (filename/mime_type/size_bytes) so this module stays free of model
    imports; the provider maps them to Attachment.
    """
    attachments: list[dict] = []
    for part in walk_parts(payload):
        filename = part.get("filename", "")
        if not filename:
            continue
        body = part.get("body", {})
        attachments.append(
            {
                "filename": filename,
                "mime_type": part.get("mimeType", "application/octet-stream"),
                "size_bytes": int(body.get("size", 0)),
            }
        )
    return attachments

def parse_addresses(header_value: str) -> list[str]:
    """Split a To/Cc header into a list of bare email addresses.

    'Sarah <s@x.com>, bob@y.com' -> ['s@x.com', 'bob@y.com'].
    getaddresses handles display names, quoting, and comma edge cases.
    """
    if not header_value:
        return []
    return [addr for _name, addr in getaddresses([header_value]) if addr]


def is_unread(message: dict) -> bool:
    """True if the message carries Gmail's UNREAD label."""
    return "UNREAD" in message.get("labelIds", [])