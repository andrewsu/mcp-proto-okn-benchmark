import json
import re
import xml.etree.ElementTree as ET

from test_report import condition, question

from okn_benchmark import paths
from okn_benchmark.figure import (
    RAMP,
    _tidy,
    cost_svg,
    deadline_label,
    outcome_labels,
    outcome_svg,
    queries_grid_svg,
    server_time_grid_svg,
    server_time_svg,
)


def attempt(index, server_s, *, error=None):
    """One recorded attempt, as `run` writes it."""
    return {
        "index": index,
        "exact": True,
        "ordered_exact": True,
        "f1": 1.0,
        "error": error,
        "diagnosis": None,
        "metrics": {"queries_run": 5, "tool_calls": {"run_sparql": 5}},
        "timing": {"wall_s": 30.0, "server_s": server_s},
    }


def three_arms(root, attempts_for):
    """A root with the three conditions the ablation actually runs."""
    for name, hint, tools in (
        ("named", "tags", None),
        ("not-named", "none", None),
        ("ablated", "tags", ["get_schema"]),
    ):
        condition(
            root,
            name,
            level="C",
            hint=hint,
            server="mcp-proto-okn",
            repeat=3,
            withheld=tools,
            questions=[
                question(qid, exact=True, runs=3, attempts=attempts_for(qid, name))
                for qid in ("alpha_cross", "beta_cross")
            ],
        )


# The one test that catches a linear scale sneaking back in: on a log axis the
# midpoint of 1 and 100 is 10, not 50.5.
def test_the_axis_is_logarithmic_not_linear(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 1.0), attempt(2, 10.0), attempt(3, 100.0)],
    )
    svg = server_time_svg(tmp_path)
    ys = sorted(
        float(c.get("cy"))
        for c in ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}circle")
        if c.get("class") == "mark"
    )
    lowest, middle, highest = ys[0], ys[len(ys) // 2], ys[-1]
    assert abs((lowest + highest) / 2 - middle) < 1.0


# Every attempt is a mark. A mean would be one mark per cell, which is the
# summary this figure exists to replace.
def test_every_attempt_gets_its_own_mark(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 4.0), attempt(2, 40.0), attempt(3, 400.0)],
    )
    svg = server_time_svg(tmp_path)
    assert svg.count('class="mark"') == 3 * 2 * 3


# A timed-out attempt's server time is a floor, not a measurement, so it must
# not look like a finished one.
def test_a_timed_out_attempt_is_drawn_hollow(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [
            attempt(1, 4.0),
            attempt(2, 40.0, error="agent timed out after 900.0s"),
            attempt(3, 400.0),
        ],
    )
    marks = [
        c
        for c in ET.fromstring(server_time_svg(tmp_path)).iter(
            "{http://www.w3.org/2000/svg}circle"
        )
        if c.get("class") == "mark"
    ]
    hollow = [c for c in marks if c.get("fill") == "#fcfcfb"]
    assert len(hollow) == 6
    assert all(c.get("stroke") != "#fcfcfb" for c in hollow)


# Clamping an unmeasured attempt onto the axis floor would read as "very fast",
# which is the opposite of what it means.
def test_an_unmeasured_attempt_is_counted_not_plotted(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 4.0), attempt(2, 0.0), attempt(3, 400.0)],
    )
    svg = server_time_svg(tmp_path)
    assert svg.count('class="mark"') == 3 * 2 * 2
    assert "recorded no server time" in svg


# Deliberately no jitter: every mark for a question shares that question's x.
# Only 7-9% of within-question pairs actually collide, so spreading them apart
# made the column harder to read for almost no gain.
def test_marks_are_not_jittered_within_a_question(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 9.0), attempt(2, 90.0), attempt(3, 900.0)],
    )
    xs = {
        c.get("cx")
        for c in ET.fromstring(server_time_svg(tmp_path)).iter(
            "{http://www.w3.org/2000/svg}circle"
        )
        if c.get("class") == "mark"
    }
    # two questions, so exactly two distinct x positions across all 18 marks
    assert len(xs) == 2


