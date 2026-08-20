import json

import pytest

from okn_benchmark import runner
from okn_benchmark.proxy import SUBMIT_TOOL, CallLog, ToolCall
from okn_benchmark.results import parse_csv
from okn_benchmark.rqfile import RqRecord
from okn_benchmark.runner import DISALLOWED, build_prompt, command, mcp_config


@pytest.fixture(autouse=True)
def _stub_claude_binary(monkeypatch):
    """Resolve `claude` to a fixed path instead of looking for the real one.

    `command()` records the installed binary's absolute path deliberately: the
    agent harness is part of what is measured, so a result must be attributable
    to a specific build. But these tests assert *flags*, not paths, and a
    machine without Claude Code installed -- CI, for one -- made the whole
    module fail while it passed for anyone who had it. The workflow calls these
    tests offline; this is what makes that true.
    """
    monkeypatch.setattr(runner, "claude_binary", lambda: "/usr/local/bin/claude")


def record(tags=("spoke-okn",), summary="Find the thing."):
    return RqRecord(
        id="spoke-okn_simple",
        path=None,  # type: ignore[arg-type]
        summary=summary,
        tags=list(tags),
        sparql="SELECT * WHERE { ?s ?p ?o }",
        tier="simple",
    )


# --- prompt assembly -------------------------------------------------------


def test_kg_hint_none_leaves_the_question_as_written():
    prompt = build_prompt(record(), kg_hint="none")
    assert prompt.startswith("Find the thing.")
    # Naming the graph is half the task; `none` must not give it away.
    assert "spoke-okn" not in prompt


def test_kg_hint_tags_names_the_graph():
    prompt = build_prompt(record(), kg_hint="tags")
    assert "Use this knowledge graph: spoke-okn." in prompt


def test_kg_hint_tags_pluralises():
    prompt = build_prompt(record(tags=("spoke-okn", "ubergraph")), kg_hint="tags")
    assert "Use these knowledge graphs: spoke-okn, ubergraph." in prompt


def test_csv_suffix_is_identical_in_both_modes():
    # It must not bias the delta between the two arms.
    a = build_prompt(record(), kg_hint="none")
    b = build_prompt(record(), kg_hint="tags")
    suffix = "Save the results as a csv file, no prose!"
    assert a[a.index(suffix) :] == b[b.index(suffix) :]


def test_csv_suffix_asks_for_full_iris():
    # Reduces the serialization divergence at source; normalization in score.py
    # remains the safety net for when the agent does not comply.
    assert "IRIs in full" in build_prompt(record(), kg_hint="none")


# --- the invocation --------------------------------------------------------


def cmd(level="A", **kw):
    from pathlib import Path

    return command(
        level,
        profile_path=kw.get("profile"),
        log_path=Path("/tmp/l.json"),
        csv_path=Path("/tmp/a.csv"),
        model="opus",
    )


def test_isolation_flags_are_present():
    c = cmd()
    # Only our proxy; the operator's own MCP servers must not leak in.
    assert "--strict-mcp-config" in c
    # No user/project/local settings.
    assert "--setting-sources" in c
    # No per-machine noise in the system prompt.
    assert "--exclude-dynamic-system-prompt-sections" in c
    # No skills. They are not settings, so --setting-sources does not reach
    # them: a personal or plugin skill would otherwise be advertised to the
    # agent, and the CLI's own bundled ones are advertised on any machine.
    assert "--disable-slash-commands" in c


def test_bare_is_not_used():
    # --bare would isolate memory nicely but declares that OAuth and keychain
    # are never read, so the run fails with "Not logged in". Working-directory
    # isolation replaces it. Regression guard: re-adding it breaks every run.
    assert "--bare" not in cmd()


def test_builtin_tools_are_removed():
    c = cmd()
    for tool in ("Bash", "Read", "Write", "WebSearch", "Task"):
        assert tool in c
    assert set(DISALLOWED) <= set(c)


