"""Server profiles: how to reach the MCP server under test.

A profile names only the transport. The proxy discovers the tool list from the
server itself, so nothing about tools is configured here — a server that gains
or loses a tool needs no profile edit, and the benchmark always measures the
tool surface the server actually presents.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import tomllib

Transport = Literal["stdio", "http"]


class ProfileError(RuntimeError):
    """A profile is missing or malformed."""


@dataclass(frozen=True)
class Profile:
    """How to launch or reach one server under test."""

    #: Short label used in run directories and reports, e.g. ``mcp-okn``.
    name: str
    transport: Transport
    #: stdio: the command and its arguments.
    command: str | None = None
    args: tuple[str, ...] = ()
    cwd: str | None = None
    env: dict[str, str] | None = None
    #: http: the streamable-HTTP endpoint.
    url: str | None = None
    headers: dict[str, str] | None = None
    #: Where the profile was read from, for the record in ``conditions/<name>.json``.
    path: Path | None = None

    def describe(self) -> str:
        """One-line human description of the upstream."""
        if self.transport == "stdio":
            return f"stdio: {self.command} {' '.join(self.args)}".strip()
        return f"http: {self.url}"

    def as_dict(self) -> dict[str, Any]:
        """Render for the condition record — no headers, which may carry credentials."""
        d: dict[str, Any] = {
            "name": self.name,
            "transport": self.transport,
            "path": str(self.path) if self.path else None,
        }
        if self.transport == "stdio":
            d["command"] = self.command
            d["args"] = list(self.args)
            d["cwd"] = self.cwd
        else:
            d["url"] = self.url
        return d


def _expand(value: str) -> str:
    """Expand a leading ``~`` so profiles can name paths portably."""
    return str(Path(value).expanduser()) if value.startswith("~") else value


def load(path: str | Path) -> Profile:
    """Read a profile from a TOML file."""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise ProfileError(f"profile not found: {p}")

    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{p}: malformed TOML: {exc}") from exc

    name = data.get("name") or p.stem
    upstream = data.get("upstream")
    if not isinstance(upstream, dict):
        raise ProfileError(f"{p}: missing [upstream] table")

    transport = upstream.get("transport")
    if transport == "stdio":
        command = upstream.get("command")
        if not command:
            raise ProfileError(f"{p}: [upstream] transport='stdio' needs a command")
        return Profile(
            name=name,
            transport="stdio",
            command=str(command),
            args=tuple(_expand(str(a)) for a in upstream.get("args", [])),
            cwd=_expand(upstream["cwd"]) if upstream.get("cwd") else None,
            env=upstream.get("env"),
            path=p,
        )
    if transport == "http":
        url = upstream.get("url")
        if not url:
            raise ProfileError(f"{p}: [upstream] transport='http' needs a url")
        return Profile(
            name=name,
            transport="http",
            url=str(url),
            headers=upstream.get("headers"),
            path=p,
        )
    raise ProfileError(
        f"{p}: [upstream] transport must be 'stdio' or 'http', got {transport!r}"
    )