def test_a_single_attempt_per_question_still_renders(tmp_path):
    condition(
        tmp_path,
        "solo",
        level="C",
        hint="tags",
        server="mcp-proto-okn",
        questions=[question("alpha_cross", exact=True, attempts=[attempt(1, 12.0)])],
    )
    svg = server_time_svg(tmp_path)
    assert svg.count('class="mark"') == 1
    ET.fromstring(svg)


# Parsing the output is the cheapest guard against every escaping and
# attribute-quoting bug at once.
def test_labels_are_escaped_and_the_svg_parses(tmp_path):
    condition(
        tmp_path,
        "odd",
        level="C",
        hint="tags",
        server="a & b",
        questions=[question("x<y>&z", exact=True, attempts=[attempt(1, 5.0)])],
    )
    svg = server_time_svg(tmp_path)
    assert "x&lt;y&gt;&amp;z" in svg
    ET.fromstring(svg)


# The file is committed beside the README, so an unchanged run must not churn it.
def test_the_svg_is_byte_identical_on_a_second_render(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 3.0), attempt(2, 30.0)])
    assert server_time_svg(tmp_path) == server_time_svg(tmp_path)


def test_no_conditions_means_no_figure(tmp_path):
    paths.conditions_dir(tmp_path).mkdir(parents=True)
    assert server_time_svg(tmp_path) is None


# The legend leads with the fully-equipped condition, so the baseline is read
# first and gets the leading colour slot. `report._cell_key` would order the
# kg-hint alphabetically and put "KG not named" first, which reads backwards.
def test_the_equipped_condition_leads_the_legend(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    svg = server_time_svg(tmp_path)
    order = [
        t
        for t in re.findall(r'font-size="12"[^>]*>([^<]+)</text>', svg)
        if t != deadline_label([900.0])
    ]
    assert order == [
        "all tools · KG named",
        "all tools · KG not named",
        "all tools minus get_schema · KG named",
    ]


# The tier repeats on every id, so it distinguishes nothing along the axis and
# only eats the room the long ids need. It stays in the per-mark title, which
# is the precise key back into the report's per-question sections.
def test_the_shared_tier_suffix_is_dropped_from_the_axis(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    svg = server_time_svg(tmp_path)
    axis = re.findall(r'transform="rotate\(-45[^"]*"[^>]*>([^<]+)</text>', svg)
    assert sorted(axis) == ["alpha", "beta"]
    assert "alpha_cross" in svg  # still whole in the <title>


# A root spanning two tiers keeps the full ids, rather than being flattened into
# labels that no longer identify anything.
def test_mixed_tiers_keep_their_full_ids(tmp_path):
    condition(
        tmp_path,
        "one",
        level="C",
        hint="tags",
        server="s",
        questions=[
            question("alpha_cross", exact=True, attempts=[attempt(1, 5.0)]),
            question("beta_hard", exact=True, attempts=[attempt(1, 9.0)]),
        ],
    )
    axis = re.findall(
        r'transform="rotate\(-45[^"]*"[^>]*>([^<]+)</text>', server_time_svg(tmp_path)
    )
    assert sorted(axis) == ["alpha_cross", "beta_hard"]


def test_cost_comes_from_agent_json(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0), attempt(2, 6.0)])
    # only some attempts got an agent.json — a killed episode never writes one
    for cond in ("named", "not-named", "ablated"):
        for qid in ("alpha_cross", "beta_cross"):
            d = paths.attempt_dir(tmp_path, qid, cond, 1)
            d.mkdir(parents=True, exist_ok=True)
            (d / paths.AGENT_JSON).write_text(json.dumps({"total_cost_usd": 0.25}))
    svg = cost_svg(tmp_path)
    assert svg.count('class="mark"') == 6
    assert "$0.250" in svg


