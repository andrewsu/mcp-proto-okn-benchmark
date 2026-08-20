import pytest

from okn_benchmark.results import Attempt, CellResult, QuestionResult, parse_csv
from okn_benchmark.score import compare

# --- CSV parsing -----------------------------------------------------------


def test_plain_csv():
    assert parse_csv("a,b\n1,2\n3,4\n") == [
        {"a": "1", "b": "2"},
        {"a": "3", "b": "4"},
    ]


def test_fenced_block_is_unwrapped():
    # Models emit these often enough that rejecting one would measure
    # formatting rather than querying.
    assert parse_csv("```csv\na,b\n1,2\n```\n") == [{"a": "1", "b": "2"}]


def test_fenced_block_without_language():
    assert parse_csv("```\na\n1\n```") == [{"a": "1"}]


def test_blank_lines_are_dropped():
    assert parse_csv("a\n1\n\n2\n") == [{"a": "1"}, {"a": "2"}]


def test_empty_input():
    assert parse_csv("") == []
    assert parse_csv("   \n") == []


def test_header_only():
    assert parse_csv("a,b\n") == []


def test_quoted_values_with_commas():
    rows = parse_csv('name,n\n"Doña Ana County, NM",5\n')
    assert rows == [{"name": "Doña Ana County, NM", "n": "5"}]


def test_ragged_row_keeps_named_cells():
    rows = parse_csv("a,b\n1\n")
    assert rows[0]["a"] == "1"


def test_csv_round_trips_into_scoring():
    reference = [{"place": "Zuni Pueblo", "prevalence": 11.8}]
    rows = parse_csv("place,prevalence\nZuni Pueblo,11.8\n")
    assert compare(reference, rows).strict.exact


# --- aggregation -----------------------------------------------------------


def attempt(exact, *, index=1, metrics=None, wall=10.0, agent=0.0):
    ref = [{"a": "1"}]
    cand = [{"a": "1"}] if exact else [{"a": "2"}]
    return Attempt(
        index=index,
        comparison=compare(ref, cand),
        metrics=metrics or {},
        wall_s=wall,
        agent_s=agent,
    )


def q(rid, *, exact=None, outcomes=None, metrics=None, wall=10.0, skipped=False):
    """One question. `outcomes` is a list of per-attempt pass/fail."""
    results = outcomes if outcomes is not None else [bool(exact)]
    return QuestionResult(
        id=rid,
        tier="simple",
        tags=["spoke-okn"],
        attempts=[]
        if skipped
        else [
            attempt(ok, index=i, metrics=metrics, wall=wall)
            for i, ok in enumerate(results, start=1)
        ],
        skipped=skipped,
    )


def test_summary_counts_only_scored_questions():
    cell = CellResult(
        meta={},
        questions=[
            q("a", exact=True),
            q("b", exact=False),
            q("c", exact=False, skipped=True),
        ],
    )
    s = cell.summary()
    assert s["n"] == 2
    assert s["exact"] == 1


def test_ground_truth_diffs_against_a_submitted_answer(tmp_path):
    # The whole point of writing ground truth as CSV is that it can be diffed
    # against answer.csv. csv defaults to \r\n while agents submit \n, so a
    # correct answer used to differ on every line -- invisibly, since the two
    # render identically on screen.
    from okn_benchmark.results import write_csv

    path = write_csv([{"a": "1", "b": "2"}], ["a", "b"], tmp_path / "ground_truth.csv")
    written = path.read_bytes()
    assert b"\r" not in written
    assert written == b"a,b\n1,2\n"


def test_strict_never_exceeds_normalized():
    # Normalization can only turn a miss into a match, so strict above exact is
    # impossible when both are measured the same way. It used to happen:
    # `strict_exact` read attempt 1 alone while `exact` aggregated over every
    # attempt, putting a one-episode sample in a table of all-episode figures.
    cell = CellResult(
        meta={},
        questions=[
            q("flaky", outcomes=[True, False, True]),
            q("solid", outcomes=[True, True, True]),
        ],
    )
    s = cell.summary()
    assert s["exact"] == 1
    assert s["strict_exact"] == 1
    assert s["strict_exact"] <= s["exact"]


