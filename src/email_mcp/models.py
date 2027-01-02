"""Pydantic response schemas for the email MCP server.

These describe the structured metadata the tools RETURN. Annotating a tool `-> EmailPage` lets FastMCP generate
an output schema and validates the data at the boundary: if provider
parsing produces something malformed, it fails here with a clear error
rather than deep inside the agent.

Field descriptions and docstrings feed the generated schema, so they are
written for the model/LLM consumer, not only for humans.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Attachment(BaseModel):
    """Metadata for one attachment. Content is not downloaded."""
 
    filename: str = Field(description="Original file name of the attachment.")
    mime_type: str = Field(description="MIME type, e.g. application/pdf.")
    size_bytes: int = Field(description="Size of the attachment in bytes.")

class EmailSummary(BaseModel):
    """Lightweight message metadata returned by list/search (no body)."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(description="Provider message id, used to fetch the full email.")
    thread_id: str = Field(description="Id of the thread this message belongs to.")
    from_: str = Field(
        alias="from",
        description="Sender, as 'Name <address>' or a bare address.",
    )
    to: list[str] = Field(
        default_factory=list, description="Recipient addresses."
    )
    subject: str = Field(default="", description="Subject line; empty if none.")
    date: datetime = Field(description="Time the message was received.")
    snippet: str = Field(default="", description="Short preview of the body.")
    unread: bool = Field(description="True if the message is unread.")


class EmailDetail(EmailSummary):
    """Full message: everything in EmailSummary plus cc and body."""

    cc: list[str] = Field(default_factory=list, description="CC recipient addresses.")
    body_text: str = Field(
        default="",
        description="Readable plain-text body. HTML is converted to text; "
        "very long bodies are truncated with a marker.",
    )
    attachments: list[Attachment] = Field(
        default_factory=list,
        description="Attachment metadata (names, types, sizes). Content is "
        "not downloaded.",
    )

class EmailThread(BaseModel):
    """All messages in a single thread, oldest first."""
 
    thread_id: str = Field(description="The thread's id.")
    messages: list[EmailDetail] = Field(
        default_factory=list,
        description="Every message in the thread, oldest first.",
    )
    message_count: int = Field(description="Number of messages in the thread.")
    
class EmailPage(BaseModel):
    """One page of results from list_emails / search_emails."""

    messages: list[EmailSummary] = Field(
        default_factory=list, description="Messages on this page."
    )
    next_page_token: str | None = Field(
        default=None,
        description="Opaque token to pass back for the next page; "
        "None when there are no more results.",
    )
    estimated_total: int | None = Field(
        default=None,
        description="Provider's estimate of total matching messages, if given.",
    )


class ReplyPreview(BaseModel):
    """What a reply would look like, derived from the original message."""

    to: list[str] = Field(description="Addresses the reply would go to.")
    cc: list[str] = Field(default_factory=list, description="Addresses that would be Cc'd.")
    subject: str = Field(description="Subject line of the reply.")
    original_from: str = Field(description="Sender of the message being replied to.")
    original_snippet: str = Field(default="", description="Short preview of that message.")


class SendResult(BaseModel):
    """Returned after a successful send or reply."""

    message_id: str = Field(description="Id of the sent message.")
    thread_id: str = Field(description="Id of the thread it landed in.")