# A stalled attempt was killed before the host wrote agent.json, so its cost is
# unrecorded. Saying so keeps the figure from reading as a complete total.
def test_missing_costs_are_reported_as_a_lower_bound(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    d = paths.attempt_dir(tmp_path, "alpha_cross", "named", 1)
    d.mkdir(parents=True, exist_ok=True)
    (d / paths.AGENT_JSON).write_text(json.dumps({"total_cost_usd": 1.5}))
    svg = cost_svg(tmp_path)
    assert svg.count('class="mark"') == 1
    assert "lower bound" in svg


# The cost figure never draws a hollow mark — a stalled attempt is killed before
# the host writes agent.json, so it has no cost to plot. Keying a mark that is
# not there would describe something the reader cannot find.
def test_the_timed_out_key_only_appears_when_a_hollow_mark_is_drawn(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [
            attempt(1, 5.0, error="agent timed out after 900.0s"),
            attempt(2, 6.0),
        ],
    )
    # only the attempt that finished reported a cost
    for cond in ("named", "not-named", "ablated"):
        for qid in ("alpha_cross", "beta_cross"):
            d = paths.attempt_dir(tmp_path, qid, cond, 2)
            d.mkdir(parents=True, exist_ok=True)
            (d / paths.AGENT_JSON).write_text(json.dumps({"total_cost_usd": 1.0}))

    assert deadline_label([900.0]) in server_time_svg(tmp_path)
    cost = cost_svg(tmp_path)
    assert cost.count('class="mark"') == 6
    assert deadline_label([900.0]) not in cost


def test_no_costs_at_all_means_no_cost_figure(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    assert cost_svg(tmp_path) is None


# One distinct value that is an exact power of ten used to collapse the axis
# onto a zero-width span and divide by zero.
def test_a_single_repeated_value_still_renders(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 1.0), attempt(2, 1.0)])
    svg = server_time_svg(tmp_path)
    assert svg is not None
    assert svg.count('class="mark"') == 3 * 2 * 2
    ET.fromstring(svg)


# The outcome grid is categorical, so it is a grid rather than a strip plot:
# there is no scale to put "right rows, wrong order" on.
def test_every_attempt_gets_one_cell(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0), attempt(2, 6.0)])
    svg = outcome_svg(tmp_path)
    assert svg.count('class="cell"') == 3 * 2 * 2
    ET.fromstring(svg)


# ordered_exact is the stricter claim and must be checked first, or an answer
# with the right rows in the wrong order would be shaded as perfect.
def test_the_four_outcomes_are_shaded_apart(tmp_path):
    def attempts(qid, name):
        return [
            {**attempt(1, 5.0), "exact": True, "ordered_exact": True},
            {**attempt(2, 5.0), "exact": True, "ordered_exact": False},
            {**attempt(3, 5.0), "exact": False, "ordered_exact": False},
            {
                **attempt(4, 5.0, error="agent timed out after 900.0s"),
                "exact": False,
                "ordered_exact": False,
            },
        ]

    three_arms(tmp_path, attempts)
    svg = outcome_svg(tmp_path)
    fills = re.findall(r'class="cell"[^>]*fill="(#[0-9a-f]{6})"', svg)
    assert len(set(fills)) == 4
    for state in outcome_labels([900.0]):
        assert state in svg


# The heatmap and the outcome grid are the same picture with a different
# quantity in the squares, so they must stay the same shape.
def test_the_heatmap_matches_the_outcome_grid_layout(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0), attempt(2, 500.0)])
    heat, grid = server_time_grid_svg(tmp_path), outcome_svg(tmp_path)
    assert heat.count('class="cell"') == grid.count('class="cell"') == 3 * 2 * 2
    ET.fromstring(heat)


# A linear ramp would put one square at the dark end and everything else in the
# lightest step or two; the shading is logarithmic for the same reason the strip
# plot's axis is.
def test_the_ramp_is_logarithmic(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 1.0), attempt(2, 10.0), attempt(3, 100.0)],
    )
    svg = server_time_grid_svg(tmp_path)
    fills = re.findall(r'class="cell"[^>]*fill="(#[0-9a-f]{6})"', svg)
    steps = sorted({RAMP.index(f) for f in fills})
    # three values a decade apart land three evenly-spaced steps apart
    assert len(steps) == 3
    assert steps[1] - steps[0] == steps[2] - steps[1]


