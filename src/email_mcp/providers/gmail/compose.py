"""Build RFC 2822 MIME messages for Gmail's messages.send endpoint."""

from __future__ import annotations

import base64
import re
from email.message import EmailMessage
from email.utils import parseaddr

from email_mcp.errors import ValidationError

# Pragmatic address check, not full RFC 5322, but catches the common
# mistakes (missing @, spaces, empty local/domain) without rejecting valid
# addresses. 
_ADDR_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_recipients(addresses: list[str]) -> list[str]:
    """Return cleaned addresses, or raise ValidationError on a bad one."""
    if not addresses:
        raise ValidationError("At least one recipient is required.")
    cleaned: list[str] = []
    for addr in addresses:
        # parseaddr tolerates "Name <addr>" and returns the bare address.
        _name, bare = parseaddr(addr)
        if not bare or not _ADDR_RE.match(bare):
            raise ValidationError(f"Invalid recipient address: {addr!r}")
        cleaned.append(bare)
    return cleaned


def _encode(msg: EmailMessage) -> str:
    """base64url-encode a MIME message for the Gmail `raw` field."""
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def build_new_message(
    *, to: list[str], subject: str, body: str, cc: list[str] | None = None
) -> str:
    """Build a fresh message. Returns base64url `raw`."""
    to_clean = validate_recipients(to)
    cc_clean = validate_recipients(cc) if cc else []

    msg = EmailMessage()
    msg["To"] = ", ".join(to_clean)
    if cc_clean:
        msg["Cc"] = ", ".join(cc_clean)
    msg["Subject"] = subject
    msg.set_content(body)
    return _encode(msg)


def build_reply(
    *,
    original_headers: dict[str, str],
    body: str,
    reply_all: bool = False,
    self_address: str | None = None,
) -> str:
    """Build a threaded reply to an existing message.

    Args:
        original_headers: lowercased headers of the message being replied to
            (from parsing.extract_headers), needs 'from', 'subject',
            'message-id', and optionally 'references', 'to', 'cc'.
        body: the reply text.
        reply_all: if True, also Cc everyone on the original (minus self).
        self_address: the mailbox's own address, excluded from reply-all.

    Returns:
        base64url `raw` string. The provider still sets threadId separately.
    """
    original_from = original_headers.get("from", "")
    _name, reply_to_addr = parseaddr(original_from)
    if not reply_to_addr:
        raise ValidationError("Cannot reply: original message has no sender.")

    to_clean = validate_recipients([reply_to_addr])

    msg = EmailMessage()
    msg["To"] = ", ".join(to_clean)

    if reply_all:
        # Everyone on original To + Cc, minus the reply target and ourselves.
        from email.utils import getaddresses

        others = getaddresses(
            [original_headers.get("to", ""), original_headers.get("cc", "")]
        )
        cc = [
            addr
            for _n, addr in others
            if addr
            and addr != reply_to_addr
            and (self_address is None or addr != self_address)
        ]
        if cc:
            msg["Cc"] = ", ".join(dict.fromkeys(cc))  

    # --- Subject: match original, add "Re:" once ---
    subject = original_headers.get("subject", "")
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"
    msg["Subject"] = subject

    # --- Threading headers ---
    original_msg_id = original_headers.get("message-id", "")
    if original_msg_id:
        msg["In-Reply-To"] = original_msg_id
        prior_refs = original_headers.get("references", "")
        # References chains all prior Message-IDs, then the one we reply to.
        msg["References"] = f"{prior_refs} {original_msg_id}".strip()

    msg.set_content(body)
    return _encode(msg)