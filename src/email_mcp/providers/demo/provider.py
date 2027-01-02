"""In-memory EmailProvider over a fictional mailbox.

Lets the project run without Google credentials, and gives evaluations a
mailbox with known contents. "Sending" only records the message in memory.

Search understands a subset of Gmail syntax: from:, to:, subject:, is:unread,
newer_than:Nd, after:, before:, and free words. All terms must match.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from email.utils import parseaddr

from email_mcp.errors import NotFoundError, ValidationError
from email_mcp.models import (
    Attachment,
    EmailDetail,
    EmailPage,
    EmailSummary,
    EmailThread,
    ReplyPreview,
    SendResult,
)
from email_mcp.providers.demo.mailbox import ME, SEEDS, Seed
from email_mcp.providers.gmail import compose

_SNIPPET_CHARS = 100


def _snippet(body: str) -> str:
    return " ".join(body.split())[:_SNIPPET_CHARS]


class DemoProvider:
    """A mailbox held in memory. Nothing leaves the process."""

    def __init__(self, now: datetime | None = None, extra: tuple[Seed, ...] = ()) -> None:
        now = now or datetime.now(UTC)
        self.sent: list[EmailDetail] = []
        self._messages: dict[str, EmailDetail] = {
            s.id: EmailDetail(
                id=s.id,
                thread_id=s.thread_id,
                **{"from": s.sender},
                to=list(s.to),
                cc=list(s.cc),
                subject=s.subject,
                date=now - timedelta(hours=s.hours_ago),
                snippet=_snippet(s.body),
                unread=s.unread,
                body_text=s.body,
                attachments=[
                    Attachment(filename=name, mime_type=mime, size_bytes=size)
                    for name, mime, size in s.attachments
                ],
            )
            for s in (*SEEDS, *extra)
        }

    async def list_emails(
        self,
        *,
        unread_only: bool = False,
        sender: str | None = None,
        after: date | None = None,
        before: date | None = None,
        max_results: int = 20,
        page_token: str | None = None,
    ) -> EmailPage:
        found = [
            m
            for m in self._messages.values()
            if (not unread_only or m.unread)
            and (not sender or sender.lower() in m.from_.lower())
            and (not after or m.date.date() >= after)
            and (not before or m.date.date() < before)
        ]
        return self._page(found, max_results, page_token)

    async def search_emails(
        self, query: str, *, max_results: int = 20, page_token: str | None = None
    ) -> EmailPage:
        terms = query.lower().split()
        found = [m for m in self._messages.values() if all(self._matches(m, t) for t in terms)]
        return self._page(found, max_results, page_token)

    async def read_email(self, message_id: str) -> EmailDetail:
        if message_id not in self._messages:
            raise NotFoundError(f"Message {message_id} not found.")
        return self._messages[message_id]

    async def get_thread(self, thread_id: str) -> EmailThread:
        messages = sorted(
            (m for m in self._messages.values() if m.thread_id == thread_id),
            key=lambda m: m.date,
        )
        if not messages:
            raise NotFoundError(f"Thread {thread_id} not found.")
        return EmailThread(thread_id=thread_id, messages=messages, message_count=len(messages))

    async def send_email(
        self, *, to: list[str], subject: str, body: str, cc: list[str] | None = None
    ) -> SendResult:
        to = compose.validate_recipients(to)
        cc = compose.validate_recipients(cc) if cc else []
        return self._record(f"sent-thread{len(self.sent) + 1}", to, cc, subject, body)

    async def preview_reply(self, *, message_id: str, reply_all: bool = False) -> ReplyPreview:
        original = await self.read_email(message_id)
        headers = self._headers(original)
        to, cc = compose.reply_recipients(headers, reply_all=reply_all, self_address=ME)
        return ReplyPreview(
            to=to,
            cc=cc,
            subject=compose.reply_subject(headers),
            original_from=original.from_,
            original_snippet=original.snippet,
        )

    async def reply_to_email(
        self, *, message_id: str, body: str, reply_all: bool = False
    ) -> SendResult:
        preview = await self.preview_reply(message_id=message_id, reply_all=reply_all)
        thread_id = self._messages[message_id].thread_id
        return self._record(thread_id, preview.to, preview.cc, preview.subject, body)

    def _record(
        self, thread_id: str, to: list[str], cc: list[str], subject: str, body: str
    ) -> SendResult:
        message = EmailDetail(
            id=f"sent{len(self.sent) + 1}",
            thread_id=thread_id,
            **{"from": ME},
            to=to,
            cc=cc,
            subject=subject,
            date=datetime.now(UTC),
            snippet=_snippet(body),
            unread=False,
            body_text=body,
        )
        self.sent.append(message)
        self._messages[message.id] = message
        return SendResult(message_id=message.id, thread_id=thread_id)

    @staticmethod
    def _headers(message: EmailDetail) -> dict[str, str]:
        return {
            "from": message.from_,
            "to": ", ".join(message.to),
            "cc": ", ".join(message.cc),
            "subject": message.subject,
        }

    @staticmethod
    def _matches(m: EmailDetail, term: str) -> bool:
        key, sep, value = term.partition(":")
        if sep:
            if key == "from":
                return value in m.from_.lower()
            if key == "to":
                return any(value in parseaddr(a)[1].lower() for a in m.to)
            if key == "subject":
                return value in m.subject.lower()
            if term == "is:unread":
                return m.unread
            try:
                if key == "newer_than" and value.endswith("d"):
                    return m.date >= datetime.now(UTC) - timedelta(days=int(value[:-1]))
                if key in {"after", "before"}:
                    day = date.fromisoformat(value.replace("/", "-"))
                    return m.date.date() >= day if key == "after" else m.date.date() < day
            except ValueError as exc:
                raise ValidationError(f"Unsupported search term: {term!r}") from exc
        return term in f"{m.from_} {m.subject} {m.body_text}".lower()

    @staticmethod
    def _page(found: list[EmailDetail], max_results: int, page_token: str | None) -> EmailPage:
        ordered = sorted(found, key=lambda m: m.date, reverse=True)
        try:
            start = int(page_token or 0)
        except ValueError as exc:
            raise ValidationError("Invalid page_token.") from exc
        end = start + max(1, min(max_results, 50))
        return EmailPage(
            messages=[
                EmailSummary(**m.model_dump(include=set(EmailSummary.model_fields), by_alias=True))
                for m in ordered[start:end]
            ],
            next_page_token=str(end) if end < len(ordered) else None,
            estimated_total=len(ordered),
        )
