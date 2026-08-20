import json

import pytest

from okn_benchmark import paths
from okn_benchmark.cli import _guard_collision, build_parser, cmd_run


def write_condition(root, name, meta):
    out = paths.condition_json(root, name)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta}), encoding="utf-8")


BASE = {
    "level": "C",
    "kg_hint": "none",
    "server": "mcp-okn",
    "model": "opus",
    "effort": None,
    "tier": "simple",
    "repeat": 1,
}


# --- the collision guard ---------------------------------------------------
#
# The folder name is derived from level, server and KG hint, so two runs that
# differ only in --effort or --model would land in the same place and silently
# blend into one aggregate.


def test_a_fresh_condition_is_allowed(tmp_path):
    _guard_collision(tmp_path, "c", dict(BASE), force=False)


def test_rerunning_identical_settings_is_allowed(tmp_path):
    write_condition(tmp_path, "c", BASE)
    _guard_collision(tmp_path, "c", dict(BASE), force=False)


def test_differing_exclusions_are_refused(tmp_path):
    # A folder holding a 12-question run and a 13-question run has an aggregate
    # that means nothing, and the folder name says nothing about either.
    write_condition(tmp_path, "c", BASE)
    with pytest.raises(SystemExit) as exc:
        _guard_collision(
            tmp_path,
            "c",
            {**BASE, "excluded": [{"id": "ubergraph_simple", "reason": "r"}]},
            force=False,
        )
    assert "excluded" in str(exc.value)
    assert "ubergraph_simple" in str(exc.value)


def test_the_same_exclusion_worded_differently_is_still_the_same_run(tmp_path):
    write_condition(
        tmp_path, "c", {**BASE, "excluded": [{"id": "ubergraph_simple", "reason": "a"}]}
    )
    # Same questions withheld; only the note to the reader changed.
    _guard_collision(
        tmp_path,
        "c",
        {**BASE, "excluded": [{"id": "ubergraph_simple", "reason": "b"}]},
        force=False,
    )


def test_differing_effort_is_refused_and_named(tmp_path):
    write_condition(tmp_path, "c", BASE)
    with pytest.raises(SystemExit) as exc:
        _guard_collision(tmp_path, "c", {**BASE, "effort": "high"}, force=False)
    message = str(exc.value)
    assert "effort" in message
    assert "--label" in message


def test_differing_model_is_refused(tmp_path):
    write_condition(tmp_path, "c", BASE)
    with pytest.raises(SystemExit):
        _guard_collision(tmp_path, "c", {**BASE, "model": "sonnet"}, force=False)


def test_differing_repeat_is_refused(tmp_path):
    # Blending a 1-attempt run with a 3-attempt one makes the reliability
    # figures meaningless.
    write_condition(tmp_path, "c", BASE)
    with pytest.raises(SystemExit):
        _guard_collision(tmp_path, "c", {**BASE, "repeat": 3}, force=False)


def test_force_overrides(tmp_path):
    write_condition(tmp_path, "c", BASE)
    _guard_collision(tmp_path, "c", {**BASE, "effort": "high"}, force=True)


def test_a_different_label_avoids_the_collision(tmp_path):
    write_condition(tmp_path, "c", BASE)
    _guard_collision(tmp_path, "c-high", {**BASE, "effort": "high"}, force=False)


def test_incidental_metadata_does_not_trigger_it(tmp_path):
    # claude_version or a corpus git ref changing must not block a re-run --
    # only the settings that define what was measured.
    write_condition(tmp_path, "c", {**BASE, "claude_version": "1.0"})
    _guard_collision(tmp_path, "c", {**BASE, "claude_version": "2.0"}, force=False)


def test_unreadable_existing_record_does_not_block(tmp_path):
    out = paths.condition_json(tmp_path, "c")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("not json", encoding="utf-8")
    _guard_collision(tmp_path, "c", dict(BASE), force=False)


# --- the shape of the matrix -----------------------------------------------
#
# sparql-only always names the KG. The preamble lists every shortname — it must,
# or no legal query can be formed — and given that list the agent recognises the
# target rather than selecting it: its first query hit the target graph in 59 of
# 72 recorded episodes with no exploration at all. The combination is refused so
# it cannot drift back into a sweep.


def test_sparql_only_without_a_kg_hint_is_refused():
    args = build_parser().parse_args(
        [
            "run",
            "--corpus",
            "/c",
            "--tools",
            "sparql-only",
            "--kg-hint",
            "none",
            "--out",
            "/tmp/x",
        ]
    )
    with pytest.raises(SystemExit) as exc:
        cmd_run(args)
    message = str(exc.value)
    # The refusal has to carry the reason and the evidence, or the next person
    # reads it as an arbitrary restriction and reaches for a way around it.
    assert "always names the KG" in message
    assert "59/72" in message
    assert "--kg-hint tags" in message


def test_all_tools_keeps_the_kg_hint_axis():
    # The axis is real there: ~2.2 calls are spent choosing the graph.
    args = build_parser().parse_args(
        [
            "run",
            "--corpus",
            "/c",
            "--tools",
            "all-tools",
            "--kg-hint",
            "none",
            "--out",
            "/tmp/x",
        ]
    )
    with pytest.raises(SystemExit) as exc:
        cmd_run(args)
    assert "needs --profile" in str(exc.value)


# --- withholding tools -----------------------------------------------------


def run_args(tmp_path, *extra):
    return build_parser().parse_args(
        [
            "run",
            "--corpus",
            "/c",
            "--tools",
            "all-tools",
            "--kg-hint",
            "tags",
            "--out",
            str(tmp_path),
            *extra,
        ]
    )