def test_summary_aggregates_tool_usage():
    cell = CellResult(
        meta={},
        questions=[
            q("a", exact=True, metrics={"tool_calls": {"get_schema": 2, "q": 1}}),
            q("b", exact=True, metrics={"tool_calls": {"get_schema": 1}}),
        ],
    )
    s = cell.summary()
    assert s["tool_calls"] == {"get_schema": 3, "q": 1}
    assert s["distinct_tools"] == ["get_schema", "q"]


def test_summary_splits_timing():
    cell = CellResult(
        meta={},
        questions=[q("a", exact=True, metrics={"server_time_s": 4.0}, wall=10.0)],
    )
    cell.questions[0].attempts[0].agent_s = 6.0
    s = cell.summary()
    assert s["wall_s"] == 10.0
    assert s["server_s"] == 4.0
    assert s["agent_s"] == 6.0


def test_empty_cell():
    assert CellResult(meta={}, questions=[]).summary() == {"n": 0}


def test_dump_round_trips(tmp_path):
    import json

    cell = CellResult(meta={"level": "A"}, questions=[q("a", exact=True)])
    path = tmp_path / "results.json"
    cell.dump(path)
    payload = json.loads(path.read_text())
    assert payload["meta"]["level"] == "A"
    assert payload["summary"]["exact"] == 1
    assert payload["questions"][0]["id"] == "a"


# --- repeats ---------------------------------------------------------------
#
# One episode cannot tell "the agent cannot do this" from "the agent does this
# sometimes". Repeats separate them, and the gap between `exact` (always) and
# `ever_exact` is the flakiness.


def test_a_question_that_always_passes():
    r = q("a", outcomes=[True, True, True])
    assert r.runs == 3
    assert r.always_exact and r.ever_exact and not r.flaky
    assert r.exact_rate == 1.0


def test_a_question_that_never_passes():
    r = q("a", outcomes=[False, False])
    assert not r.always_exact and not r.ever_exact and not r.flaky
    assert r.exact_rate == 0.0


def test_a_flaky_question_is_flagged():
    r = q("a", outcomes=[True, False, True])
    assert not r.always_exact
    assert r.ever_exact
    assert r.flaky
    assert r.exact_rate == pytest.approx(2 / 3)


def test_one_run_is_never_flaky():
    assert not q("a", outcomes=[True]).flaky
    assert not q("a", outcomes=[False]).flaky


def test_summary_separates_always_from_ever():
    cell = CellResult(
        meta={},
        questions=[
            q("always", outcomes=[True, True]),
            q("flaky", outcomes=[True, False]),
            q("never", outcomes=[False, False]),
        ],
    )
    s = cell.summary()
    assert s["exact"] == 1  # always
    assert s["ever_exact"] == 2  # always + flaky
    assert s["flaky"] == 1
    assert s["exact_rate"] == pytest.approx((1.0 + 0.5 + 0.0) / 3)
    assert s["runs_per_question"] == 2


def test_exact_rate_matches_the_old_meaning_at_one_run():
    # Backwards compatible: with one attempt each, the mean rate is just the
    # pass fraction, so a single-run report reads exactly as before.
    cell = CellResult(meta={}, questions=[q("a", exact=True), q("b", exact=False)])
    s = cell.summary()
    assert s["exact_rate"] == 0.5
    assert s["exact"] == 1


def test_effort_metrics_are_averaged_not_summed_across_repeats():
    # A cell run three times must stay comparable with one run once, rather
    # than appearing to do three times the work.
    m = {"queries_run": 6, "tool_calls": {"sparql_query": 6}}
    once = CellResult(meta={}, questions=[q("a", outcomes=[True], metrics=m)])
    thrice = CellResult(
        meta={}, questions=[q("a", outcomes=[True, True, True], metrics=m)]
    )
    assert once.summary()["queries_run"] == thrice.summary()["queries_run"]
    assert once.summary()["tool_calls"] == thrice.summary()["tool_calls"]


def test_attempts_are_serialized_individually():
    d = q("a", outcomes=[True, False]).as_dict()
    assert d["runs"] == 2
    assert d["exact_count"] == 1
    assert d["flaky"] is True
    assert [a["index"] for a in d["attempts"]] == [1, 2]
    assert [a["exact"] for a in d["attempts"]] == [True, False]


# --- blocked episodes ------------------------------------------------------
#
# An episode where the proxy failed to start reaches the agent with no tools.
# It cannot answer, submits nothing, and used to score identically to a wrong
# answer — attributing a plumbing failure to the server under test.