def test_delegation_tools_are_removed():
    # An episode that answers by spawning a subagent, a workflow or a background
    # task is not the episode being scored, and the delegate's tool set is not
    # the one under test.
    for tool in ("Workflow", "Skill", "TaskCreate", "SendMessage", "Monitor"):
        assert tool in DISALLOWED


def test_toolsearch_is_kept():
    # The proxy's own tools arrive deferred, so ToolSearch is how the agent
    # reaches run_sparql at all — it was called 229 times across the first 156
    # recorded episodes. Removing it does not tighten the isolation, it ends the
    # benchmark.
    assert "ToolSearch" not in DISALLOWED


def test_mcp_config_spawns_our_proxy_with_the_level():
    from pathlib import Path

    payload = json.loads(
        mcp_config(
            "C",
            profile_path=Path("/p/x.toml"),
            log_path=Path("/tmp/l.json"),
            csv_path=Path("/tmp/a.csv"),
        )
    )
    server = payload["mcpServers"]["okn"]
    assert "okn_benchmark.proxy_main" in server["args"]
    # The subprocess is told the descriptive name, not the internal letter.
    assert server["args"][server["args"].index("--level") + 1] == "all-tools"
    assert "/p/x.toml" in server["args"]
    # Must be the interpreter that has okn_benchmark installed.
    assert server["command"].endswith("python") or "python" in server["command"]


def test_level_a_config_carries_no_profile():
    from pathlib import Path

    payload = json.loads(
        mcp_config(
            "A",
            profile_path=None,
            log_path=Path("/tmp/l.json"),
            csv_path=Path("/tmp/a.csv"),
        )
    )
    assert "--profile" not in payload["mcpServers"]["okn"]["args"]


def test_mcp_config_paths_are_absolute():
    # The agent host spawns the proxy in the agent's scratch cwd. A relative
    # --out therefore lands the call log and the CSV under <attempt>/cwd/, the
    # runner finds neither, and a correct episode scores zero with no metrics
    # and no startup error -- a silent, total loss across a whole run.
    from pathlib import Path

    payload = json.loads(
        mcp_config(
            "C",
            profile_path=Path("profiles/p.toml"),
            log_path=Path("runs/q/cond/attempt-1/calls.json"),
            csv_path=Path("runs/q/cond/attempt-1/answer.csv"),
        )
    )
    args = payload["mcpServers"]["okn"]["args"]
    for flag in ("--log", "--csv", "--profile"):
        assert Path(args[args.index(flag) + 1]).is_absolute(), flag


def test_withheld_tools_ride_in_the_proxy_command():
    from pathlib import Path

    payload = json.loads(
        mcp_config(
            "C",
            profile_path=Path("/p/x.toml"),
            log_path=Path("/tmp/l.json"),
            csv_path=Path("/tmp/a.csv"),
            disabled_tools=("route_query", "get_join_strategy"),
        )
    )
    args = payload["mcpServers"]["okn"]["args"]
    withheld = [args[i + 1] for i, a in enumerate(args) if a == "--without-tool"]
    # Sorted, so the rendered command is stable across invocations -- `--resume`
    # compares command.txt byte for byte.
    assert withheld == ["get_join_strategy", "route_query"]


def test_an_un_ablated_config_carries_no_withholding():
    from pathlib import Path

    payload = json.loads(
        mcp_config(
            "C",
            profile_path=Path("/p/x.toml"),
            log_path=Path("/tmp/l.json"),
            csv_path=Path("/tmp/a.csv"),
        )
    )
    assert "--without-tool" not in payload["mcpServers"]["okn"]["args"]


def test_resume_will_not_hand_back_a_full_episode_for_an_ablated_one(tmp_path):
    # The guard that keeps an ablation from being quietly filled in with
    # attempts from the un-ablated arm. Nothing else on disk would notice: the
    # condition name differs, but --resume matches on the recorded command.
    from pathlib import Path

    from okn_benchmark import paths as P
    from okn_benchmark.runner import recorded

    def invocation(disabled):
        return command(
            "C",
            profile_path=Path("/p/x.toml"),
            log_path=tmp_path / "calls.json",
            csv_path=tmp_path / "answer.csv",
            model="opus",
            disabled_tools=disabled,
        )

    full = invocation(())
    ablated = invocation(("route_query",))
    assert full != ablated

    (tmp_path / P.PROMPT_TXT).write_text("ask", encoding="utf-8")
    (tmp_path / P.COMMAND_TXT).write_text("\n".join(full) + "\n", encoding="utf-8")
    (tmp_path / P.EPISODE_JSON).write_text('{"id": "q", "wall_s": 1}', encoding="utf-8")

    assert recorded(tmp_path, cmd=full, prompt="ask") is not None
    assert recorded(tmp_path, cmd=ablated, prompt="ask") is None


