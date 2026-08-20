"""The proxy: an MCP server that decides how much of another server an agent sees.

Everything the ablation needs happens here, because this sits between the agent
and the server under test:

- **Tool filtering.** Level A exposes a neutral ``run_sparql``; level C forwards
  the server's whole toolkit, minus whatever ``disabled`` withholds. Neither
  server supports disabling its own tools, so filtering has to happen at the
  client boundary. It happens on *both* halves of the protocol: hiding a tool
  from ``tools/list`` is not enough on its own, because the agent reaches these
  tools through ToolSearch and a remembered name would otherwise still be
  forwarded.
- **Instruction control.** Claude Code injects an MCP server's ``instructions``
  into its system prompt and offers no flag to suppress them, so the only way to
  strip them is to be the server that declares them. Level A declares none.
- **The answer channel.** ``submit_csv`` is injected at every level, so the agent
  always has somewhere to put its result.
- **Measurement.** Every call is timed and logged. That log — not the agent
  transcript — is the authoritative record of which tools were used, how many
  queries ran, and how much of the elapsed time was the server's.

The proxy never *normalizes* what the server returns. Rewriting results into a
common shape here would hide a real difference between servers and stop the run
from measuring them.

There is one deliberate exception, and it runs the other way. When an ablation
withholds tools, the leak guard removes graph shortnames the agent has not
already used from forwarded replies and from the surviving tools' descriptions —
because this server hands back its entire graph catalogue in an ordinary error
reply, which is a working replacement for the ``list_graphs`` an ablation was
withholding. That is not smoothing over a difference between servers; it is the
only way the ablation measures what it says it does. Every redaction is counted
in the call log, so the correction is never silent. See
:mod:`okn_benchmark.leaks`.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from . import graphs, leaks
from .endpoint import FEDERATION_ENDPOINT, SparqlError, run_sparql
from .upstream import Upstream

#: Tool levels. ``A`` is the shared neutral floor; ``C`` is the full server.
#: The letters are the internal discriminant and the value recorded in results;
#: nothing a human reads spells them. See ``LEVEL_NAMES``.
Level = Literal["A", "C"]

#: What each level is called wherever a person sees it — the flags, the probe
#: and the report. These are the same words the condition folders already use
#: (``sparql-only__kg-not-named``), so one thing has one name.
LEVEL_NAMES: dict[Level, str] = {"A": "sparql-only", "C": "all-tools"}

#: The reverse, for parsing a flag back to the internal letter.
LEVELS: dict[str, Level] = {name: lvl for lvl, name in LEVEL_NAMES.items()}

#: The answer channel, injected at every level.
SUBMIT_TOOL = "submit_csv"

#: The neutral SPARQL tool that forms the level-A floor.
NEUTRAL_TOOL = "run_sparql"

#: Error recorded when an ablated run refuses a call to a withheld tool. A
#: sentinel rather than prose because the metrics count it: "the agent reached
#: for the tool we took away" is the finding, and it has to survive being read
#: back off disk.
WITHHELD = "tool withheld for this run"

#: Ceiling on a logged argument payload. Generous on purpose — a SPARQL
#: query is a few KB and must survive intact; this only stops a runaway.
MAX_ARGS = 40_000

#: Cap on a recorded tool result, for the tools worth auditing: routers,
#: schema listings, crosswalks. Generous, because a head-clip is only useful if
#: it reaches the answer — the first attempt at this used 2,000 and a single
#: candidate's prose description swallowed the budget, leaving the ranked list
#: of graphs, the one thing the log existed to capture, cut off mid-string.
#:
#: It still will not always be enough: one observed ``route_query`` reply ran to
#: 146,000 characters, nearly all of it prose. That is why the untruncated
#: length is recorded alongside — a clipped result must not read as a short one.
MAX_RESULT = 32_000

#: Cap for query tools. Tighter than :data:`MAX_RESULT`, because rows are the
#: bulk of any query result and the submitted answer already lands in
#: ``answer.csv`` — but not so tight that a result-sized reply is unreadable.
#: An earlier 2,000 was: tracing which query surfaced a disputed row in a
#: 20-row answer was impossible, because the rows had been cut away.
MAX_QUERY_RESULT = 16_000


def preamble() -> str:
    """The mechanical calling convention carried by the level-A tool.

    This is the line between *prerequisite* and *guidance*, and it is drawn
    deliberately. Without it the floor cannot form a valid query at all — every
    pattern on the federation endpoint must be scoped to a named graph — and a
    floor that scores zero everywhere makes C − A meaningless.

    What it does **not** contain is as important: no classes, no predicates, no
    ontology namespaces, no crosswalks, and nothing about which graph answers
    what. The shortname list gives the addressing vocabulary only; *choosing*
    the right graph remains part of the task.
    """
    names = "\n".join(f"  {n}" for n in graphs.shortnames())
    return (
        f"Run a SPARQL query against the OKN federation endpoint "
        f"({FEDERATION_ENDPOINT}) and return the result rows.\n"
        "\n"
        "Every triple pattern must be scoped to a named graph:\n"
        "\n"
        f"  GRAPH <{graphs.GRAPH_URI.format(shortname='{shortname}')}> {{ ... }}\n"
        "\n"
        "Valid shortnames:\n"
        f"{names}\n"
    )


# --- the call log ----------------------------------------------------------


@dataclass
class ToolCall:
    """One tool invocation, as seen at the boundary."""

    name: str
    #: The arguments as sent. Kept in full: the query an agent finally ran is
    #: the whole point of auditing a result, and truncating it made exactly that
    #: unrecoverable. Only a pathological payload is cut, at :data:`MAX_ARGS`.
    args: str
    duration_s: float
    ok: bool
    error: str | None = None
    #: Rows returned, when the call was a query. ``None`` otherwise.
    row_count: int | None = None
    #: What came back, truncated at :data:`MAX_RESULT`.
    #:
    #: Arguments alone show what the agent *asked*; they cannot show whether the
    #: answer was load-bearing. Without this, "the agent called ``route_query``
    #: and then queried the right graph" is indistinguishable from "the agent
    #: called ``route_query``, ignored it, and knew the graph anyway" — and the
    #: second is the reading under which a routing tool gets credit it has not
    #: earned. Truncated rather than full: query rows would otherwise dominate
    #: the log, and one router reply observed here ran to 146,000 characters.
    result: str | None = None
    #: How long the result was *before* truncation. Recorded so a clipped result
    #: cannot be mistaken for a short one — the difference between "the router
    #: returned little" and "the router returned 146KB and we kept the first
    #: 32KB" is the whole question when reading a routing decision back.
    result_chars: int | None = None
    #: Graph shortnames the leak guard removed from this reply before the agent
    #: saw it. Sorted, so the log is stable. Empty in an unguarded run — and in
    #: a guarded one, this is the evidence that the ablation held.
    redacted: list[str] = field(default_factory=list)


@dataclass
class CallLog:
    """Every call made while answering one question.

    Persisted **eagerly** — after each call, and the moment a CSV is submitted.
    Writing only at shutdown loses everything, because the agent host kills this
    subprocess rather than closing the stream: the episode then looks like a
    silent zero even though the agent answered correctly.
    """

    calls: list[ToolCall] = field(default_factory=list)
    #: The CSV the agent submitted, if it ever did.
    submitted_csv: str | None = None
    #: Why the proxy never served, when it never served. The agent host
    #: discards an MCP subprocess's stderr, so a traceback here reaches nobody:
    #: the episode simply arrives with no tools and looks like a wrong answer.
    #: Recording it in the log is the only channel back to the parent.
    startup_error: str | None = None
    #: Where to flush to. ``None`` in tests, which do not need a file.
    log_path: Path | None = None
    csv_path: Path | None = None

    def fail(self, error: str) -> None:
        """Record that the proxy could not start, and flush immediately."""
        self.startup_error = error
        self.flush()

    def record(self, call: ToolCall) -> None:
        """Append one call and flush."""
        self.calls.append(call)
        self.flush()

    def submit(self, csv: str) -> None:
        """Record the agent's answer and write it out immediately."""
        self.submitted_csv = csv
        if self.csv_path is not None:
            self.csv_path.parent.mkdir(parents=True, exist_ok=True)
            self.csv_path.write_text(csv, encoding="utf-8")

    def flush(self) -> None:
        """Write the log, if a destination was configured."""
        if self.log_path is not None:
            self.dump(self.log_path)

    @property
    def server_time_s(self) -> float:
        """Total time spent inside the server under test.

        Subtracted from wall-clock to attribute a slow cell between the model
        and the server, which are different findings. A call refused for naming
        a withheld tool never reached the server, so it is not counted.
        """
        return round(sum(c.duration_s for c in self.calls if c.error != WITHHELD), 3)

    def metrics(self) -> dict[str, Any]:
        """Tool usage and query counts derived from the log.

        Calls refused because their tool was withheld are kept out of every
        usage counter and given their own tally. A withheld tool was never in
        the agent's hands, so counting it under ``tools_used`` would report a
        toolkit the arm did not have, and counting a refused query executor
        under ``queries_errored`` would read as the server failing. The refusals
        are still in :attr:`calls` in order, so the trace stays complete.
        """
        used = [c for c in self.calls if c.error != WITHHELD]

        per_tool: dict[str, int] = {}
        for c in used:
            per_tool[c.name] = per_tool.get(c.name, 0) + 1

        withheld: dict[str, int] = {}
        blocked: dict[str, int] = {}
        for c in self.calls:
            if c.error == WITHHELD:
                withheld[c.name] = withheld.get(c.name, 0) + 1
            if c.redacted:
                blocked[c.name] = blocked.get(c.name, 0) + 1

        queries = [c for c in used if c.row_count is not None or _is_query(c.name)]
        introspection = sum(1 for c in queries if _is_introspection(c.args))
        return {
            "tools_used": sorted(per_tool),
            "tool_calls": per_tool,
            "tool_sequence": [c.name for c in used],
            "total_calls": len(used),
            "queries_run": len(queries),
            "queries_ok": sum(1 for c in queries if c.ok),
            "queries_errored": sum(1 for c in queries if not c.ok),
            # Queries that asked the graph about its own shape rather than
            # answering the question. High here means the arm was rebuilding
            # what a schema tool would have handed it.
            "queries_introspective": introspection,
            # Which withheld tools the agent tried to call anyway, and how
            # often. Empty in every un-ablated run.
            "withheld_attempts": withheld,
            # Replies the leak guard had to cut, per tool. Empty when the guard
            # is off; non-zero means a surviving tool was handing back the
            # capability the ablation removed, and the arm would otherwise have
            # measured nothing.
            "leaks_blocked": blocked,
            "server_time_s": self.server_time_s,
            "submitted": self.submitted_csv is not None,
            # An episode that made no call and submitted nothing did not answer
            # the question wrongly — it never reached the tools at all. Scoring
            # the two the same attributes a plumbing failure to the server.
            "blocked": not self.calls and self.submitted_csv is None,
            "startup_error": self.startup_error,
        }

    def dump(self, path: Path) -> None:
        """Write the log as JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "calls": [asdict(c) for c in self.calls],
                    "metrics": self.metrics(),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


#: SPARQL that is asking the graph what it contains rather than answering the
#: question: enumerating predicates, or scanning types. This is what an agent
#: does when it has no schema tool — the ``sparql-only`` floor ran 158 such
#: queries across 12 cross questions and still scored 83%.
#:
#: Counting it turns "the ablated arm coped" into a number: schema knowledge is
#: recoverable through ``query`` no matter what is withheld, so the delta a
#: schema ablation measures is what the tool adds *over doing it yourself*.
_INTROSPECTION = re.compile(
    r"""
      (?:SELECT|DISTINCT)[^{]*\?p\b[^{]*\{[^}]*\?s\s+\?p\s+\?o   # ?s ?p ?o with ?p projected
    | GROUP\s+BY\s+\?p\b                                          # predicate frequency
    | \?\w+\s+(?:a|rdf:type)\s+\?\w+                              # type enumeration
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)


def _is_introspection(args: str) -> bool:
    """Was this call asking the graph about its own shape?

    A heuristic, like :func:`_is_query` and :func:`_row_count`: a miss costs a
    metric and never a score.
    """
    return bool(_INTROSPECTION.search(args))


def _is_query(tool_name: str) -> bool:
    """Does this tool name look like a query executor?

    Used only to classify the log. Both servers' query tools and the neutral
    floor are covered; a miss costs a metric, never a score.
    """
    return tool_name in {NEUTRAL_TOOL, "sparql_query", "query", "multi_graph_query"}


def _args(arguments: dict[str, Any]) -> str:
    """Render a call's arguments for the log, in full."""
    text = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= MAX_ARGS else text[: MAX_ARGS - 3] + "..."


def _clip(text: str, tool_name: str) -> str:
    """Cut a recorded result to the cap for its kind, marking that it was cut."""
    cap = MAX_QUERY_RESULT if _is_query(tool_name) else MAX_RESULT
    if len(text) <= cap:
        return text
    return text[: cap - 3] + "..."


def _content_text(result: types.CallToolResult) -> str:
    """Everything a forwarded tool returned, untruncated, as the agent saw it.

    Text blocks only. A non-text block is noted rather than rendered — the log
    is for reading, and an image or an embedded resource says nothing useful in
    a JSON string.
    """
    parts: list[str] = []
    for block in result.content or []:
        text = getattr(block, "text", None)
        parts.append(text if isinstance(text, str) else f"<{type(block).__name__}>")
    return "\n".join(parts)


#: Keys a server might return its result rows under.
_ROW_KEYS = ("rows", "results", "bindings", "data", "records")


def _row_count(text: str) -> int | None:
    """How many rows a forwarded query returned, or ``None`` if unrecognisable.

    The neutral tool knows its own row count; a forwarded one returns whatever
    shape its server likes, so this reads the common ones and gives up quietly
    otherwise. Deliberately a guess: like :func:`_is_query`, a miss costs a
    metric and never a score. Nothing is rewritten — the agent still receives
    the server's response verbatim.
    """
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if isinstance(payload, list):
        return len(payload)
    if not isinstance(payload, dict):
        return None
    for key in _ROW_KEYS:
        value = payload.get(key)
        if isinstance(value, list):
            return len(value)
        # SPARQL JSON results: {"results": {"bindings": [...]}}
        if isinstance(value, dict) and isinstance(value.get("bindings"), list):
            return len(value["bindings"])
    return None


# --- the server ------------------------------------------------------------


def _submit_tool() -> types.Tool:
    return types.Tool(
        name=SUBMIT_TOOL,
        description=(
            "Save your final result table as CSV. Include a header row of column "
            "names. Call this exactly once, when you are confident in the answer."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "csv": {
                    "type": "string",
                    "description": "The complete result table as CSV text.",
                }
            },
            "required": ["csv"],
        },
    )


