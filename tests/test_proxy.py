import json

import mcp.types as types
import pytest

from okn_benchmark import graphs, leaks
from okn_benchmark.proxy import (
    NEUTRAL_TOOL,
    SUBMIT_TOOL,
    CallLog,
    ToolCall,
    build_server,
    instructions_for,
    preamble,
    tools_for,
)
from okn_benchmark.upstream import Upstream


def fake_upstream(tool_names=("sparql_query", "get_schema"), instructions="GUIDANCE"):
    tools = [
        types.Tool(name=n, description=f"{n} desc", inputSchema={"type": "object"})
        for n in tool_names
    ]
    return Upstream(
        session=None,  # type: ignore[arg-type]
        tools=tools,
        instructions=instructions,
        server_info={"name": "fake", "version": "0"},
    )


# --- what the agent is allowed to see --------------------------------------


def test_level_a_exposes_only_the_floor_and_the_answer_channel():
    names = [t.name for t in tools_for("A", fake_upstream())]
    assert names == [NEUTRAL_TOOL, SUBMIT_TOOL]


def test_level_a_strips_the_servers_instructions():
    # The whole point of the level: Claude Code injects a server's instructions
    # into its system prompt and offers no flag to suppress them, so the proxy
    # declaring none is the only way to run without them.
    assert instructions_for("A", fake_upstream(instructions="GUIDANCE")) == ""


def test_level_a_is_identical_whatever_the_server():
    # Level A is the shared control. If it differed per server it would not be
    # one, and C - A would not be comparable across servers.
    a = tools_for("A", fake_upstream(("sparql_query",), "one"))
    b = tools_for("A", fake_upstream(("query", "list_graphs"), "another"))
    assert [t.name for t in a] == [t.name for t in b]
    assert a[0].description == b[0].description


def test_level_a_needs_no_server_at_all():
    assert [t.name for t in tools_for("A", None)] == [NEUTRAL_TOOL, SUBMIT_TOOL]
    assert instructions_for("A", None) == ""


def test_level_c_forwards_everything_plus_the_answer_channel():
    up = fake_upstream(("sparql_query", "get_schema", "list_kgs"))
    names = [t.name for t in tools_for("C", up)]
    assert names == ["sparql_query", "get_schema", "list_kgs", SUBMIT_TOOL]
    assert instructions_for("C", up) == "GUIDANCE"


def test_level_c_requires_a_server():
    with pytest.raises(ValueError, match="needs a server"):
        tools_for("C", None)


# --- withholding tools: the per-tool ablation ------------------------------


def test_a_withheld_tool_is_not_offered():
    up = fake_upstream(("query", "route_query", "get_schema"))
    names = [t.name for t in tools_for("C", up, disabled=frozenset({"route_query"}))]
    assert names == ["query", "get_schema", SUBMIT_TOOL]


def test_the_answer_channel_survives_any_withholding():
    # submit_csv is injected after the filter, so it cannot be ablated away.
    # An episode with nowhere to put its answer measures nothing at all.
    up = fake_upstream(("query",))
    names = [
        t.name for t in tools_for("C", up, disabled=frozenset({SUBMIT_TOOL, "query"}))
    ]
    assert names == [SUBMIT_TOOL]


def test_withholding_does_not_reach_the_floor():
    # Level A is a fixed control; its one tool is what makes it comparable.
    up = fake_upstream(("query",))
    names = [t.name for t in tools_for("A", up, disabled=frozenset({NEUTRAL_TOOL}))]
    assert names == [NEUTRAL_TOOL, SUBMIT_TOOL]


def test_withholding_nothing_changes_nothing():
    up = fake_upstream(("query", "get_schema"))
    assert [t.name for t in tools_for("C", up)] == [
        t.name for t in tools_for("C", up, disabled=frozenset())
    ]


# --- the level-A preamble --------------------------------------------------


def test_preamble_carries_the_calling_convention_only():
    text = preamble()
    # Prerequisites: without these the floor cannot form a valid query at all.
    assert "GRAPH" in text
    assert "purl.org/okn/frink/kg/" in text
    for name in ("spoke-okn", "ubergraph", "oard-kg"):
        assert name in text
    # Guidance: must not be here, or the floor stops being a floor.
    for leaked in ("rdfs:label", "biolink", "predicate", "crosswalk", "ontology"):
        assert leaked not in text.lower()