# --- eager persistence -----------------------------------------------------


def test_log_is_written_before_the_process_ends(tmp_path):
    # The agent host kills the proxy rather than closing the stream, so a log
    # written only at shutdown is lost -- the episode then reads as a silent
    # zero even when the agent answered correctly. Every mutation must flush.
    log_path = tmp_path / "calls.json"
    csv_path = tmp_path / "answer.csv"
    log = CallLog(log_path=log_path, csv_path=csv_path)

    log.record(ToolCall("run_sparql", "{}", 0.5, True, row_count=3))
    assert json.loads(log_path.read_text())["metrics"]["queries_run"] == 1

    log.submit("a,b\n1,2\n")
    assert csv_path.read_text() == "a,b\n1,2\n"


def test_submitted_csv_is_scoreable(tmp_path):
    log = CallLog(csv_path=tmp_path / "answer.csv")
    log.submit("name,value\nZuni Pueblo,11.8\n")
    rows = parse_csv((tmp_path / "answer.csv").read_text())
    assert rows == [{"name": "Zuni Pueblo", "value": "11.8"}]


def test_log_without_paths_does_not_write(tmp_path):
    log = CallLog()
    log.record(ToolCall(SUBMIT_TOOL, "{}", 0.1, True))
    log.submit("x\n1\n")
    assert not list(tmp_path.iterdir())


# --- effort and model provenance -------------------------------------------


def test_effort_is_passed_when_set():
    from pathlib import Path

    from okn_benchmark.runner import command

    c = command(
        "A",
        profile_path=None,
        log_path=Path("/tmp/l.json"),
        csv_path=Path("/tmp/a.csv"),
        model="opus",
        effort="high",
    )
    assert "--effort" in c
    assert c[c.index("--effort") + 1] == "high"


def test_effort_is_omitted_when_unset():
    assert "--effort" not in cmd()


def test_resolved_model_is_recovered_from_the_transcript():
    # `--model opus` is an alias that drifts; a run is only reproducible if what
    # it actually resolved to is recorded.
    from okn_benchmark.runner import _resolved_model

    stdout = json.dumps(
        {
            "modelUsage": {
                # An auxiliary model does a few tokens of side work; the agent
                # is whichever produced the output.
                "claude-haiku-4-5-20251001": {
                    "outputTokens": 18,
                    "canonicalModel": "claude-haiku-4-5",
                },
                "claude-opus-5": {
                    "outputTokens": 3493,
                    "canonicalModel": "claude-opus-5",
                },
            }
        }
    )
    assert _resolved_model(stdout) == "claude-opus-5"


def test_resolved_model_tolerates_a_missing_transcript():
    from okn_benchmark.runner import _resolved_model

    assert _resolved_model("not json") is None
    assert _resolved_model(json.dumps({})) is None


# --- the runs tree ---------------------------------------------------------


def test_runner_artifacts_use_the_shared_path_names(tmp_path):
    # These filenames were previously composed in four modules; a rename in one
    # would silently orphan the others. Pin them.
    from okn_benchmark import paths

    for name in (
        paths.PROMPT_TXT,
        paths.ANSWER_CSV,
        paths.CALLS_JSON,
        paths.AGENT_JSON,
        paths.COMMAND_TXT,
        paths.EPISODE_JSON,
        paths.SCRATCH_DIR,
    ):
        assert name and "/" not in name


# --- resuming --------------------------------------------------------------


