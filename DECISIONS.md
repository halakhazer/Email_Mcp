# Technical Decisions

Choices and their trade-offs.

## 1. Gmail over Microsoft Graph
Gmail's Desktop-app OAuth flow is the simplest path to a working refresh 
token. The provider sits behind an `EmailProvider` protocol, so adding 
Graph later means writing one new provider class, not touching the tools or agent.

## 2. LangChain (create_agent) for the agent
LangChain's `create_agent` provides the agent behaviours this needs:
autonomous tool selection, multi-step chaining, and conversation memory. 
`langchain-mcp-adapters` connects to the MCP server as a real client. 
Pydantic AI would have worked equally well; LangChain was chosen for 
familiarity and its first-class MCP adapter.

## 3. Raw Gmail REST (httpx) instead of google-api-python-client
The official Google client is synchronous. Using it inside an async MCP
server would mean wrapping every call in `asyncio.to_thread`, adding
complexity and defeating the point of async. Instead the provider calls the
REST API directly with `httpx.AsyncClient`, and uses `google-auth` /
`google-auth-oauthlib` only for the OAuth flow and token refresh. Trade-off:
a little more code (building requests, mapping errors by hand) in exchange
for clean async and full control over error handling.

## 4. Two OAuth scopes only (readonly + send)
`gmail.send` covers both new messages and threaded replies via
`messages.send`, so `gmail.compose` (drafts) is unnecessary, the approval
gate holds draft state in the app, not as Gmail drafts. `gmail.modify`
(mark-as-read) was dropped to stay at minimum privilege. Fewer scopes = 
smaller attack surface and a narrower consent prompt.

## 5. Send safety by withholding tools, not by prompting
The send/reply tools are removed from the agent's toolset entirely. 
The agent gets `propose_*` tools that only stage a draft; the CLI shows the 
draft and invokes the real send tool directly, with the stored payload, only 
after explicit human approval. The model has no path to send. Trade-off: a 
little more wiring (the gate, the split toolset) for a guarantee that's 
structural rather than persuasive.

## 6. Stored payload is replayed verbatim on approval
When the user approves a draft, the CLI sends the exact payload that was
staged and previewed, never anything the model re-emits afterward. This
closes a subtle hole where a second model turn could alter the recipient
between preview and send.

For replies, the payload holds only the message id, body and reply-all flag,
so the preview asks the server (`preview_reply`) for the recipients and
subject. It uses the same code as the real send, and the model supplies none
of it. If the preview fails, nothing is sent.

## 7. Persistent MCP session
`MultiServerMCPClient` is stateless by default: each tool call opens a fresh
session, which under stdio means respawning the server subprocess (and
re-reading `token.json`, rebuilding the httpx client) on every call. The chat
loop instead runs inside one `client.session(...)` context, so a single
session and a single server subprocess serve the whole conversation.

## 8. Central error taxonomy mapped once
Every HTTP failure is mapped to a `ProviderError` subclass in one place
(`map_http_error`), and the tools translate those to FastMCP `ToolError`. So
401/403/429/5xx/timeout all reach the client as clean, meaningful messages.
A single 401-refresh-retry is built into the client so an expired token 
recovers transparently.

## 9. Swappable LLM via init_chat_model
Provider and model come from env vars and are combined for
`init_chat_model`, with the key selected to match the provider. 
Different provider/key can be used without editing code.

## 10. Body extraction prefers plain, falls back to HTML
Gmail payloads are recursive MIME trees. The parser walks the tree, prefers
`text/plain`, falls back to `text/html` converted with `html2text`, and
handles the single-part case where the body sits directly on the payload.
It never raises on an odd payload, worst case it returns an empty string.