def test_preamble_lists_every_served_graph_and_nothing_else():
    # The list is the level-A floor's addressing vocabulary. Anything missing
    # makes a graph unreachable; anything extra is a name that does not resolve.
    _, _, tail = preamble().partition("Valid shortnames:\n")
    listed = {line.strip() for line in tail.splitlines() if line.strip()}
    assert listed == set(graphs.shortnames())


# --- the call log ----------------------------------------------------------


def call(name, *, duration=0.1, ok=True, rows=None):
    return ToolCall(name=name, args="{}", duration_s=duration, ok=ok, row_count=rows)


def test_metrics_report_tools_used_in_order():
    log = CallLog()
    for c in [call("get_schema"), call("sparql_query", rows=3), call("get_schema")]:
        log.record(c)
    m = log.metrics()
    assert m["tool_sequence"] == ["get_schema", "sparql_query", "get_schema"]
    assert m["tool_calls"] == {"get_schema": 2, "sparql_query": 1}
    assert m["tools_used"] == ["get_schema", "sparql_query"]
    assert m["total_calls"] == 3


def test_metrics_split_queries_by_outcome():
    log = CallLog()
    log.record(call("sparql_query", rows=5))
    log.record(call("sparql_query", ok=False))
    log.record(call("get_schema"))
    m = log.metrics()
    assert m["queries_run"] == 2
    assert m["queries_ok"] == 1
    assert m["queries_errored"] == 1


def test_server_time_sums_only_upstream_calls():
    log = CallLog()
    log.record(call("sparql_query", duration=1.5, rows=1))
    log.record(call("get_schema", duration=0.25))
    assert log.server_time_s == 1.75


def test_submission_is_tracked():
    log = CallLog()
    assert log.metrics()["submitted"] is False
    log.submitted_csv = "a,b\n1,2\n"
    assert log.metrics()["submitted"] is True


# --- withheld calls are refused at the boundary, not just hidden -----------


class ExplodingUpstream(Upstream):
    """An upstream that fails the test if it is ever reached."""

    def __init__(self, tool_names):
        up = fake_upstream(tool_names)
        super().__init__(
            session=None,  # type: ignore[arg-type]
            tools=up.tools,
            instructions=up.instructions,
            server_info=up.server_info,
        )

    async def call(self, name, arguments):  # pragma: no cover - must not run
        raise AssertionError(f"withheld tool {name} was forwarded upstream")


async def _call(server, name, arguments):
    """Invoke the server's registered call_tool handler directly."""
    handler = server.request_handlers[types.CallToolRequest]
    request = types.CallToolRequest(
        method="tools/call",
        params=types.CallToolRequestParams(name=name, arguments=arguments),
    )
    return (await handler(request)).root


async def test_a_withheld_tool_is_refused_rather_than_forwarded():
    # The point of the guard. The proxy's tools arrive deferred, so the agent
    # finds them through ToolSearch; a name it already knows would otherwise be
    # forwarded and the ablation would measure nothing.
    log = CallLog()
    server = build_server(
        "C",
        log,
        upstream=ExplodingUpstream(("query", "route_query")),
        disabled=frozenset({"route_query"}),
    )
    result = await _call(server, "route_query", {"q": "cardiomyopathy"})

    assert result.isError
    assert "unknown tool" in result.content[0].text
    # Not "withheld": telling the agent a tool exists but was taken away is
    # guidance, and guidance is what these arms control for.
    assert "withheld" not in result.content[0].text.lower()


async def test_the_attempt_to_reach_a_withheld_tool_is_recorded():
    log = CallLog()
    server = build_server(
        "C",
        log,
        upstream=ExplodingUpstream(("query", "route_query")),
        disabled=frozenset({"route_query"}),
    )
    await _call(server, "route_query", {"q": "x"})
    await _call(server, "route_query", {"q": "y"})

    # Reaching for a withheld tool is evidence it was load-bearing, and no
    # score can show it.
    assert log.metrics()["withheld_attempts"] == {"route_query": 2}
    assert [c.args for c in log.calls] == ['{"q": "x"}', '{"q": "y"}']


