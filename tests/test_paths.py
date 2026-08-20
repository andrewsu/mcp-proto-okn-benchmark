from pathlib import Path

import pytest

from okn_benchmark import paths

# --- condition names -------------------------------------------------------
#
# Derived from the run's own flags rather than supplied, so the label and the
# flags cannot disagree. The previous interface let level-A results be written
# into a directory called `mcp-okn-all-tools`.


@pytest.mark.parametrize(
    ("level", "server", "hint", "expected"),
    [
        ("A", None, "none", "sparql-only__kg-not-named"),
        ("A", None, "tags", "sparql-only__kg-named"),
        ("C", "mcp-okn", "none", "mcp-okn-all-tools__kg-not-named"),
        ("C", "mcp-okn", "tags", "mcp-okn-all-tools__kg-named"),
        ("C", "mcp-proto-okn", "none", "mcp-proto-okn-all-tools__kg-not-named"),
    ],
)
def test_condition_name(level, server, hint, expected):
    assert paths.condition_name(level=level, server=server, kg_hint=hint) == expected


def test_level_a_name_ignores_the_server():
    # Level A is the shared control: server-independent by construction, so its
    # folder must be identical whichever server the run also touched.
    a = paths.condition_name(level="A", server="mcp-okn", kg_hint="none")
    b = paths.condition_name(level="A", server="mcp-proto-okn", kg_hint="none")
    assert a == b == "sparql-only__kg-not-named"


# --- ablation suffixes -----------------------------------------------------


def test_withholding_nothing_leaves_the_name_exactly_as_it_was():
    # The compatibility guarantee. Every condition folder already on disk was
    # written without this parameter; if the empty case changed the name, the
    # recorded runs would stop matching their own folders.
    assert paths.condition_name(
        level="C", server="mcp-okn", kg_hint="tags", disabled_tools=()
    ) == paths.condition_name(level="C", server="mcp-okn", kg_hint="tags")


@pytest.mark.parametrize(
    ("withheld", "suffix"),
    [
        (["route_query"], "__no-route_query"),
        (["b", "a"], "__no-a-b"),
    ],
)
def test_a_short_ablation_names_its_tools(withheld, suffix):
    name = paths.condition_name(
        level="C", server="mcp-okn", kg_hint="tags", disabled_tools=withheld
    )
    assert name == f"mcp-okn-all-tools__kg-named{suffix}"


def test_a_long_ablation_falls_back_to_a_digest():
    name = paths.condition_name(
        level="C", server="mcp-okn", kg_hint="none", disabled_tools=["c", "a", "b", "d"]
    )
    assert name.startswith("mcp-okn-all-tools__kg-not-named__no-4-tools-")


def test_the_ablation_suffix_does_not_depend_on_the_order_given():
    # The flag is repeatable, so the same ablation can be typed either way
    # round. Two folders for one condition would split a cell in half.
    a = paths.condition_name(
        level="C", server="s", kg_hint="none", disabled_tools=["x", "y", "z"]
    )
    b = paths.condition_name(
        level="C", server="s", kg_hint="none", disabled_tools=["z", "x", "y"]
    )
    assert a == b


def test_different_ablations_get_different_folders():
    def name(withheld):
        return paths.condition_name(
            level="C", server="s", kg_hint="none", disabled_tools=withheld
        )

    assert len({name(["a"]), name(["b"]), name(["a", "b"]), name([])}) == 4


# --- freezing a published root ---------------------------------------------


def test_an_ordinary_root_is_not_frozen(tmp_path):
    assert paths.frozen_reason(tmp_path) is None


def test_freezing_records_the_reason(tmp_path):
    paths.freeze(tmp_path, "published v1 results")
    assert paths.frozen_reason(tmp_path) == "published v1 results"