def _neutral_tool() -> types.Tool:
    return types.Tool(
        name=NEUTRAL_TOOL,
        description=preamble(),
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "A SPARQL query."}
            },
            "required": ["query"],
        },
    )


def _scrub_tool(tool: types.Tool) -> types.Tool:
    """A copy of ``tool`` with graph shortnames removed from what it advertises.

    The server hardcodes example graphs in its own descriptions — one names both
    graphs a cross-graph question happens to need, which hands the answer to an
    arm that was supposed to work them out. Rewriting here is well-precedented:
    this is the layer where the proxy already decides what the agent sees, and
    level A strips the server's instructions wholesale.
    """
    description, _ = leaks.redact(tool.description or "")
    schema = json.loads(leaks.redact(json.dumps(tool.inputSchema))[0])
    return tool.model_copy(update={"description": description, "inputSchema": schema})


def tools_for(
    level: Level,
    upstream: Upstream | None,
    *,
    disabled: frozenset[str] = frozenset(),
    guard: bool = False,
) -> list[types.Tool]:
    """The tool list the agent will see at ``level``.

    ``disabled`` names tools withheld from the server's toolkit — the per-tool
    ablation. It does not touch level A, whose floor is a fixed control, and it
    cannot reach :data:`SUBMIT_TOOL`, which is injected after the filter: an
    episode with no way to answer measures nothing.

    ``guard`` additionally strips graph shortnames from the surviving tools'
    descriptions and input schemas. See :mod:`okn_benchmark.leaks`.
    """
    if level == "A":
        return [_neutral_tool(), _submit_tool()]
    if upstream is None:
        raise ValueError("all-tools needs a server under test")
    kept = [t for t in upstream.tools if t.name not in disabled]
    if guard:
        kept = [_scrub_tool(t) for t in kept]
    return [*kept, _submit_tool()]