async def test_a_withheld_call_is_not_counted_as_use_or_as_a_failed_query():
    # It never reached the server, so it is neither a tool the arm had nor a
    # query the server got wrong.
    log = CallLog()
    server = build_server(
        "C",
        log,
        upstream=ExplodingUpstream(("query", "multi_graph_query")),
        disabled=frozenset({"multi_graph_query"}),
    )
    await _call(server, "multi_graph_query", {"q": "x"})

    m = log.metrics()
    assert m["tools_used"] == []
    assert m["tool_calls"] == {}
    assert m["total_calls"] == 0
    assert m["queries_run"] == 0
    assert m["queries_errored"] == 0
    assert m["server_time_s"] == 0.0
    # But the proxy did serve, so this is not a blocked episode.
    assert m["blocked"] is False


async def test_a_tool_that_was_not_withheld_still_reaches_the_server():
    # The control for the two tests above: without this, ExplodingUpstream
    # never being hit would prove nothing, because it might be unreachable for
    # some other reason entirely. The proxy catches whatever the upstream
    # raises and reports it, so the give-away is the message coming back.
    log = CallLog()
    server = build_server(
        "C",
        log,
        upstream=ExplodingUpstream(("query", "route_query")),
        disabled=frozenset({"route_query"}),
    )
    result = await _call(server, "query", {"q": "x"})

    assert result.isError
    assert "was forwarded upstream" in result.content[0].text
    # And it is logged as a real call, not as a withheld one.
    assert log.metrics()["withheld_attempts"] == {}
    assert log.metrics()["tool_calls"] == {"query": 1}


def test_an_un_ablated_run_reports_no_withheld_attempts():
    log = CallLog()
    log.record(call("get_schema"))
    assert log.metrics()["withheld_attempts"] == {}


# --- the leak guard --------------------------------------------------------
#
# Withholding a tool is not withholding what it does. The server returns its
# whole graph catalogue in an ordinary error reply, which is a working
# replacement for the list_graphs an ablation removes -- 33 of 36 episodes in
# one recorded arm reached it, nine by calling get_schema({"graph_name":
# "list"}).

CATALOGUE = (
    '{"error": "Unknown graph: \'list\'. Available graphs: '
    'spoke-okn, digcfdekg, pankgraph, prokn, nde"}'
)


class ReplyingUpstream(Upstream):
    """An upstream that returns whatever text (and structure) it is given."""

    def __init__(self, tool_names, reply, structured=None):
        up = fake_upstream(tool_names)
        super().__init__(
            session=None,  # type: ignore[arg-type]
            tools=up.tools,
            instructions=up.instructions,
            server_info=up.server_info,
        )
        self._reply = reply
        self._structured = structured

    async def call(self, name, arguments):
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=self._reply)],
            structuredContent=self._structured,
        )


def guarded(reply, *, structured=None, exempt=frozenset(), guard=True):
    log = CallLog()
    server = build_server(
        "C",
        log,
        upstream=ReplyingUpstream(("get_schema", "route_query"), reply, structured),
        disabled=frozenset({"list_graphs"}),
        guard=guard,
        exempt=exempt,
    )
    return log, server


async def test_the_catalogue_never_reaches_the_agent():
    log, server = guarded(CATALOGUE)
    result = await _call(server, "get_schema", {"graph_name": "list"})

    text = result.content[0].text
    for name in ("spoke-okn", "digcfdekg", "pankgraph", "prokn"):
        assert name not in text
    # Still legible as a failed call, so the agent is not left guessing.
    assert "Unknown graph" in text
    assert log.metrics()["leaks_blocked"] == {"get_schema": 1}


async def test_names_the_agent_supplied_come_back_intact():
    # The provenance rule. A reply echoing graphs the agent itself named is not
    # a leak, and redacting it would break ordinary multi-graph work.
    log, server = guarded("rows for spoke-okn and digcfdekg")
    result = await _call(server, "get_schema", {"a": "spoke-okn", "b": "digcfdekg"})
    assert result.content[0].text == "rows for spoke-okn and digcfdekg"
    assert log.metrics()["leaks_blocked"] == {}


async def test_a_name_learned_earlier_stays_allowed_later():
    # `seen` is per episode, not per call: once the agent has used a name, it
    # has it, and later replies may mention it.
    log, server = guarded("about spoke-okn")
    await _call(server, "get_schema", {"graph_name": "spoke-okn"})
    result = await _call(server, "route_query", {"q": "anything"})
    assert "spoke-okn" in result.content[0].text
    assert log.metrics()["leaks_blocked"] == {}


