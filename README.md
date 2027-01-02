# Email MCP Server + AI Agent

A conversational email assistant built as two components:

1. An **MCP server** (FastMCP) that exposes Gmail as tools — list, read, search, send, reply, and summarize thread.
2. An **AI agent** (LangChain) that connects to the server as a real MCP client over stdio, decides when to call tools, and requires human approval before sending anything.

---

## Try it without Gmail

Demo mode runs the agent on a fictional mailbox. It needs only an LLM key: no Google
project, no sign-in, and nothing is really sent.

```bash
pip install -r requirements.lock.txt
pip install -e .
cp .env.example .env                 # add your LLM API key
python -m email_agent.cli --demo
```

Try `Summarize the launch date thread`, or `What does the IT Support email want?`
(it contains a prompt-injection attempt).

---

## Quickstart 

```bash
# 1. Clone and enter
git clone <repo-url> && cd Email_Mcp

# 2. Create a virtual environment (Python 3.11+)
python -m venv .venv
source .venv/bin/activate            # Windows: .\.venv\Scripts\Activate.ps1

#if using windows PowerShell blocks venv activation, run Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass, then activate.

# 3. Install (pinned versions)
pip install -r requirements.lock.txt
pip install -e .                     

# 4. Set up Google credentials, see "Authentication" below.

# 5. Configure the LLM key
cp .env.example .env                 # then edit .env, add your API key

# 6. Sign in to gmail
python scripts/oauth_bootstrap.py

# 7. Verify the environment
python scripts/doctor.py             # all checks should pass

# 8. Run
python -m email_agent.cli
```

Then try:

```
You: Do I have any unread emails from the last 2 days?
You: Reply to the latest one from Sarah and say I'll send the numbers Thursday.
```

---

## Architecture

```
┌──────────────┐   stdio or HTTP   ┌──────────────┐   HTTPS      ┌───────────┐
│   CLI chat   │   (JSON-RPC/MCP)  │  MCP Server  │  OAuth2      │   Gmail   │
│    loop      │◄─────────────────►│  (FastMCP)   │  Bearer      │    API    │
│              │                   │              │◄────────────►│           │
│  LangChain   │                   │  7 tools:    │              │           │
│  agent +     │                   │  list/read/  │              └───────────┘
│  memory      │                   │  search/     │
└──────┬───────┘                   │  send/reply/ |
       │                           |  summarize   |
       │                           └──────────────┘
       │ withholds send tools
       ▼
┌──────────────┐
│ ApprovalGate │   send_email / reply_to_email are removed from the agent's
│              │   toolset. The agent can only STAGE drafts; the human
│              │   approves, then the CLI invokes the real tool directly.
└──────────────┘
```

The agent speaks MCP over stdio, the server is launched as a subprocess (`python -m email_mcp.mcp_server`) by the MCP client.

---

## Authentication

The Gmail API needs an OAuth 2.0 client. To set it up.

1. In the [Google Cloud Console](https://console.cloud.google.com), create a project and enable the **Gmail API** from APIs and Services.
2. Under **APIs and Services → OAuth  consent screen → Data Access**, add scopes `https://www.googleapis.com/auth/gmail.readonly`, and `https://www.googleapis.com/auth/gmail.send` (paste them into "manually add scopes").
3. Under **Audience**, add your email as a **Test user**.
4. Under **Clients**, create an **OAuth client ID** of type **Desktop app**; download it as `credentials.json` at the repo root.

This project's consent screen is in **Testing** status, so only pre-approved test users can authorize. Restricted Gmail scopes can't be published without a lengthy Google verification, so Testing mode is the intended path for this project.

---

## Transports
 
The system runs over either transport.
 
**stdio (default).** The agent launches the server as a subprocess automatically:
 
```bash
python -m email_agent.cli
```
 
**Streamable HTTP.** The server runs as its own process and the agent connects to it over HTTP. You must have `MCP_TRANSPORT=http` changed in the .env file, and the server must be started first.

```
# in .env
MCP_TRANSPORT=http
```
Then start the server first, and the agent in a second terminal:

```bash
# Terminal 1: start the server
python -m email_mcp.mcp_server     # binds http://127.0.0.1:8000/mcp
 
# Terminal 2: start the agent 
python -m email_agent.cli
```
 
The port is set by `MCP_HTTP_PORT` (default 8000); the server binds it and the agent builds its URL from the same value, so they stay in sync. stdio is the default and the primary path; HTTP is useful when running the server and agent as separate services.
 
---

## Configuration

`.env` (copied from `.env.example`):

| Variable | Purpose |
|---|---|
| `EMAIL_PROVIDER` | `gmail` (default) or `demo` (fictional mailbox) |
| `GOOGLE_CREDENTIALS_FILE` | Path to `credentials.json` (default `./credentials.json`) |
| `GOOGLE_TOKEN_FILE` | Path to `token.json` (default `./token.json`) |
| `LLM_PROVIDER` | `anthropic` or `openai` |
| `LLM_MODEL` | Model id, e.g. `claude-sonnet-5` |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | Key for the chosen provider |
| `MCP_TRANSPORT` | `stdio` (default) or `http` |

The model is swappable so you can run it with your own provider and key.

---

## Provider & framework choices

- **Gmail** over Microsoft Graph: Desktop-app OAuth is simple to set up.
- **Raw Gmail REST via `httpx`** rather than the official `google-api-python-client`: the official SDK is synchronous, which would force `asyncio.to_thread` wrapping throughout an async server. Auth still uses `google-auth` for token refresh.
- **LangChain** (`create_agent`) for the agent, with `langchain-mcp-adapters` as the MCP client.
- **stdio transport** by default; HTTP is available behind `MCP_TRANSPORT=http`.

See `DECISIONS.md` for the non-obvious trade-offs.

---

## Running the tests

```bash
pip install -e ".[dev]"
pytest -v
```

The suite mocks the provider (no live Gmail) and covers MIME parsing, reply threading headers, the error taxonomy, the reply preview, and the approval gate, including that the send tools are withheld from the agent and that an injected email body cannot trigger an unapproved send.

---

## Project layout

```
src/email_mcp/          MCP server
  mcp_server.py         FastMCP instance + 7 tools
  models.py             response schemas
  errors.py             error taxonomy + HTTP mapping
  config.py             settings
  auth/                 OAuth token store (refresh + persist)
  providers/
    base.py             EmailProvider protocol
    demo/               in-memory fictional mailbox
    gmail/              Gmail client, MIME parsing, compose, provider
src/email_agent/        MCP client + agent
  mcp_client.py         persistent stdio session
  approval.py           the human-in-the-loop gate
  agent.py              create_agent + system prompt
  cli.py                chat loop
scripts/                oauth_bootstrap.py, doctor.py
tests/                  mocked provider tests
```

---