def test_differing_withheld_tools_are_refused(tmp_path):
    # Two ablation arms in one folder would produce an aggregate belonging to
    # neither, under a name that describes only the first.
    write_condition(tmp_path, "c", {**BASE, "disabled_tools": ["route_query"]})
    with pytest.raises(SystemExit) as exc:
        _guard_collision(
            tmp_path, "c", {**BASE, "disabled_tools": ["get_schema"]}, force=False
        )
    assert "disabled_tools" in str(exc.value)


def test_the_same_ablation_reruns_cleanly(tmp_path):
    write_condition(tmp_path, "c", {**BASE, "disabled_tools": ["a", "b"]})
    _guard_collision(tmp_path, "c", {**BASE, "disabled_tools": ["a", "b"]}, force=False)


def test_an_ablated_run_does_not_collide_with_the_full_one(tmp_path):
    # They are different conditions, so they get different folders and the
    # guard never sees them together. This is what makes the pair comparable.
    write_condition(tmp_path, "c", BASE)
    _guard_collision(tmp_path, "c", dict(BASE), force=False)


def test_withholding_is_refused_on_the_sparql_only_floor(tmp_path):
    args = build_parser().parse_args(
        [
            "run",
            "--corpus",
            "/c",
            "--tools",
            "sparql-only",
            "--kg-hint",
            "tags",
            "--out",
            str(tmp_path),
            "--without-tool",
            "run_sparql",
        ]
    )
    with pytest.raises(SystemExit) as exc:
        cmd_run(args)
    assert "fixed control" in str(exc.value)


def test_the_answer_channel_cannot_be_withheld(tmp_path):
    # --profile only so the earlier all-tools check passes; it is never loaded,
    # because this refusal comes before the corpus and the server.
    args = run_args(tmp_path, "--profile", "/p.toml", "--without-tool", "submit_csv")
    with pytest.raises(SystemExit) as exc:
        cmd_run(args)
    assert "answer channel" in str(exc.value)


# --- frozen roots ----------------------------------------------------------


def test_running_into_a_frozen_root_is_refused(tmp_path):
    paths.freeze(tmp_path, "published v1 results")
    # Refused before the corpus is even looked at -- note --corpus /c does not
    # exist, and this still fails on the freeze.
    with pytest.raises(SystemExit) as exc:
        cmd_run(run_args(tmp_path))
    message = str(exc.value)
    assert "frozen" in message
    assert "published v1 results" in message
    assert str(paths.frozen_marker(tmp_path)) in message


def test_rescoring_a_frozen_root_is_refused(tmp_path):
    from okn_benchmark.cli import cmd_rescore

    paths.freeze(tmp_path, "published")
    args = build_parser().parse_args(["rescore", str(tmp_path)])
    with pytest.raises(SystemExit) as exc:
        cmd_rescore(args)
    assert "re-scoring in place" in str(exc.value)


def test_freezing_is_reported_and_repeatable(tmp_path, capsys):
    from okn_benchmark.cli import cmd_freeze

    args = build_parser().parse_args(
        ["freeze", str(tmp_path), "--reason", "published v1"]
    )
    assert cmd_freeze(args) == 0
    assert paths.frozen_reason(tmp_path) == "published v1"

    # Freezing twice does not silently replace the reason.
    again = build_parser().parse_args(
        ["freeze", str(tmp_path), "--reason", "something else"]
    )
    assert cmd_freeze(again) == 0
    assert paths.frozen_reason(tmp_path) == "published v1"
    assert "--force" in capsys.readouterr().out


# --- the leak guard's identity ---------------------------------------------


def test_differing_leak_guard_is_refused(tmp_path):
    # A guarded arm and an unguarded one measured different things, even with
    # the same tools withheld -- that is the whole point of the guard.
    write_condition(
        tmp_path, "c", {**BASE, "leak_guard": {"active": False, "exempt": []}}
    )
    with pytest.raises(SystemExit) as exc:
        _guard_collision(
            tmp_path,
            "c",
            {**BASE, "leak_guard": {"active": True, "exempt": []}},
            force=False,
        )
    assert "leak_guard" in str(exc.value)


def test_differing_exemptions_are_refused(tmp_path):
    write_condition(
        tmp_path, "c", {**BASE, "leak_guard": {"active": True, "exempt": []}}
    )
    with pytest.raises(SystemExit):
        _guard_collision(
            tmp_path,
            "c",
            {**BASE, "leak_guard": {"active": True, "exempt": ["route_query"]}},
            force=False,
        )


def test_leak_exempt_without_an_ablation_is_refused(tmp_path):
    args = run_args(tmp_path, "--profile", "/p.toml", "--leak-exempt", "route_query")
    with pytest.raises(SystemExit) as exc:
        cmd_run(args)
    assert "only means something alongside --without-tool" in str(exc.value)


# --- the dependency audit --------------------------------------------------


def test_sample_args_fills_required_parameters_from_the_schema():
    from okn_benchmark.cli import _sample_args

    class T:
        def __init__(self):
            self.inputSchema = {
                "properties": {
                    "graph_name": {"type": "string"},
                    "relationship": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["graph_name", "relationship", "limit"],
            }

    args = _sample_args(T(), "spoke-okn")
    # A graph-ish parameter gets the sample graph; others get something legal,
    # because the audit only needs a representative reply out of the tool.
    assert args["graph_name"] == "spoke-okn"
    assert isinstance(args["relationship"], str)
    assert args["limit"] == 1


def test_sample_args_ignores_optional_parameters():
    from okn_benchmark.cli import _sample_args

    class T:
        def __init__(self):
            self.inputSchema = {
                "properties": {"q": {"type": "string"}},
                "required": [],
            }

    assert _sample_args(T(), "spoke-okn") == {}
