import json

from okn_benchmark import paths
from okn_benchmark.report import render, render_markdown, write_summaries
from okn_benchmark.results import parse_csv


def condition(
    root,
    name,
    *,
    level,
    hint,
    server="-",
    exact=1,
    n=2,
    tier="simple",
    corpus="/corpus/demo",
    tools=None,
    questions=None,
    repeat=1,
    ever=None,
    flaky=0,
    model="opus",
    model_resolved="claude-opus-5",
    effort="high",
    claude_version="2.1.226",
    excluded=None,
    withheld=None,
    reached=None,
):
    """Write one condition into a runs root, as `run` would."""
    payload = {
        "meta": {
            "condition": name,
            "level": level,
            "kg_hint": hint,
            "server": server,
            "tier": tier,
            "repeat": repeat,
            "model": model,
            "model_resolved": model_resolved,
            "effort": effort,
            "claude_version": claude_version,
            "corpus": {"root": corpus},
            "excluded": excluded or [],
            "disabled_tools": list(withheld or []),
        },
        "summary": {
            "n": n,
            "exact": exact,
            "ever_exact": exact if ever is None else ever,
            "flaky": flaky,
            "exact_rate": exact / n if n else 0,
            "runs_per_question": repeat,
            "ordered_exact": exact,
            "strict_exact": exact,
            "mean_f1": exact / n if n else 0,
            "submitted": n,
            "queries_run": 5,
            "queries_errored": 0,
            "tool_calls": tools or {"run_sparql": 5},
            "distinct_tools": sorted(tools or {"run_sparql": 5}),
            "wall_s": 60.0,
            "server_s": 20.0,
            "agent_s": 40.0,
            "withheld_attempts": reached or {},
        },
        "questions": questions or [],
    }
    out = paths.condition_json(root, name)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload), encoding="utf-8")
    return root


def question(qid, *, exact, runs=1, diagnosis=None, attempts=None):
    return {
        "id": qid,
        "tier": "simple",
        "tags": ["spoke-okn"],
        "skipped": False,
        "error": None,
        "diagnosis": diagnosis,
        "runs": runs,
        "exact_count": runs if exact else 0,
        "flaky": False,
        "comparison": {
            "normalized": {
                "exact": exact,
                "ordered_exact": exact,
                "f1": 1.0 if exact else 0.0,
            }
        },
        "metrics": {"queries_run": 5, "tool_calls": {"run_sparql": 5}},
        "timing": {"wall_s": 30.0, "server_s": 5.0, "reference_s": 2.7},
        "attempts": attempts
        if attempts is not None
        else [
            {
                "index": 1,
                "exact": exact,
                "ordered_exact": exact,
                "f1": 1.0 if exact else 0.0,
                "error": None,
                "diagnosis": diagnosis,
                "metrics": {"queries_run": 5, "tool_calls": {"run_sparql": 5}},
                "timing": {"wall_s": 30.0, "server_s": 5.0},
            }
        ],
    }


# --- discovery -------------------------------------------------------------


def test_no_results(tmp_path):
    assert "No results found" in render(tmp_path)


def test_conditions_are_discovered_from_the_index(tmp_path):
    condition(tmp_path, "sparql-only__kg-not-named", level="A", hint="none")
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        exact=2,
    )
    out = render(tmp_path)
    assert "Scores" in out
    assert "Effort and cost" in out


def test_an_excluded_question_is_named_not_merely_absent(tmp_path):
    # Dropping a question shrinks every count. Without the exclusion beside
    # them, a corpus of thirteen with one withheld reads as a corpus of twelve.
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        excluded=[{"id": "ubergraph_simple", "reason": "not part of the benchmark"}],
    )
    out = render(tmp_path)
    assert "Excluded" in out
    assert "ubergraph_simple" in out
    assert "not part of the benchmark" in out


