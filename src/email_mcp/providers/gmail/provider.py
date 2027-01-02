"""Gmail implementation of the EmailProvider protocol.

This layer turns Gmail's REST responses into the clean models the tools
return. It owns the Gmail-specific logic: building `q` query strings from
filters, and assembling EmailSummary/EmailDetail from parsed payloads.

"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime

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
from email_mcp.providers.gmail import compose, parsing
from email_mcp.providers.gmail.client import GmailHttpClient

logger = logging.getLogger(__name__)

# Cap page size
MAX_PAGE_SIZE = 50
# Bound concurrent per-message fetches when hydrating a list page.
FETCH_CONCURRENCY = 5


class GmailProvider:
    """Reads Gmail via GmailHttpClient and returns EmailProvider models."""

    def __init__(self, http: GmailHttpClient) -> None:
        self._http = http

    @staticmethod
    def _build_query(
        unread_only: bool,
        sender: str | None,
        after: date | None,
        before: date | None,
    ) -> str:
        """Assemble a Gmail `q` search string from structured filters."""
        clauses: list[str] = []
        if unread_only:
            clauses.append("is:unread")
        if sender:
            clauses.append(f"from:{sender}")
        if after:
            clauses.append(f"after:{after.strftime('%Y/%m/%d')}")
        if before:
            clauses.append(f"before:{before.strftime('%Y/%m/%d')}")
        return " ".join(clauses)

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
        query = self._build_query(unread_only, sender, after, before)
        return await self._list_by_query(query, max_results, page_token)

    async def search_emails(
        self,
        query: str,
        *,
        max_results: int = 20,
        page_token: str | None = None,
    ) -> EmailPage:
        return await self._list_by_query(query, max_results, page_token)

    async def _list_by_query(
        self, query: str, max_results: int, page_token: str | None
    ) -> EmailPage:
        """Shared list/search path: get ids, then hydrate them concurrently."""
        capped = max(1, min(max_results, MAX_PAGE_SIZE))

        params: dict = {"maxResults": capped}
        if query:
            params["q"] = query
        if page_token:
            params["pageToken"] = page_token

        # messages.list returns {id, threadId} per message.
        listing = await self._http.get("/messages", params=params)
        ids = [m["id"] for m in listing.get("messages", [])]

        # Fetch each message's metadata concurrently, but bounded so we don't
        # fire 50 requests at once. 
        sem = asyncio.Semaphore(FETCH_CONCURRENCY)

        async def hydrate(msg_id: str) -> EmailSummary:
            async with sem:
                return await self._fetch_summary(msg_id)

        results = await asyncio.gather(*(hydrate(mid) for mid in ids), return_exceptions=True)

        # A single message failing to hydrate (e.g. deleted between the list
        # call and the fetch) shouldn't fail the whole page: log it and keep
        # whichever summaries did succeed.
        summaries: list[EmailSummary] = []
        for msg_id, result in zip(ids, results):
            if isinstance(result, BaseException):
                logger.warning("Failed to hydrate message %s: %s", msg_id, result)
                continue
            summaries.append(result)

        return EmailPage(
            messages=summaries,
            next_page_token=listing.get("nextPageToken"),
            estimated_total=listing.get("resultSizeEstimate"),
        )

    def _summary_fields(self, data: dict, headers: dict[str, str]) -> dict:
        """Field values shared by EmailSummary and EmailDetail.

        Centralizing this avoids the three construction sites (summary
        hydration, read_email, get_thread) drifting out of sync as fields
        are added.
        """
        return {
            "id": data["id"],
            "thread_id": data["threadId"],
            "from": headers.get("from", ""),
            "to": parsing.parse_addresses(headers.get("to", "")),
            "subject": headers.get("subject", ""),
            "date": self._parse_date(data, headers),
            "snippet": data.get("snippet", ""),
            "unread": parsing.is_unread(data),
        }

    def _build_summary(self, data: dict, headers: dict[str, str]) -> EmailSummary:
        return EmailSummary(**self._summary_fields(data, headers))

    def _build_detail(
        self, data: dict, headers: dict[str, str], payload: dict
    ) -> EmailDetail:
        return EmailDetail(
            **self._summary_fields(data, headers),
            cc=parsing.parse_addresses(headers.get("cc", "")),
            body_text=parsing.extract_body(payload),
            attachments=[
                Attachment(**a) for a in parsing.extract_attachments(payload)
            ],
        )

    async def _fetch_summary(self, msg_id: str) -> EmailSummary:
        """Fetch one message in metadata format and build an EmailSummary."""
        data = await self._http.get(
            f"/messages/{msg_id}",
            params={
                "format": "metadata",
                "metadataHeaders": ["From", "To", "Subject", "Date"],
            },
        )
        headers = parsing.extract_headers(data.get("payload", {}))
        return self._build_summary(data, headers)

    async def read_email(self, message_id: str) -> EmailDetail:
        if not message_id:
            raise ValidationError("message_id is required.")

        data = await self._http.get(
            f"/messages/{message_id}", params={"format": "full"}
        )
        if not data:
            raise NotFoundError(f"Message {message_id} not found.")

        payload = data.get("payload", {})
        headers = parsing.extract_headers(payload)
        return self._build_detail(data, headers, payload)

    @staticmethod
    def _parse_date(message: dict, headers: dict[str, str]) -> datetime:
        """Prefer Gmail's internalDate (epoch ms); fall back to the Date header.

        Always returns a UTC-aware datetime, so results are consistent
        regardless of the server process's local timezone.
        """
        internal = message.get("internalDate")
        if internal:
            return datetime.fromtimestamp(int(internal) / 1000, tz=UTC)
        # Fallback: RFC 2822 Date header.
        raw = headers.get("date")
        if raw:
            try:
                return parsedate_to_datetime(raw)
            except (TypeError, ValueError):
                pass
        return datetime.fromtimestamp(0, tz=UTC)

    async def send_email(
        self,
        *,
        to: list[str],
        subject: str,
        body: str,
        cc: list[str] | None = None,
    ) -> SendResult:
        """Send a new email. Recipients are validated before sending."""
        raw = compose.build_new_message(to=to, subject=subject, body=body, cc=cc)
        sent = await self._http.post("/messages/send", json={"raw": raw})
        return SendResult(
            message_id=sent["id"],
            thread_id=sent.get("threadId", ""),
        )

    async def _fetch_original(self, message_id: str) -> dict:
        """Fetch the message being replied to (headers, threadId, snippet)."""
        if not message_id:
            raise ValidationError("message_id is required.")
        original = await self._http.get(
            f"/messages/{message_id}",
            params={
                "format": "metadata",
                "metadataHeaders": [
                    "From", "To", "Cc", "Subject", "Message-ID", "References",
                ],
            },
        )
        if not original:
            raise NotFoundError(f"Message {message_id} not found.")
        return original

    async def preview_reply(
        self, *, message_id: str, reply_all: bool = False
    ) -> ReplyPreview:
        """Describe the reply reply_to_email would send, without sending it."""
        original = await self._fetch_original(message_id)
        headers = parsing.extract_headers(original.get("payload", {}))
        to, cc = compose.reply_recipients(
            headers, reply_all=reply_all, self_address=await self._self_address()
        )
        return ReplyPreview(
            to=to,
            cc=cc,
            subject=compose.reply_subject(headers),
            original_from=headers.get("from", ""),
            original_snippet=original.get("snippet", ""),
        )

    async def reply_to_email(
        self,
        *,
        message_id: str,
        body: str,
        reply_all: bool = False,
    ) -> SendResult:
        """Reply within the original thread.

        Fetches the original's headers (to build correct threading headers),
        builds the reply MIME, and sends it with the original threadId so
        Gmail keeps it in the same conversation.
        """
        # Need the original's headers AND its threadId to thread correctly.
        original = await self._fetch_original(message_id)

        headers = parsing.extract_headers(original.get("payload", {}))
        thread_id = original["threadId"]

        raw = compose.build_reply(
            original_headers=headers,
            body=body,
            reply_all=reply_all,
            self_address=await self._self_address(),
        )

        # threadId in the request body is requirement #1 of correct threading.
        sent = await self._http.post(
            "/messages/send", json={"raw": raw, "threadId": thread_id}
        )
        return SendResult(
            message_id=sent["id"],
            thread_id=sent.get("threadId", thread_id),
        )


    async def get_thread(self, thread_id: str) -> EmailThread:
        """Fetch all messages in a thread, oldest first."""
        if not thread_id:
            raise ValidationError("thread_id is required.")
 
        data = await self._http.get(
            f"/threads/{thread_id}", params={"format": "full"}
        )
        if not data:
            raise NotFoundError(f"Thread {thread_id} not found.")
 
        messages: list[EmailDetail] = []
        for msg in data.get("messages", []):
            payload = msg.get("payload", {})
            headers = parsing.extract_headers(payload)
            messages.append(self._build_detail(msg, headers, payload))
        return EmailThread(
            thread_id=thread_id,
            messages=messages,
            message_count=len(messages),
        )

    async def _self_address(self) -> str | None:
        """The authenticated mailbox's own address, cached after first lookup.

        Used to exclude ourselves from reply-all Cc. Best-effort: on failure
        we return None and simply don't filter self out.
        """
        if getattr(self, "_cached_self", None) is None:
            try:
                profile = await self._http.get("/profile")
                self._cached_self = profile.get("emailAddress")
            except Exception:  # noqa: BLE001 - best-effort lookup
                self._cached_self = None
        return self._cached_self