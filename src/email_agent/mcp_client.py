"""Connect the agent to the email MCP server as a real MCP client.

The agent speaks the MCP protocol over stdio, it does not import the
server's functions. langchain-mcp-adapters spawns the server as a
subprocess and exposes its tools as LangChain tools.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from email_mcp.config import settings

SERVER_MODULE = "email_mcp.mcp_server"
SERVER_NAME = "email-mcp"


def _server_config() -> dict:
    """Connection config for the MCP server, keyed by server name.

    stdio: launch the server as a subprocess of this process.
    http:  connect to an already-running server on the configured port.
    """
    if settings.mcp_transport == "http":
        return {
            SERVER_NAME: {
                "transport": "streamable_http",
                "url": f"http://localhost:{settings.mcp_http_port}/mcp",
            }
        }
    return {
        SERVER_NAME: {
            "transport": "stdio",
            "command": sys.executable,
            "args": ["-m", SERVER_MODULE],
            # MCP passes only a few variables to subprocesses by default, which
            # would drop settings given in the shell (and --demo).
            "env": {**os.environ, "EMAIL_PROVIDER": settings.email_provider},
        }
    }


@asynccontextmanager
async def open_session() -> AsyncGenerator:
    """Open one persistent MCP session and yield (session, tools).

    Everything the agent does should happen inside this context so the
    single session (and, for stdio, the single server subprocess) is reused
    for the whole conversation.
    """
    client = MultiServerMCPClient(_server_config())
    async with client.session(SERVER_NAME) as session:
        tools = await load_mcp_tools(session)
        yield session, tools