# A stalled attempt's server time is a floor, so it must not read as an ordinary
# measurement even though it still gets a shade.
def test_a_stalled_attempt_is_outlined_in_the_heatmap(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [
            attempt(1, 5.0),
            attempt(2, 50.0, error="agent timed out after 900.0s"),
        ],
    )
    svg = server_time_grid_svg(tmp_path)
    outlined = re.findall(r'class="cell"[^>]*stroke="#0b0b0b"', svg)
    assert len(outlined) == 6


# A diverging ramp whose midpoint is not anchored to anything is a trap: the
# reader takes the neutral to mean "zero" or "nothing". Here it means the median,
# so the median value must land on the neutral step exactly, and the legend must
# say the word.
def test_the_neutral_step_is_the_median_and_the_legend_says_so(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 1.0), attempt(2, 4.0), attempt(3, 100.0)],
    )
    svg = server_time_grid_svg(tmp_path)
    fills = re.findall(r'class="cell"[^>]*fill="(#[0-9a-f]{6})"', svg)
    neutral = RAMP[len(RAMP) // 2]
    # the 4s attempt of every cell is the corpus median, and it is the neutral one
    assert fills.count(neutral) == len(fills) // 3
    assert "median 4s" in svg
    # blue below it, red above — never the neutral for either
    below, above = fills[::3], fills[2::3]
    assert neutral not in below and neutral not in above
    assert RAMP.index(below[0]) < len(RAMP) // 2 < RAMP.index(above[0])


# Cool below typical, warm above. If both poles were cool the figure would be a
# sequential ramp wearing a diverging costume.
def test_the_poles_are_opposite_temperatures(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 1.0), attempt(2, 4.0), attempt(3, 100.0)],
    )
    svg = server_time_grid_svg(tmp_path)
    below, above = RAMP[0], RAMP[-1]
    red, blue = (int(c[1:3], 16) for c in (above, below))
    assert red > int(above[5:7], 16) and blue < int(below[5:7], 16)
    assert below in svg and above in svg


# The median can land anywhere on the bar, including hard against an end. Inline
# it then prints as "$0.32$1.00"; on its own row it cannot collide whatever the
# data does, so the label geometry is data-independent.
def test_the_median_label_cannot_collide_with_the_ramp_ends(tmp_path):
    # a median pushed right up against the top of the domain
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 1.0), attempt(2, 900.0), attempt(3, 1000.0)],
    )
    svg = server_time_grid_svg(tmp_path)
    rows = {}
    for m in re.finditer(
        r'<text x="([\d.]+)" y="(\d+)"[^>]*>([^<]*(?:s|median[^<]*))<', svg
    ):
        rows.setdefault(m.group(2), []).append(m.group(3))
    median_row = [y for y, texts in rows.items() if any("median" in t for t in texts)]
    assert len(median_row) == 1
    # nothing else shares the median's row
    assert len(rows[median_row[0]]) == 1


# A pointer is what makes the second row unambiguous — without it the label
# names a value but not a place on the bar.
def test_the_median_label_points_at_its_place_on_the_bar(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 1.0), attempt(2, 4.0), attempt(3, 100.0)],
    )
    svg = server_time_grid_svg(tmp_path)
    pointer = re.search(r'<line x1="([\d.]+)" y1="20" x2="([\d.]+)" y2="38"', svg)
    label = re.search(
        r'<text x="([\d.]+)" y="50" text-anchor="middle"[^>]*>median', svg
    )
    assert pointer and label
    assert pointer.group(1) == pointer.group(2) == label.group(1)


# "2.16175s" is a domain snap showing its working. Three significant figures is
# what a legend end can be read at.
def test_ramp_end_labels_are_rounded(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [attempt(1, 2.16175), attempt(2, 40.0), attempt(3, 913.7)],
    )
    svg = server_time_grid_svg(tmp_path)
    assert "2.16175" not in svg
    # every label is a value that survives rounding unchanged — trailing zeros
    # in "1000s" are not significant figures, so count them the same way _tidy does
    for text in re.findall(r'y="34"[^>]*>([^<]+)<', svg):
        value = float(text.rstrip("s").lstrip("$"))
        assert _tidy(value) == value, text


