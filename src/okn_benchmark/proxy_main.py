"""Entry point for the proxy subprocess that the agent connects to.

Claude Code spawns this via ``--mcp-config``. It connects upstream to the server
under test (when the level needs one), serves the filtered tool set over stdio,
and on shutdown writes the call log and whatever CSV was submitted to the paths
the parent gave it.

Run as ``python -m okn_benchmark.proxy_main`` — never invoked by a human.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from . import profiles
from .proxy import LEVELS, SUBMIT_TOOL, CallLog, Level, build_server, serve_stdio
from .upstream import connect


async def _main(args: argparse.Namespace) -> None:
    level: Level = LEVELS[args.level]
    disabled = frozenset(args.without_tool or ())
    # Eager persistence: the agent host kills this process rather than
    # closing the stream, so anything written only at shutdown is lost.
    log = CallLog(log_path=Path(args.log), csv_path=Path(args.csv))
    log.flush()

    try:
        if level == "A":
            # The floor is server-independent by definition: nothing upstream.
            await serve_stdio(build_server(level, log, timeout=args.timeout))
        else:
            profile = profiles.load(args.profile)
            async with connect(profile) as upstream:
                await serve_stdio(
                    build_server(
                        level,
                        log,
                        upstream=upstream,
                        timeout=args.timeout,
                        disabled=disabled,
                        # An ablation's premise is that the withheld tool's
                        # capability is gone, so the guard follows from the
                        # withholding rather than needing its own flag.
                        guard=bool(disabled),
                        exempt=frozenset(args.leak_exempt or ()),
                    )
                )
    except Exception as exc:
        # Dying here means the agent host registers no tools and the agent
        # reports it cannot do the task — which is indistinguishable from a
        # wrong answer unless the reason is written down. Our stderr goes to
        # the host, which discards it, so the log is the only channel out.
        log.fail(f"{type(exc).__name__}: {exc}".strip()[:500])
        raise
    finally:
        # Belt-and-braces; every mutation already flushed.
        log.flush()


def main() -> None:
    """Parse arguments and serve."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--level", choices=list(LEVELS), required=True)
    ap.add_argument("--profile", help="server profile TOML; required for all-tools")
    ap.add_argument("--log", required=True, help="where to write the call log")
    ap.add_argument("--csv", required=True, help="where to write the submitted CSV")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument(
        "--without-tool",
        action="append",
        metavar="NAME",
        help="withhold this tool from the agent. Repeatable.",
    )
    ap.add_argument(
        "--leak-exempt",
        action="append",
        metavar="NAME",
        help="let this tool introduce graph shortnames anyway. Repeatable.",
    )
    args = ap.parse_args()

    if LEVELS[args.level] == "C" and not args.profile:
        ap.error("--level all-tools needs --profile")
    if args.without_tool and LEVELS[args.level] == "A":
        ap.error("--without-tool applies to --level all-tools; sparql-only is fixed")
    if SUBMIT_TOOL in (args.without_tool or ()):
        ap.error(
            f"--without-tool cannot withhold {SUBMIT_TOOL}: it is the answer channel"
        )

    asyncio.run(_main(args))


if __name__ == "__main__":
    main()