async def test_structured_content_is_redacted_with_the_text():
    # Every tool on the server declares an outputSchema and returns
    # structuredContent. Cutting only the text would leave the names in the
    # payload and desync the two -- the agent reads whichever it likes.
    log, server = guarded(CATALOGUE, structured={"graphs": ["spoke-okn", "prokn"]})
    result = await _call(server, "get_schema", {"graph_name": "list"})
    assert "spoke-okn" not in json.dumps(result.structuredContent)
    assert "spoke-okn" not in result.content[0].text
    assert log.metrics()["leaks_blocked"] == {"get_schema": 1}
    # Named in the log, so the correction is auditable rather than silent.
    assert "spoke-okn" in log.calls[0].redacted


async def test_an_exempt_tool_may_still_name_graphs():
    # Withholding list_graphs while keeping a router: naming graphs is the
    # router's whole job, so the guard must be able to stand aside.
    log, server = guarded(CATALOGUE, exempt=frozenset({"route_query"}))
    result = await _call(server, "route_query", {"q": "x"})
    assert "spoke-okn" in result.content[0].text
    assert log.metrics()["leaks_blocked"] == {}


async def test_the_guard_is_off_when_nothing_was_withheld():
    # A plain all-tools run measures the server as it really is, leaks and all.
    # That is what the frozen results contain, and it stays comparable.
    log, server = guarded(CATALOGUE, guard=False)
    result = await _call(server, "get_schema", {"graph_name": "list"})
    assert "spoke-okn" in result.content[0].text
    assert log.metrics()["leaks_blocked"] == {}


def test_guarded_tool_descriptions_name_no_graphs():
    # The server hardcodes example graphs in its own descriptions -- one names
    # both graphs a cross-graph question needed, deciding it on the first call.
    up = fake_upstream(("get_schema",))
    up.tools[0].description = 'Name of the graph (e.g., "spoke-okn")'
    plain = tools_for("C", up, disabled=frozenset())
    assert "spoke-okn" in (plain[0].description or "")

    scrubbed = tools_for("C", up, disabled=frozenset(), guard=True)
    assert "spoke-okn" not in (scrubbed[0].description or "")
    assert leaks.PLACEHOLDER in (scrubbed[0].description or "")


def test_scrubbing_a_description_does_not_mutate_the_upstream():
    # tools_for is called per tools/list; rewriting in place would compound.
    up = fake_upstream(("get_schema",))
    up.tools[0].description = 'e.g. "spoke-okn"'
    tools_for("C", up, disabled=frozenset(), guard=True)
    assert "spoke-okn" in (up.tools[0].description or "")


def test_log_dump_round_trips(tmp_path):
    log = CallLog()
    log.record(call("sparql_query", rows=2))
    log.submitted_csv = "a\n1\n"
    path = tmp_path / "calls.json"
    log.dump(path)
    payload = json.loads(path.read_text())
    assert payload["calls"][0]["name"] == "sparql_query"
    assert payload["metrics"]["queries_ok"] == 1


def test_the_query_is_logged_in_full():
    # The query an agent finally ran is the point of auditing a result. An
    # earlier 400-character cap truncated exactly that, leaving the decisive
    # artefact unrecoverable.
    log = CallLog()
    query = "SELECT * WHERE { ?s ?p ?o } # " + "x" * 2000
    log.record(
        ToolCall("run_sparql", json.dumps({"query": query}), 1.0, True, row_count=1)
    )
    assert query in log.calls[0].args


def test_a_runaway_payload_is_still_bounded():
    from okn_benchmark.proxy import MAX_ARGS, _args

    assert len(_args({"query": "x" * (MAX_ARGS * 2)})) == MAX_ARGS


# --- what came back --------------------------------------------------------
#
# Arguments show what the agent asked; only the result shows whether the answer
# mattered. Without it, "called route_query, then queried the right graph" reads
# identically to "called route_query, ignored it, knew the graph anyway" — and
# the second is the reading under which a routing tool gets unearned credit.


def test_a_forwarded_result_is_recorded():
    from okn_benchmark.proxy import _content_text

    result = types.CallToolResult(
        content=[types.TextContent(type="text", text="biomarkerkg")]
    )
    assert _content_text(result) == "biomarkerkg"