def test_the_markdown_leaves_exclusions_to_the_terminal_report(tmp_path):
    # The markdown is the document handed to someone else; the exclusion lives
    # in `conditions/<name>.json` and in `report <root>` for whoever audits it.
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        excluded=[{"id": "ubergraph_simple", "reason": "not part of the benchmark"}],
    )
    assert "**Excluded**" not in render_markdown(tmp_path)
    assert "Excluded" in render(tmp_path)


def test_no_exclusion_line_when_nothing_was_excluded(tmp_path):
    condition(tmp_path, "sparql-only__kg-not-named", level="A", hint="none")
    assert "Excluded" not in render(tmp_path)
    assert "**Excluded**" not in render_markdown(tmp_path)


def test_renders_tools_actually_called(tmp_path):
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        tools={"sparql_query": 3, "get_schema": 1},
    )
    out = render(tmp_path)
    # The attributive answer: a tool never called contributes nothing.
    assert "get_schema" in out
    assert "sparql_query" in out


# --- deltas ----------------------------------------------------------------


def test_tools_delta(tmp_path):
    condition(
        tmp_path, "sparql-only__kg-not-named", level="A", hint="none", exact=1, n=2
    )
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        exact=2,
        n=2,
    )
    out = render(tmp_path)
    assert "What do the server's tools add?" in out
    assert "50% → 100% +50%" in " ".join(out.split())


def test_kg_hint_delta(tmp_path):
    condition(
        tmp_path, "sparql-only__kg-not-named", level="A", hint="none", exact=0, n=2
    )
    condition(tmp_path, "sparql-only__kg-named", level="A", hint="tags", exact=1, n=2)
    out = render(tmp_path)
    assert "What is naming the KG worth?" in out
    assert "0% → 50% +50%" in " ".join(out.split())


def test_deltas_are_not_computed_across_tiers(tmp_path):
    # Subtracting a hard-tier score from a simple-tier one looks like a finding
    # and is not one.
    condition(
        tmp_path, "sparql-only__kg-not-named", level="A", hint="none", tier="simple"
    )
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        exact=0,
        tier="hard",
    )
    assert "What do the server's tools add?" not in render(tmp_path)


def test_deltas_are_not_computed_across_corpora(tmp_path):
    condition(
        tmp_path, "sparql-only__kg-not-named", level="A", hint="none", corpus="/one"
    )
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        corpus="/two",
    )
    assert "What do the server's tools add?" not in render(tmp_path)


def test_two_servers_each_get_a_delta(tmp_path):
    condition(
        tmp_path, "sparql-only__kg-not-named", level="A", hint="none", exact=1, n=2
    )
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        exact=2,
        n=2,
    )
    condition(
        tmp_path,
        "mcp-proto-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-proto-okn",
        exact=0,
        n=2,
    )
    assert render(tmp_path).count("What do the server's tools add?") == 2


# --- markdown --------------------------------------------------------------


def test_markdown_has_a_table_per_question(tmp_path):
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        questions=[
            question("spoke-okn_simple", exact=True),
            question("spoke-okn_hard", exact=True),
        ],
    )
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        questions=[
            question("spoke-okn_simple", exact=False, diagnosis="one field off"),
            question("spoke-okn_hard", exact=True),
        ],
    )
    out = render_markdown(tmp_path)
    assert "### `spoke-okn_simple`" in out
    assert "### `spoke-okn_hard`" in out
    simple = out.split("### `spoke-okn_simple`")[1].split("###")[0]
    assert "SPARQL only · KG not named" in simple
    assert "mcp-okn, all tools · KG not named" in simple