def instructions_for(level: Level, upstream: Upstream | None) -> str:
    """The instructions block the agent will see at ``level``.

    Level A declares none: its floor is the tool description and nothing else.
    """
    if level == "A" or upstream is None:
        return ""
    return upstream.instructions


def _say(text: str, *, is_error: bool = False) -> types.CallToolResult:
    """One of the proxy's own tool results."""
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)], isError=is_error
    )


def _scrub_result(
    result: types.CallToolResult, allow: set[str]
) -> tuple[types.CallToolResult, set[str]]:
    """Strip shortnames the agent has not already used from a forwarded reply.

    Both halves are rewritten. Every tool on the server under test declares an
    ``outputSchema`` and returns ``structuredContent``, so redacting only the
    text blocks would leave the names in the structured payload and desync the
    two — the agent reads whichever it likes.

    Copied rather than rebuilt, so nothing else about the reply changes: the
    proxy's job here is to remove specific strings, not to reshape a result.
    """
    removed: set[str] = set()
    content: list[Any] = []
    for block in result.content or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            clean, gone = leaks.redact(text, allow)
            removed |= gone
            block = block.model_copy(update={"text": clean})
        content.append(block)

    update: dict[str, Any] = {"content": content}
    if result.structuredContent is not None:
        clean, gone = leaks.redact(
            json.dumps(result.structuredContent, ensure_ascii=False), allow
        )
        removed |= gone
        update["structuredContent"] = json.loads(clean)

    if not removed:
        return result, removed
    return result.model_copy(update=update), removed