#: What the proxy writes when it never served.
BLOCKED = {"total_calls": 0, "submitted": False, "blocked": True}
#: What it writes for a normal episode.
RAN = {"total_calls": 9, "submitted": True, "queries_run": 8, "tool_calls": {"q": 8}}


def blocked_attempt(index=1, reason=None):
    return Attempt(
        index=index,
        comparison=None,
        metrics={**BLOCKED, "startup_error": reason},
        wall_s=28.0,
        error="no CSV submitted",
    )


def test_a_blocked_episode_is_not_counted_as_a_miss():
    r = QuestionResult(
        id="a",
        tier="hard",
        tags=[],
        attempts=[attempt(True, index=1), blocked_attempt(2), attempt(True, index=3)],
    )
    assert r.runs == 3
    assert r.attempted == 2
    assert r.blocked_count == 1
    # Two episodes ran and both matched. The old reading was 2/3 = 67%.
    assert r.exact_rate == 1.0
    assert r.always_exact
    assert not r.flaky


def test_a_blocked_episode_does_not_masquerade_as_flakiness():
    r = QuestionResult(
        id="a", tier=None, tags=[], attempts=[attempt(True), blocked_attempt(2)]
    )
    assert not r.flaky


def test_a_real_miss_is_still_a_miss_beside_a_blocked_one():
    # The exclusion must not swallow genuine failures.
    r = QuestionResult(
        id="a",
        tier=None,
        tags=[],
        attempts=[attempt(True), attempt(False, index=2), blocked_attempt(3)],
    )
    assert r.attempted == 2
    assert r.exact_rate == 0.5
    assert r.flaky


def test_a_question_blocked_throughout_is_not_a_pass():
    r = QuestionResult(
        id="a", tier=None, tags=[], attempts=[blocked_attempt(1), blocked_attempt(2)]
    )
    assert r.blocked_out
    assert not r.always_exact and not r.ever_exact
    assert r.exact_rate == 0.0
    assert r.note == "nothing measured — no episode reached the tools"


def test_the_reason_travels_with_the_result():
    r = QuestionResult(
        id="a",
        tier=None,
        tags=[],
        attempts=[attempt(True), blocked_attempt(2, reason="ConnectError: timed out")],
    )
    assert r.blocked_reason == "ConnectError: timed out"
    assert "ConnectError: timed out" in (r.note or "")
    assert r.as_dict()["blocked"] == 1
    assert r.as_dict()["attempted"] == 1


def test_blocked_episodes_do_not_deflate_timing_or_tool_counts():
    ran = Attempt(
        index=1,
        comparison=compare([{"a": "1"}], [{"a": "1"}]),
        metrics={**RAN, "server_time_s": 6.0},
        wall_s=100.0,
    )
    r = QuestionResult(id="a", tier=None, tags=[], attempts=[ran, blocked_attempt(2)])
    # The blocked episode contributed 0 queries and 28s of nothing; averaging
    # it in would report the server as both faster and more efficient.
    assert r.mean_queries == 8.0
    assert r.mean_tool_calls == {"q": 8.0}
    assert r.wall_s == 100.0
    assert r.server_s == 6.0


def test_an_episode_that_answered_is_never_blocked():
    # A comparison exists only because a CSV was submitted.
    a = Attempt(index=1, comparison=compare([{"a": "1"}], [{"a": "1"}]), metrics={})
    assert not a.blocked


def test_missing_metrics_do_not_silently_excuse_a_failure():
    # Concluding "blocked" from absent evidence would drop real failures out of
    # the denominator — the one direction that inflates a score.
    a = Attempt(index=1, comparison=None, metrics={}, error="agent timed out")
    assert not a.blocked
    r = QuestionResult(id="a", tier=None, tags=[], attempts=[a])
    assert r.attempted == 1
    assert r.exact_rate == 0.0


def test_summary_reports_blocked_episodes():
    good = QuestionResult(id="a", tier=None, tags=[], attempts=[attempt(True)])
    mixed = QuestionResult(
        id="b", tier=None, tags=[], attempts=[attempt(True), blocked_attempt(2)]
    )
    s = CellResult(meta={}, questions=[good, mixed]).summary()
    assert s["blocked_episodes"] == 1
    assert s["blocked_out"] == 0
    assert s["exact"] == 2  # both questions passed everything that ran