def test_per_question_row_aggregates_every_column_over_attempts(tmp_path):
    # Regression. `comparison` and `metrics` in result.json describe attempt 1
    # alone, while `exact_count`/`timing` describe all of them. Reading the row
    # off the first two put "F1 1.00" and "Order ✓" beside a "2/3 ⚠" tally.
    attempts = [
        {
            "index": i,
            "exact": i != 2,
            "ordered_exact": i != 2,
            "f1": 1.0 if i != 2 else 0.0,
            "error": None if i != 2 else "no CSV submitted",
            "diagnosis": None,
            "metrics": {
                "queries_run": 12 if i != 2 else 0,
                "tool_calls": {"query": 12} if i != 2 else {},
            },
            "timing": {"wall_s": 100.0, "server_s": 24.0},
        }
        for i in (1, 2, 3)
    ]
    q = question("spoke-okn_hard", exact=False, runs=3, attempts=attempts)
    # What `QuestionResult.as_dict` now stores alongside the first attempt.
    q.update(
        exact_count=2,
        flaky=True,
        f1=round(2 / 3, 4),
        ordered_exact=False,
        mean_queries=8.0,
        mean_tool_calls={"query": 8.0},
    )
    condition(
        tmp_path,
        "mcp-proto-okn-all-tools__kg-named",
        level="C",
        hint="tags",
        server="mcp-proto-okn",
        repeat=3,
        questions=[q],
    )
    # Scoped to the per-question section — the reliability table above it also
    # has a row starting with this condition.
    section = render_markdown(tmp_path).split("### `spoke-okn_hard`")[1]
    row = next(x for x in section.splitlines() if x.startswith("| mcp-proto-okn"))
    assert "2/3 ⚠" in row
    assert "| 0.67 |" in row  # the mean, not attempt 1's 1.00
    assert "| ✗ |" in row  # not every attempt held the order
    assert "`query` ×8" in row  # per-attempt average, not attempt 1's 12
    assert "| 8 |" in row


def test_per_question_table_says_the_columns_are_averages(tmp_path):
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        repeat=3,
        questions=[question("q1", exact=True, runs=3)],
    )
    assert "per-attempt average" in render_markdown(tmp_path)


def test_no_averaging_note_without_repeats(tmp_path):
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        questions=[question("q1", exact=True)],
    )
    assert "per-attempt average" not in render_markdown(tmp_path)


def test_markdown_carries_the_diagnosis(tmp_path):
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        questions=[question("q1", exact=False, diagnosis="no counterpart for name")],
    )
    assert "no counterpart for name" in render_markdown(tmp_path)


def test_markdown_shows_the_answer_key_time(tmp_path):
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        questions=[question("q1", exact=True)],
    )
    assert "answer key itself runs in 2.7s" in render_markdown(tmp_path)


def test_prompt_is_read_from_the_first_attempt(tmp_path):
    # Regression: `--repeat` moved prompt.txt into attempt directories while the
    # reader still looked in the question directory, so every repeated run
    # rendered with the question text silently missing.
    name = "sparql-only__kg-not-named"
    condition(
        tmp_path, name, level="A", hint="none", questions=[question("q1", exact=True)]
    )
    a1 = paths.attempt_dir(tmp_path, "q1", name, 1)
    a1.mkdir(parents=True)
    (a1 / paths.PROMPT_TXT).write_text(
        "The real question, wrapped\nacross lines.\n\nSave the results as a csv file!",
        encoding="utf-8",
    )
    out = render_markdown(tmp_path)
    assert "The real question, wrapped across lines." in out
    # The harness suffix is identical in every arm and described once, above.
    assert "Save the results as a csv file!" not in out


def test_markdown_reports_reliability_when_repeated(tmp_path):
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        repeat=3,
        exact=1,
        ever=2,
        flaky=1,
    )
    out = render_markdown(tmp_path)
    assert "Attempts each" in out
    assert "Always" in out and "Ever" in out
    assert "flakiness" in out.lower()


def test_markdown_keeps_the_simple_table_without_repeats(tmp_path):
    condition(tmp_path, "sparql-only__kg-not-named", level="A", hint="none")
    out = render_markdown(tmp_path)
    assert "Attempts each" not in out
    assert "Right order" in out


