"""Connect to the MCP server under test, over stdio or streamable HTTP.

This is the only place that knows whether a server is local or remote. Every
other layer sees the same :class:`Upstream`, which is what makes
``--profile mcp-okn.local.toml`` and ``--profile mcp-okn.remote.toml``
interchangeable.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import Tool

from .profiles import Profile


class UpstreamError(RuntimeError):
    """The server under test could not be reached."""


@dataclass
class Upstream:
    """A live session with the server under test."""

    session: ClientSession
    #: Every tool the server presents, as it presents them.
    tools: list[Tool]
    #: The server's MCP ``instructions`` block, or ``""``. Whether the agent
    #: ever sees this is the ablation's business, not ours — we only carry it.
    instructions: str
    #: ``serverInfo`` as reported. Note its ``version`` is the MCP SDK's, not
    #: the server's own build, so it is never a build signal.
    server_info: dict[str, Any]

    async def call(self, name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        """Invoke one upstream tool and return its result unmodified."""
        return await self.session.call_tool(name, arguments)


@asynccontextmanager
async def connect(profile: Profile) -> AsyncIterator[Upstream]:
    """Open a session with the server described by ``profile``."""
    if profile.transport == "stdio":
        params = StdioServerParameters(
            command=profile.command or "",
            args=list(profile.args),
            env={**os.environ, **(profile.env or {})},
            cwd=profile.cwd,
        )
        try:
            async with (
                stdio_client(params) as (read, write),
                ClientSession(read, write) as session,
            ):
                yield await _initialize(session)
        except UpstreamError:
            raise
        except Exception as exc:
            raise UpstreamError(f"could not start {profile.describe()}: {exc}") from exc
    else:
        try:
            async with (
                streamablehttp_client(profile.url or "", headers=profile.headers) as (
                    read,
                    write,
                    _,
                ),
                ClientSession(read, write) as session,
            ):
                yield await _initialize(session)
        except UpstreamError:
            raise
        except Exception as exc:
            raise UpstreamError(f"could not reach {profile.describe()}: {exc}") from exc


async def _initialize(session: ClientSession) -> Upstream:
    result = await session.initialize()
    listed = await session.list_tools()
    info = result.serverInfo
    return Upstream(
        session=session,
        tools=list(listed.tools),
        instructions=result.instructions or "",
        server_info={"name": info.name, "version": info.version} if info else {},
    )