# "hit the deadline" says a limit was reached but not what it was, which is the
# first thing a reader asks. The number comes from the data, not a constant.
def test_the_legend_names_the_deadline_that_was_actually_used(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [
            attempt(1, 5.0),
            attempt(2, 900.0, error="agent timed out after 900.0s"),
        ],
    )
    svg = server_time_grid_svg(tmp_path)
    assert "hit the 900s timeout" in svg
    assert "hit the deadline" not in svg


# One root here holds attempts killed at 900s beside one killed at 1800s. Naming
# a single number would misdescribe the rest, so a mixed root names them all.
def test_a_root_with_two_deadlines_names_both(tmp_path):
    def attempts(qid, name):
        deadline = 1800.0 if qid == "alpha_cross" else 900.0
        return [
            attempt(1, 5.0),
            attempt(2, deadline, error=f"agent timed out after {deadline}s"),
        ]

    three_arms(tmp_path, attempts)
    svg = server_time_grid_svg(tmp_path)
    assert "hit the agent timeout (900s or 1800s)" in svg
    # but a single square still names the one deadline it actually hit
    assert "· hit the 1800s timeout" in svg
    assert "· hit the 900s timeout" in svg


# A key for an event that never occurred sends the reader hunting for a square
# that is not there. The Opus root has no timeouts at all.
def test_no_timeout_key_when_nothing_timed_out(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0), attempt(2, 50.0)])
    for svg in (server_time_grid_svg(tmp_path), outcome_svg(tmp_path)):
        assert "timeout" not in svg
        assert "deadline" not in svg


def _totals(svg):
    """The right-hand total column, in row order.

    Pinned to the column's own x rather than to its font, because the strip plot's
    y-axis ticks wear the same end-anchored monospace 11px.
    """
    return re.findall(
        r'<text x="982\.0" y="[\d.]+" text-anchor="end" font-size="11"[^>]*>([^<]+)<',
        svg,
    )


# The squares say where an arm spent its time; without a total the rows cannot be
# ranked against each other without leaving the figure.
def test_each_row_carries_a_total(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0), attempt(2, 45.0)])
    svg = server_time_grid_svg(tmp_path)
    # 3 arms x 2 questions x (5 + 45)
    assert _totals(svg) == ["100s"] * 3
    assert ">total<" in svg.replace("'", '"') or "total" in svg


# A killed attempt stopped early, so the row it sits in understates. Marking it is
# the difference between a total and a claim.
def test_a_row_with_a_killed_attempt_is_marked_as_a_lower_bound(tmp_path):
    def attempts(qid, name):
        if qid == "alpha_cross":
            return [
                attempt(1, 5.0),
                attempt(2, 900.0, error="agent timed out after 900.0s"),
            ]
        return [attempt(1, 5.0), attempt(2, 45.0)]

    three_arms(tmp_path, attempts)
    assert all(t.startswith("≥") for t in _totals(server_time_grid_svg(tmp_path)))


# The count is a tally, not a sum: a killed attempt is definitively not exact, so
# the number is exact even where the summed quantities are only lower bounds.
def test_the_accuracy_total_counts_and_is_never_marked(tmp_path):
    def attempts(qid, name):
        return [
            attempt(1, 5.0),
            {
                **attempt(2, 900.0, error="agent timed out after 900.0s"),
                "exact": False,
                "ordered_exact": False,
                "f1": 0.0,
            },
        ]

    three_arms(tmp_path, attempts)
    totals = _totals(outcome_svg(tmp_path))
    assert totals == ["2/4"] * 3  # 2 questions x 2 attempts, one exact each
    assert not any("≥" in t for t in totals)