def test_markdown_describes_the_question_first_layout(tmp_path):
    condition(tmp_path, "sparql-only__kg-not-named", level="A", hint="none")
    out = render_markdown(tmp_path)
    assert "ground_truth.csv" in out
    assert "<question>_results/" in out
    # command.txt embeds absolute log paths, so it is re-runnable only in place.
    assert "in place" in out


# --- provenance in the header ----------------------------------------------


def test_markdown_states_the_exact_model_not_the_alias(tmp_path):
    condition(tmp_path, "sparql-only__kg-not-named", level="A", hint="none")
    out = render_markdown(tmp_path)
    # `opus` is an alias that moves; the id is what makes the run attributable.
    assert "`claude-opus-5`" in out
    assert "requested as `opus`" in out


def test_markdown_states_effort_and_attempts(tmp_path):
    condition(
        tmp_path, "sparql-only__kg-not-named", level="A", hint="none", effort="high"
    )
    out = render_markdown(tmp_path)
    assert "**Effort** — `high`" in out
    assert "**Attempts** — 1 per question (no repeats)" in out


def test_markdown_states_the_repeat_count(tmp_path):
    condition(tmp_path, "sparql-only__kg-not-named", level="A", hint="none", repeat=3)
    assert "**Attempts** — 3 per question" in render_markdown(tmp_path)


def test_markdown_does_not_pass_off_the_alias_as_the_model(tmp_path):
    # An unresolved run is one whose model is unknown. Printing `opus` alone
    # would read as an exact id and quietly misattribute the result.
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        model_resolved=None,
    )
    out = render_markdown(tmp_path)
    assert "alias unresolved" in out


def test_markdown_reports_settings_that_differ_between_conditions(tmp_path):
    # `--label` lets two runs of one condition differ deliberately, so these
    # cannot be read off the first condition and stated as if they held for all.
    condition(tmp_path, "sparql-only__kg-not-named", level="A", hint="none")
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        effort="low",
        model_resolved="claude-sonnet-5",
    )
    lines = render_markdown(tmp_path).splitlines()
    effort = next(x for x in lines if x.startswith("- **Effort**"))
    model = next(x for x in lines if x.startswith("- **Model**"))
    assert "`high`" in effort and "`low`" in effort
    assert "`claude-opus-5`" in model and "`claude-sonnet-5`" in model


def test_markdown_states_the_agent_build(tmp_path):
    condition(tmp_path, "sparql-only__kg-not-named", level="A", hint="none")
    assert "Claude Code `2.1.226`" in render_markdown(tmp_path)


def test_agent_build_drops_the_product_name(tmp_path):
    # `claude --version` prints "2.1.226 (Claude Code)"; repeating the product
    # name inside a line that already says "Claude Code" carries nothing.
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        claude_version="2.1.226 (Claude Code)",
    )
    out = render_markdown(tmp_path)
    assert "Claude Code `2.1.226`" in out
    assert "(Claude Code)" not in out


def test_a_version_without_a_suffix_is_left_alone(tmp_path):
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        claude_version="unknown",
    )
    assert "Claude Code `unknown`" in render_markdown(tmp_path)


# --- summary CSVs ----------------------------------------------------------


def test_summary_csv_has_a_row_per_attempt(tmp_path):
    attempts = [
        {
            "index": i,
            "exact": i != 3,
            "ordered_exact": i != 3,
            "f1": 1.0 if i != 3 else 0.0,
            "error": None,
            "diagnosis": None if i != 3 else "one field off",
            "metrics": {"queries_run": 4, "tool_calls": {"sparql_query": 4}},
            "timing": {"wall_s": 50.0, "server_s": 6.0},
        }
        for i in (1, 2, 3)
    ]
    condition(
        tmp_path,
        "mcp-okn-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        repeat=3,
        questions=[question("q1", exact=False, runs=3, attempts=attempts)],
    )
    write_summaries(tmp_path)

    rows = parse_csv(paths.run_summary_csv(tmp_path).read_text())
    # A flaky question shows as several rows rather than being averaged away.
    assert len(rows) == 3
    assert [r["attempt"] for r in rows] == ["1", "2", "3"]
    assert rows[2]["notes"] == "one field off"