def test_several_content_blocks_are_joined():
    from okn_benchmark.proxy import _content_text

    result = types.CallToolResult(
        content=[
            types.TextContent(type="text", text="first"),
            types.TextContent(type="text", text="second"),
        ]
    )
    assert _content_text(result) == "first\nsecond"


def test_a_result_is_clipped_so_query_rows_cannot_swamp_the_log():
    from okn_benchmark.proxy import MAX_RESULT, _clip, _content_text

    result = types.CallToolResult(
        content=[types.TextContent(type="text", text="x" * (MAX_RESULT * 3))]
    )
    text = _clip(_content_text(result), "get_schema")
    assert len(text) == MAX_RESULT
    assert text.endswith("...")


def test_a_non_text_block_is_noted_not_rendered():
    from okn_benchmark.proxy import _content_text

    result = types.CallToolResult(
        content=[
            types.ImageContent(type="image", data="deadbeef", mimeType="image/png")
        ]
    )
    assert "ImageContent" in _content_text(result)


def test_a_clipped_result_records_its_true_length():
    from okn_benchmark.proxy import _content_text

    # 32KB kept out of a 146KB router reply reads as "the router returned
    # little" unless the real size travels with it.
    result = types.CallToolResult(
        content=[types.TextContent(type="text", text="x" * 146_458)]
    )
    assert len(_content_text(result)) == 146_458


def test_the_result_survives_the_dump(tmp_path):
    log = CallLog()
    log.record(ToolCall("route_query", "{}", 0.2, True, result="biomarkerkg"))
    path = tmp_path / "calls.json"
    log.dump(path)
    assert json.loads(path.read_text())["calls"][0]["result"] == "biomarkerkg"


def test_a_forwarded_query_gets_a_row_count():
    # The neutral tool knows its own row count; a forwarded one returns whatever
    # shape its server likes. Without this, an all-tools episode records no row
    # count at all -- and tracing which query surfaced a given row is guesswork.
    from okn_benchmark.proxy import _row_count

    assert _row_count(json.dumps({"row_count": 2, "rows": [{"a": 1}, {"a": 2}]})) == 2
    assert _row_count(json.dumps({"results": {"bindings": [{}, {}, {}]}})) == 3
    assert _row_count(json.dumps([{"a": 1}])) == 1


def test_an_unrecognisable_result_counts_nothing_rather_than_guessing():
    # A miss costs a metric, never a score -- the same stance _is_query takes.
    from okn_benchmark.proxy import _row_count

    assert _row_count("not json at all") is None
    assert _row_count(json.dumps({"schema": "prose about a graph"})) is None


# --- schema introspection: the substitution the ablated arm falls back on ---


def test_predicate_enumeration_counts_as_introspection():
    # The exact shape the sparql-only floor used 158 times across 12 questions.
    q = (
        "SELECT ?p (COUNT(*) AS ?c) WHERE { GRAPH <https://purl.org/okn/frink/kg/"
        "spoke-okn> { ?s ?p ?o } } GROUP BY ?p ORDER BY DESC(?c) LIMIT 200"
    )
    log = CallLog()
    log.record(ToolCall(name="query", args=q, duration_s=0.1, ok=True, row_count=200))
    assert log.metrics()["queries_introspective"] == 1


def test_an_ordinary_answer_query_is_not_introspection():
    q = (
        "SELECT ?geneSymbol ?traitName WHERE { GRAPH <x> { ?g rdfs:label "
        "?geneSymbol . ?g :assoc ?t } } ORDER BY ?geneSymbol"
    )
    log = CallLog()
    log.record(ToolCall(name="query", args=q, duration_s=0.1, ok=True, row_count=10))
    assert log.metrics()["queries_introspective"] == 0


def test_introspection_is_a_subset_of_queries_run():
    log = CallLog()
    log.record(
        ToolCall(
            name="query",
            args="SELECT ?x WHERE {}",
            duration_s=0.1,
            ok=True,
            row_count=1,
        )
    )
    log.record(
        ToolCall(
            name="query",
            args="SELECT ?p { ?s ?p ?o } GROUP BY ?p",
            duration_s=0.1,
            ok=True,
            row_count=9,
        )
    )
    m = log.metrics()
    assert m["queries_run"] == 2
    assert m["queries_introspective"] == 1