# Totals eat into the grid rather than widening it, so nothing may overflow.
def test_the_total_column_stays_inside_the_canvas(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0), attempt(2, 45.0)])
    svg = server_time_grid_svg(tmp_path)
    width = int(re.search(r'viewBox="0 0 (\d+)', svg).group(1))
    for x in re.findall(r'class="cell" x="([\d.]+)"', svg):
        assert float(x) < width
    for x in re.findall(r'<text x="([\d.]+)"[^>]*text-anchor="end"', svg):
        assert float(x) <= width


# Existing callers must be unaffected: the column is opt-in.
def test_no_total_column_by_default(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    assert _totals(server_time_svg(tmp_path)) == []


# The states are a ladder, so an unconditional break after the second reads as two
# groups. Wrap only when the row genuinely does not fit.
def test_the_outcome_legend_stays_on_one_row_when_it_fits(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    svg = outcome_svg(tmp_path)
    ys = set(
        re.findall(r'width="10" height="10" rx="2"[^/]*/><text[^>]*y="([\d.]+)"', svg)
    )
    assert len(ys) == 1, f"legend wrapped onto rows {ys}"


# The hollow swatch marks the timeout state. A root with no timeouts has only
# three states, and a positional test would put the outline on "wrong rows".
def test_only_the_timeout_swatch_is_hollow(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    swatches = re.findall(
        r'width="10" height="10" rx="2" fill="(#[0-9a-f]{6})"( stroke="[^"]*")?',
        outcome_svg(tmp_path),
    )
    for fill, stroke in swatches:
        assert bool(stroke) == (fill == "#fcfcfb"), (fill, stroke)


# The fourth effort heatmap. Separates two ways of working hard that server
# seconds alone conflate: a few heavy queries versus many light ones.
def test_the_queries_grid_has_a_square_per_attempt(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0), attempt(2, 50.0)])
    svg = queries_grid_svg(tmp_path)
    assert svg.count('class="cell"') == 3 * 2 * 2
    ET.fromstring(svg)


# Bare counts on the ramp say nothing about what is counted, unlike "s" or "$".
def test_the_queries_ramp_names_its_unit(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    assert "queries</text>" in queries_grid_svg(tmp_path).replace(
        " queries<", " queries<"
    )
    assert re.search(r"median [\d.]+ queries", queries_grid_svg(tmp_path))


# Unlike cost, the call log is written as the episode runs, so a killed attempt
# still reports what it got through — the square is shaded, not blank.
def test_a_killed_attempt_still_shows_its_queries(tmp_path):
    three_arms(
        tmp_path,
        lambda qid, name: [
            attempt(1, 5.0),
            attempt(2, 900.0, error="agent timed out after 900.0s"),
        ],
    )
    svg = queries_grid_svg(tmp_path)
    assert re.findall(r'class="cell"[^>]*fill="#fcfcfb"', svg) == []
    # but the row total still says it understates
    totals = _totals(svg)
    assert all(t.startswith("≥") for t in totals), totals


# A figure lifted out of its README arrives with no caption, so the heading has
# to say what the rows vary — and it doubles as the accessible name, so the two
# cannot drift apart.
def test_the_grid_draws_its_title_and_names_what_rows_vary(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    for svg in (
        server_time_grid_svg(tmp_path),
        queries_grid_svg(tmp_path),
        outcome_svg(tmp_path),
    ):
        heading = re.search(r'<text x="22" y="22"[^>]*>([^<]+)</text>', svg)
        accessible = re.search(r"<title>([^<]+)</title>", svg)
        assert heading and accessible
        assert heading.group(1) == accessible.group(1)
        assert heading.group(1).endswith("per Attempt, by Condition")


# The heading sits above the legend, so the legend must move down with it rather
# than the two overlapping at the top of the canvas.
def test_the_heading_does_not_overlap_the_legend(tmp_path):
    three_arms(tmp_path, lambda qid, name: [attempt(1, 5.0)])
    svg = outcome_svg(tmp_path)
    assert '<g transform="translate(0 30)">' in svg
    # and the first row of squares still clears both
    first = min(float(y) for y in re.findall(r'class="cell"[^>]*y="([\d.]+)"', svg))
    assert first > 30