def test_per_question_summary_is_written(tmp_path):
    condition(
        tmp_path,
        "sparql-only__kg-not-named",
        level="A",
        hint="none",
        questions=[question("q1", exact=True), question("q2", exact=False)],
    )
    write_summaries(tmp_path)
    assert paths.question_summary_csv(tmp_path, "q1").is_file()
    assert paths.question_summary_csv(tmp_path, "q2").is_file()

    rows = parse_csv(paths.question_summary_csv(tmp_path, "q1").read_text())
    assert {r["question"] for r in rows} == {"q1"}


def test_summaries_are_skipped_when_there_is_nothing_to_write(tmp_path):
    write_summaries(tmp_path)
    assert not paths.run_summary_csv(tmp_path).exists()


def test_a_skipped_question_still_appears_in_the_summary(tmp_path):
    q = question("q1", exact=False)
    q.update(skipped=True, attempts=[], error="no ground truth", comparison=None)
    condition(
        tmp_path, "sparql-only__kg-not-named", level="A", hint="none", questions=[q]
    )
    write_summaries(tmp_path)
    rows = parse_csv(paths.run_summary_csv(tmp_path).read_text())
    assert rows[0]["notes"] == "no ground truth"


def test_summary_csv_marks_a_blocked_attempt(tmp_path):
    # Without a column of its own a blocked episode reads as exact=False,
    # f1=0.0 — so anyone averaging the CSV reintroduces the misattribution the
    # scorer removed.
    attempts = [
        {
            "index": 1,
            "exact": True,
            "ordered_exact": True,
            "f1": 1.0,
            "blocked": False,
            "error": None,
            "metrics": {"queries_run": 8, "tool_calls": {"query": 8}},
            "timing": {"wall_s": 90.0, "server_s": 5.0},
        },
        {
            "index": 2,
            "exact": False,
            "ordered_exact": False,
            "f1": 0.0,
            "blocked": True,
            "blocked_reason": "UpstreamError: could not reach http",
            "error": "no CSV submitted",
            "metrics": {"total_calls": 0, "submitted": False, "blocked": True},
            "timing": {"wall_s": 28.0, "server_s": 0.0},
        },
    ]
    q = question("q1", exact=True, runs=2, attempts=attempts)
    condition(
        tmp_path,
        "mcp-proto-okn-all-tools__kg-named",
        level="C",
        hint="tags",
        server="mcp-proto-okn",
        repeat=2,
        questions=[q],
    )
    write_summaries(tmp_path)
    rows = parse_csv(paths.run_summary_csv(tmp_path).read_text())
    # write_csv renders booleans lowercase, as everywhere else in these files.
    assert rows[0]["blocked"] == "false"
    assert rows[1]["blocked"] == "true"
    assert rows[1]["notes"] == "UpstreamError: could not reach http"


def test_the_markdown_names_the_corpus_without_the_operators_path(tmp_path):
    # conditions/<name>.json keeps the absolute path -- that is what makes a
    # result attributable. The generated README is the file a reader opens, and
    # a home directory is not part of the finding.
    condition(
        tmp_path,
        "sparql-only__kg-named",
        level="A",
        hint="tags",
        corpus="/Users/someone/elsewhere/questions",
    )
    md = render_markdown(tmp_path)
    assert "`questions`" in md
    assert "/Users/someone" not in md


def test_a_git_corpus_is_named_by_its_source(tmp_path):
    from okn_benchmark.report import _corpus_label

    label = _corpus_label(
        {
            "source": "git+https://github.com/u/r",
            "root": "/home/x/.cache/abc",
            "ref": "a" * 40,
        }
    )
    assert label.startswith("git+https://github.com/u/r")
    assert "/home/x" not in label