def build_server(
    level: Level,
    log: CallLog,
    *,
    upstream: Upstream | None = None,
    timeout: float = 120.0,
    disabled: frozenset[str] = frozenset(),
    guard: bool = False,
    exempt: frozenset[str] = frozenset(),
) -> Server:
    """Build the MCP server the agent under test connects to.

    ``guard`` turns on the leak guard (see :mod:`okn_benchmark.leaks`), and
    ``exempt`` names tools still allowed to introduce graph shortnames — for
    withholding ``list_graphs`` while keeping a router whose whole purpose is to
    name graphs.
    """
    server: Server = Server(
        "okn-benchmark", instructions=instructions_for(level, upstream)
    )

    # Shortnames the agent has demonstrably already got, by using them. Grown
    # from each call's arguments before that call's reply is examined, so a name
    # it asked about always comes back intact.
    seen: set[str] = set()

    @server.list_tools()  # type: ignore[no-untyped-call, untyped-decorator]
    async def _list_tools() -> list[types.Tool]:
        return tools_for(level, upstream, disabled=disabled, guard=guard)

    @server.call_tool()  # type: ignore[untyped-decorator]
    async def _call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        start = time.perf_counter()

        # Before anything else: whatever the agent names in its own arguments,
        # it already had. Recorded even for calls that go on to be refused, so a
        # withheld tool cannot be used to launder a name out of the allowed set.
        if guard:
            seen.update(leaks.find(json.dumps(arguments, ensure_ascii=False)))

        if name == SUBMIT_TOOL:
            csv = str(arguments.get("csv", ""))
            log.submit(csv)
            log.record(
                ToolCall(
                    name=name,
                    args=f"{len(csv)} chars of CSV",
                    duration_s=round(time.perf_counter() - start, 3),
                    ok=True,
                )
            )
            return _say("Answer recorded.")

        if name == NEUTRAL_TOOL:
            query = str(arguments.get("query", ""))
            try:
                out = await run_sparql(query, timeout=timeout)
            except SparqlError as exc:
                # Plain endpoint error, no added hints: diagnostic help is
                # guidance, and guidance belongs to level C.
                message = str(exc).splitlines()[0][:600]
                log.record(
                    ToolCall(
                        name=name,
                        args=_args(arguments),
                        duration_s=round(time.perf_counter() - start, 3),
                        ok=False,
                        error=message,
                    )
                )
                return _say(f"ERROR: {message}", is_error=True)

            rows = out["rows"]
            payload = json.dumps(
                {"row_count": len(rows), "rows": rows}, ensure_ascii=False
            )
            log.record(
                ToolCall(
                    name=name,
                    args=_args(arguments),
                    duration_s=round(time.perf_counter() - start, 3),
                    ok=True,
                    row_count=len(rows),
                    result=_clip(payload, name),
                    result_chars=len(payload),
                )
            )
            return _say(payload)

        if name in disabled:
            # Hiding the tool from tools/list is not enough. The proxy's tools
            # arrive deferred, so the agent reaches them through ToolSearch, and
            # a name it has already seen -- in an earlier turn, or guessed from
            # the server's instructions -- would otherwise be forwarded and the
            # ablation would measure nothing.
            #
            # Logged rather than dropped: an agent reaching for a withheld tool
            # is evidence that the tool was load-bearing, and it is evidence no
            # score can give. The message it sees is the ordinary unknown-tool
            # one, because "this exists but was taken away" is guidance, and
            # guidance is the thing being controlled for.
            log.record(
                ToolCall(
                    name=name,
                    args=_args(arguments),
                    duration_s=round(time.perf_counter() - start, 3),
                    ok=False,
                    error=WITHHELD,
                )
            )
            return _say(f"ERROR: unknown tool {name}", is_error=True)

        if upstream is None:
            return _say(f"ERROR: unknown tool {name}", is_error=True)

        try:
            result = await upstream.call(name, arguments)
        except Exception as exc:
            message = str(exc).splitlines()[0][:600]
            log.record(
                ToolCall(
                    name=name,
                    args=_args(arguments),
                    duration_s=round(time.perf_counter() - start, 3),
                    ok=False,
                    error=message,
                )
            )
            return _say(f"ERROR: {message}", is_error=True)

        removed: set[str] = set()
        if guard and name not in exempt:
            result, removed = _scrub_result(result, seen)

        text = _content_text(result)
        log.record(
            ToolCall(
                name=name,
                args=_args(arguments),
                duration_s=round(time.perf_counter() - start, 3),
                ok=not result.isError,
                error=None,
                row_count=_row_count(text) if _is_query(name) else None,
                result=_clip(text, name),
                result_chars=len(text),
                redacted=sorted(removed),
            )
        )
        # Forwarded verbatim, structuredContent included. Rewriting a
        # server's output here would hide a real difference between servers
        # -- and dropping structuredContent trips the SDK's outputSchema
        # validation, since the forwarded tool definition still declares one.
        return result

    return server


async def serve_stdio(server: Server) -> None:
    """Run the proxy over stdio until the client disconnects."""
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())