def test_an_empty_marker_still_freezes(tmp_path):
    # The file's presence is the decision; its text is only the explanation.
    # Failing open on an unreadable marker would defeat having one.
    paths.frozen_marker(tmp_path).write_text("", encoding="utf-8")
    assert paths.frozen_reason(tmp_path) == "no reason recorded"


def test_a_missing_root_is_not_frozen(tmp_path):
    assert paths.frozen_reason(tmp_path / "nope") is None


@pytest.mark.parametrize(
    ("relative", "inside"),
    [("README.md", True), ("q_results/a.csv", True), ("", True), ("../out.md", False)],
)
def test_is_inside_spots_paths_under_a_root(tmp_path, relative, inside):
    assert paths.is_inside(tmp_path / relative, tmp_path) is inside


# --- the tree --------------------------------------------------------------


def test_question_folder_layout(tmp_path):
    q = paths.question_dir(tmp_path, "spoke-okn_simple")
    assert q.name == "spoke-okn_simple_results"
    assert (
        paths.ground_truth_csv(tmp_path, "spoke-okn_simple") == q / "ground_truth.csv"
    )
    assert (
        paths.ground_truth_json(tmp_path, "spoke-okn_simple") == q / "ground_truth.json"
    )
    assert paths.question_summary_csv(tmp_path, "spoke-okn_simple") == q / "summary.csv"


def test_ground_truth_sits_at_the_top_of_the_question_folder(tmp_path):
    # The whole point of the layout: expected rows beside the attempts, not
    # buried under a condition.
    gt = paths.ground_truth_csv(tmp_path, "q")
    cell = paths.cell_dir(tmp_path, "q", "sparql-only__kg-not-named")
    assert gt.parent == cell.parent


def test_attempt_dirs_nest_under_the_condition(tmp_path):
    a = paths.attempt_dir(tmp_path, "q", "sparql-only__kg-not-named", 2)
    assert a.name == "attempt-2"
    assert a.parent == paths.cell_dir(tmp_path, "q", "sparql-only__kg-not-named")


def test_conditions_index(tmp_path):
    assert paths.condition_json(tmp_path, "sparql-only__kg-named") == (
        tmp_path / "conditions" / "sparql-only__kg-named.json"
    )


# --- discovery -------------------------------------------------------------


def test_question_id_round_trips(tmp_path):
    q = paths.question_dir(tmp_path, "spoke-okn_hard")
    assert paths.question_id_from_dir(q) == "spoke-okn_hard"


@pytest.mark.parametrize("name", ["conditions", "README.md", "_results", "anything"])
def test_non_question_directories_are_not_mistaken_for_questions(name):
    assert paths.question_id_from_dir(Path("/runs") / name) is None


def test_question_dirs_finds_only_question_folders(tmp_path):
    for name in ("a_results", "b_results", "conditions"):
        (tmp_path / name).mkdir()
    (tmp_path / "README.md").write_text("x", encoding="utf-8")
    assert [p.name for p in paths.question_dirs(tmp_path)] == ["a_results", "b_results"]


def test_question_dirs_on_a_missing_root(tmp_path):
    assert paths.question_dirs(tmp_path / "nope") == []


def test_attempt_dirs_sort_numerically(tmp_path):
    cell = paths.cell_dir(tmp_path, "q", "cond")
    for i in (1, 2, 10):
        paths.attempt_dir(tmp_path, "q", "cond", i).mkdir(parents=True)
    # Lexicographic order would put attempt-10 before attempt-2.
    assert [p.name for p in paths.attempt_dirs(cell)] == [
        "attempt-1",
        "attempt-2",
        "attempt-10",
    ]


def test_attempt_dirs_ignores_other_entries(tmp_path):
    cell = paths.cell_dir(tmp_path, "q", "cond")
    cell.mkdir(parents=True)
    (cell / "attempt-1").mkdir()
    (cell / "result.json").write_text("{}", encoding="utf-8")
    assert [p.name for p in paths.attempt_dirs(cell)] == ["attempt-1"]