def episode(
    tmp_path, *, cmd=("claude", "-p"), prompt="Find the thing.", timeout=900.0, **fields
):
    """An attempt directory as `run_once` leaves it."""
    from okn_benchmark import paths
    from okn_benchmark.runner import AgentRun, _record

    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / paths.PROMPT_TXT).write_text(prompt, encoding="utf-8")
    (tmp_path / paths.COMMAND_TXT).write_text("\n".join(cmd) + "\n", encoding="utf-8")
    _record(
        tmp_path,
        AgentRun(
            **{
                "id": "spoke-okn_simple",
                "wall_s": 12.5,
                "exit_code": 0,
                "result_text": "Submitted: 7 rows.",
                "model_resolved": "claude-opus-5",
                **fields,
            }
        ),
        timeout=timeout,
    )
    return tmp_path


def test_a_recorded_episode_is_reused(tmp_path):
    from okn_benchmark.runner import recorded

    d = episode(tmp_path / "attempt-1")
    run = recorded(d, cmd=["claude", "-p"], prompt="Find the thing.")

    assert run is not None and run.resumed
    # The runner's own measurements survive the round trip; re-deriving them
    # from the agent host's report would quietly change what was measured.
    assert run.wall_s == 12.5
    assert run.model_resolved == "claude-opus-5"


def test_a_different_command_is_not_reused(tmp_path):
    from okn_benchmark.runner import recorded

    # Switching the profile from a remote server to a local one leaves the
    # condition name, model and effort identical: the command is the only thing
    # that changes, so it is the only thing that can catch the blend.
    d = episode(tmp_path / "attempt-1", cmd=("claude", "-p", "--profile", "remote"))
    assert (
        recorded(
            d, cmd=["claude", "-p", "--profile", "local"], prompt="Find the thing."
        )
        is None
    )


def test_a_different_prompt_is_not_reused(tmp_path):
    from okn_benchmark.runner import recorded

    d = episode(tmp_path / "attempt-1", prompt="Find the thing.")
    assert recorded(d, cmd=["claude", "-p"], prompt="Find something else.") is None


def test_a_timeout_is_reused_at_the_same_deadline(tmp_path):
    from okn_benchmark.runner import recorded

    d = episode(
        tmp_path / "attempt-1",
        error="agent timed out after 900.0s",
        exit_code=-1,
        timed_out=True,
    )
    run = recorded(d, cmd=["claude", "-p"], prompt="Find the thing.", timeout=900.0)
    # A timeout is a real outcome. Nothing has changed, so do not pay for it
    # again.
    assert run is not None and run.timed_out


def test_a_timeout_is_rerun_when_the_deadline_is_raised(tmp_path):
    from okn_benchmark.runner import recorded

    # --agent-timeout is a runner-side wait, so it never reaches command.txt:
    # without this, raising it and resuming hands back the very timeouts the
    # raise was meant to retry.
    d = episode(
        tmp_path / "attempt-1",
        error="agent timed out after 900.0s",
        exit_code=-1,
        timed_out=True,
    )
    assert (
        recorded(d, cmd=["claude", "-p"], prompt="Find the thing.", timeout=1800.0)
        is None
    )


def test_a_successful_episode_is_reused_however_the_deadline_moves(tmp_path):
    from okn_benchmark.runner import recorded

    d = episode(tmp_path / "attempt-1")
    run = recorded(d, cmd=["claude", "-p"], prompt="Find the thing.", timeout=1800.0)
    assert run is not None and run.resumed


def test_an_episode_that_died_without_answering_is_not_reused(tmp_path):
    from okn_benchmark.runner import recorded

    # A session limit, an expired login, a crashed host: two seconds, no tools,
    # nothing measured. Caching it makes --resume hand the failure back forever.
    d = episode(
        tmp_path / "attempt-1",
        error="claude exited 1: ",
        exit_code=1,
        result_text="You've hit your session limit",
    )
    assert recorded(d, cmd=["claude", "-p"], prompt="Find the thing.") is None