# --- the per-tool ablation -------------------------------------------------


def ablation_root(tmp_path, *, reached=None):
    """The four-cell study: two KG-hint settings x full and ablated toolkits."""
    W = ["route_query"]
    condition(
        tmp_path,
        "s-all-tools__kg-not-named",
        level="C",
        hint="none",
        server="mcp-okn",
        exact=8,
        n=10,
    )
    condition(
        tmp_path,
        "s-all-tools__kg-named",
        level="C",
        hint="tags",
        server="mcp-okn",
        exact=9,
        n=10,
    )
    condition(
        tmp_path,
        "s-all-tools__kg-not-named__no-route_query",
        level="C",
        hint="none",
        server="mcp-okn",
        exact=4,
        n=10,
        withheld=W,
        reached=reached,
    )
    condition(
        tmp_path,
        "s-all-tools__kg-named__no-route_query",
        level="C",
        hint="tags",
        server="mcp-okn",
        exact=8,
        n=10,
        withheld=W,
    )
    return tmp_path


def test_the_ablation_delta_names_the_withheld_tool(tmp_path):
    text = render(ablation_root(tmp_path))
    # The number the study exists to produce, on both sides of the KG axis.
    assert "What does route_query add?" in text
    assert "40% →   80%" in text
    assert "80% →   90%" in text


def test_the_kg_delta_is_read_within_one_toolkit(tmp_path):
    # Two of them: the ablated arm has its own KG delta, and it is a different
    # number. Collapsing them would average an arm that had the router with one
    # that did not.
    text = render(ablation_root(tmp_path))
    assert text.count("What is naming the KG worth?") == 2


def test_an_ablated_cell_never_stands_in_for_the_full_toolkit(tmp_path):
    # The failure this guards: with the withheld set out of the cell key, the
    # ablated cell overwrites the full one and every comparison silently reads
    # off the wrong arm.
    condition(tmp_path, "sparql-only__kg-named", level="A", hint="tags", exact=2, n=10)
    condition(tmp_path, "full", level="C", hint="tags", server="mcp-okn", exact=9, n=10)
    condition(
        tmp_path,
        "ablated",
        level="C",
        hint="tags",
        server="mcp-okn",
        exact=4,
        n=10,
        withheld=["route_query"],
    )
    text = render(tmp_path)
    # "What do the server's tools add?" must use the full arm: 20% -> 90%.
    line = next(x for x in text.splitlines() if "server's tools add" in x)
    assert "90%" in line
    assert "40%" not in line


def test_the_withheld_set_is_named_under_the_scores(tmp_path):
    # The tools column carries "-1" to stay aligned; this is what decodes it.
    text = render(ablation_root(tmp_path))
    assert "all-tools -1" in text
    assert "Withheld from the server's toolkit" in text
    assert "-1   route_query" in text


def test_reaching_for_a_withheld_tool_is_surfaced(tmp_path):
    text = render(ablation_root(tmp_path, reached={"route_query": 3}))
    assert "reached for anyway, and refused: route_query ×3" in text
    md = render_markdown(ablation_root(tmp_path, reached={"route_query": 3}))
    assert "The agent reached for a withheld tool and was refused" in md


def test_the_markdown_explains_the_ablation_and_omits_the_missing_floor(tmp_path):
    md = render_markdown(ablation_root(tmp_path))
    assert "4 conditions are compared" in md
    assert "There is no SPARQL-only floor here, deliberately." in md
    # The old fixed text promised a control this root does not contain.
    assert "SPARQL only* is the control" not in md
    assert "`route_query`" in md


def test_the_markdown_still_explains_a_floor_when_there_is_one(tmp_path):
    condition(tmp_path, "sparql-only__kg-named", level="A", hint="tags")
    condition(tmp_path, "all-tools__kg-named", level="C", hint="tags", server="mcp-okn")
    md = render_markdown(tmp_path)
    assert "*SPARQL only* is the control" in md
    assert "There is no SPARQL-only floor here" not in md