def test_a_crash_after_answering_is_still_a_measurement(tmp_path):
    from okn_benchmark import paths
    from okn_benchmark.runner import recorded

    # It answered, then died. The answer is real; discarding it would throw away
    # a measurement the run already paid for.
    d = episode(tmp_path / "attempt-1", error="claude exited 1: ", exit_code=1)
    (d / paths.ANSWER_CSV).write_text("a,b\n1,2\n", encoding="utf-8")
    run = recorded(d, cmd=["claude", "-p"], prompt="Find the thing.")
    assert run is not None and run.resumed


def test_an_interrupted_attempt_is_not_reused(tmp_path):
    from okn_benchmark import paths
    from okn_benchmark.runner import recorded

    # Killed mid-episode: the prompt and command are on disk, because they are
    # written first, but nothing recorded an outcome.
    d = tmp_path / "attempt-1"
    d.mkdir()
    (d / paths.PROMPT_TXT).write_text("Find the thing.", encoding="utf-8")
    (d / paths.COMMAND_TXT).write_text("claude\n-p\n", encoding="utf-8")
    assert recorded(d, cmd=["claude", "-p"], prompt="Find the thing.") is None


def test_an_attempt_predating_episode_json_is_recovered(tmp_path):
    from okn_benchmark import paths
    from okn_benchmark.runner import recorded

    d = tmp_path / "attempt-1"
    d.mkdir()
    (d / paths.PROMPT_TXT).write_text("Find the thing.", encoding="utf-8")
    (d / paths.COMMAND_TXT).write_text("claude\n-p\n", encoding="utf-8")
    (d / paths.AGENT_JSON).write_text(
        json.dumps(
            {
                "is_error": False,
                "duration_ms": 184542,
                "result": "Submitted: 7 rows.",
                "modelUsage": {"claude-opus-5": {"outputTokens": 2452}},
            }
        ),
        encoding="utf-8",
    )

    run = recorded(d, cmd=["claude", "-p"], prompt="Find the thing.", question_id="q1")
    assert run is not None and run.resumed
    assert run.id == "q1"
    assert run.wall_s == 184.54
    assert run.model_resolved == "claude-opus-5"
    # Recovered, not measured -- and said so on disk, since duration_ms is the
    # agent's own clock and excludes process startup.
    written = json.loads((d / paths.EPISODE_JSON).read_text())
    assert written["source"] == paths.AGENT_JSON


def test_mcp_config_points_the_proxy_at_the_attempt_directory(tmp_path):
    from okn_benchmark import paths

    a = paths.attempt_dir(tmp_path, "q1", "sparql-only__kg-not-named", 1)
    payload = json.loads(
        mcp_config(
            "A",
            profile_path=None,
            log_path=a / paths.CALLS_JSON,
            csv_path=a / paths.ANSWER_CSV,
        )
    )
    args = payload["mcpServers"]["okn"]["args"]
    assert str(a / paths.CALLS_JSON) in args
    assert str(a / paths.ANSWER_CSV) in args
    # command.txt embeds these absolute paths, which is why it is re-runnable
    # only in the directory that produced it.
    assert "attempt-1" in str(a)


def test_leak_exemptions_ride_in_the_proxy_command():
    from pathlib import Path

    payload = json.loads(
        mcp_config(
            "C",
            profile_path=Path("/p/x.toml"),
            log_path=Path("/tmp/l.json"),
            csv_path=Path("/tmp/a.csv"),
            disabled_tools=("list_graphs",),
            leak_exempt=("route_query", "get_schema"),
        )
    )
    args = payload["mcpServers"]["okn"]["args"]
    exempt = [args[i + 1] for i, a in enumerate(args) if a == "--leak-exempt"]
    # Sorted, like --without-tool: --resume compares command.txt byte for byte.
    assert exempt == ["get_schema", "route_query"]


def test_an_unguarded_config_carries_no_exemptions():
    from pathlib import Path

    payload = json.loads(
        mcp_config(
            "C",
            profile_path=Path("/p/x.toml"),
            log_path=Path("/tmp/l.json"),
            csv_path=Path("/tmp/a.csv"),
        )
    )
    assert "--leak-exempt" not in payload["mcpServers"]["okn"]["args"]