def test_the_summary_csv_marks_an_ablated_row(tmp_path):
    condition(
        tmp_path,
        "ablated",
        level="C",
        hint="tags",
        server="mcp-okn",
        withheld=["a", "b"],
        questions=[question("q", exact=True)],
    )
    write_summaries(tmp_path)
    rows = parse_csv(paths.run_summary_csv(tmp_path).read_text(encoding="utf-8"))
    # "all" on a row whose toolkit was cut down is simply wrong, and this CSV
    # is the file people pivot on.
    assert rows[0]["tools"] == "all -2"


# --- frozen roots ----------------------------------------------------------


def test_a_frozen_root_is_not_rewritten(tmp_path):
    condition(
        tmp_path,
        "c",
        level="C",
        hint="tags",
        server="mcp-okn",
        questions=[question("q", exact=True)],
    )
    assert write_summaries(tmp_path) is True
    paths.run_summary_csv(tmp_path).write_text(
        "published,and,edited\n", encoding="utf-8"
    )

    paths.freeze(tmp_path, "published v1")
    assert write_summaries(tmp_path) is False
    # Untouched: this is what makes `report` safe to run on published results.
    assert paths.run_summary_csv(tmp_path).read_text(encoding="utf-8") == (
        "published,and,edited\n"
    )


def test_a_frozen_root_still_renders(tmp_path):
    condition(tmp_path, "c", level="C", hint="tags", server="mcp-okn")
    paths.freeze(tmp_path, "published v1")
    assert "Scores" in render(tmp_path)
    assert "# Benchmark results" in render_markdown(tmp_path)


# --- figure ---


# Figures live in results/ now, built across all three models; a runs root holds
# data and tables only, so nothing in the markdown may link an image.
def test_the_markdown_embeds_no_images(tmp_path):
    condition(tmp_path, "a", level="C", hint="tags", server="s")
    assert "![" not in render_markdown(tmp_path)


# Keeps stdout mode honest: with nowhere to put an asset, the markdown must not
# reference one.
def test_the_markdown_omits_the_image_when_there_is_no_figure(tmp_path):
    condition(tmp_path, "a", level="C", hint="tags", server="s")
    assert "![" not in render_markdown(tmp_path)


# The equipped condition leads every table, so a reader meets the baseline
# before the things taken away from it — and the figure's legend agrees.
def test_tables_lead_with_the_equipped_condition(tmp_path):
    condition(tmp_path, "not-named", level="C", hint="none", server="s")
    condition(
        tmp_path, "ablated", level="C", hint="tags", server="s", withheld=["get_schema"]
    )
    condition(tmp_path, "named", level="C", hint="tags", server="s")
    rows = [
        line.split("|")[1].strip()
        for line in render_markdown(tmp_path).splitlines()
        if line.startswith("| s, ")
    ]
    assert rows[0].startswith("s, all tools · KG named")
    assert "KG not named" in rows[1]
    assert "minus" in rows[2]


# The CSV is read beside the report, so one ordering for both beats two that
# have to be reconciled. Filename order put the ablated arm second.
def test_summary_csv_follows_the_same_order_as_the_tables(tmp_path):
    qs = [question("q1", exact=True)]
    condition(tmp_path, "not-named", level="C", hint="none", server="s", questions=qs)
    condition(
        tmp_path,
        "ablated",
        level="C",
        hint="tags",
        server="s",
        withheld=["get_schema"],
        questions=qs,
    )
    condition(tmp_path, "named", level="C", hint="tags", server="s", questions=qs)
    write_summaries(tmp_path)

    seen = []
    for row in parse_csv(paths.run_summary_csv(tmp_path).read_text()):
        key = (row["tools"], row["kg_hint"])
        if key not in seen:
            seen.append(key)
    assert seen == [("all", "tags"), ("all", "none"), ("all -1", "tags")]
