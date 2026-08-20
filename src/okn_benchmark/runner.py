"""Drive the agent under test: one question, one condition, one subprocess.

The agent is the installed ``claude`` binary in headless mode. That binary — not
a bundled copy — is deliberate: the agent harness is part of what is being
measured, so the build must be pinned and recordable (``claude --version`` goes
into ``conditions/<name>.json``). It also means a failing cell is a shell command that can be
pasted and re-run interactively to see what the agent did.

No ``ANTHROPIC_API_KEY`` is involved; the binary uses the existing Claude Code
login.

Isolation matters as much as the tool level. Without it the run measures the
operator's machine rather than the server:

``--strict-mcp-config``
    Only the proxy is connected. The user's own ``mcp-okn`` entry in
    ``~/.claude.json`` must not leak in.
a scratch working directory
    Auto-memory and project ``CLAUDE.md`` are both keyed by the working
    directory, so running from an empty temp dir reaches neither. This matters
    concretely: ``~/.claude/projects/-Users-peter-GitRepositories-mcp-okn/memory/``
    holds notes about OKN crosswalks and query patterns, which would otherwise
    feed answers straight to the agent.

    ``--bare`` would also do this, and was tried first — but it declares that
    "Anthropic auth is strictly ANTHROPIC_API_KEY or apiKeyHelper (OAuth and
    keychain are never read)", which defeats the whole no-API-key premise. The
    run fails with "Not logged in". Directory isolation gets the same result
    without touching auth.
``--setting-sources`` (empty)
    Loads no user, project or local settings.
``--exclude-dynamic-system-prompt-sections``
    Drops cwd, env info, memory paths and git status: per-machine, per-run noise.
``--disable-slash-commands``
    Removes every skill. Skills are not settings, so ``--setting-sources ""`` does
    not touch them and a personal or plugin skill would reach the agent — while
    the CLI's own bundled ones are advertised in context on any machine. Note
    ``--bare`` is no substitute here: it states outright that skills still
    resolve.
``--disallowed-tools``
    Removes the built-ins, so the only way to reach data is through the proxy.

:data:`DISALLOWED` is a blocklist, which rots: it is only as complete as the tool
surface on the day it was written, and a CLI upgrade adds tools silently. Verify
it against a real episode after upgrading ``claude`` — run one with these exact
flags and ask it to name every tool and skill it has. Anything but ``ToolSearch``
and ``mcp__okn__*`` belongs in the list.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths
from .proxy import LEVEL_NAMES, SUBMIT_TOOL, Level
from .rqfile import RqRecord

#: The MCP server name the proxy is registered under. Tool names the agent sees
#: are therefore ``mcp__okn__<tool>``.
SERVER_KEY = "okn"

#: Built-in tools removed from the agent's context. A bare name removes the tool
#: entirely rather than merely gating it.
#:
#: Two groups. The first reaches data or the filesystem directly, which would
#: bypass the proxy the benchmark exists to measure. The second delegates —
#: subagents, workflows, background tasks, messages to other sessions — and an
#: episode that answers by spawning something else is not the episode being
#: scored, whatever tools the delegate turns out to have.
#:
#: **ToolSearch is deliberately absent.** The proxy's own tools arrive deferred,
#: so ToolSearch is how the agent reaches ``run_sparql`` at all; it was called 229
#: times across the first 156 recorded episodes. Removing it does not tighten the
#: isolation, it ends the benchmark.
DISALLOWED = (
    # Direct access to data, files or the shell.
    "Bash",
    "Read",
    "Write",
    "Edit",
    "NotebookEdit",
    "Glob",
    "Grep",
    "WebSearch",
    "WebFetch",
    "KillShell",
    "BashOutput",
    "TodoWrite",
    # Delegation and orchestration.
    "Task",
    "TaskCreate",
    "TaskGet",
    "TaskList",
    "TaskUpdate",
    "Workflow",
    "Skill",
    "SendMessage",
    "ListAgents",
    "Monitor",
    "CronCreate",
    "CronDelete",
    "CronList",
    "ScheduleWakeup",
    "PushNotification",
    "RemoteTrigger",
    "DesignSync",
    "EnterWorktree",
    "ExitWorktree",
    "ReportFindings",
)

#: Appended to every prompt, byte-identical in every arm.
CSV_SUFFIX = (
    "Save the results as a csv file, no prose!\n"
    f"Call the {SUBMIT_TOOL} tool with the complete result table. Use a header row "
    "of column names. Write IRIs in full — the complete IRI, not a prefixed or "
    "abbreviated form."
)

#: The system prompt. Deliberately minimal: what the agent knows about the data
#: must come from the tools it is given, which is the whole point of the levels.
SYSTEM_PROMPT = (
    "You answer data questions by querying knowledge graphs with the tools you "
    "have been given. Work from those tools alone. When you are confident in the "
    f"answer, submit it with {SUBMIT_TOOL}."
)


class RunnerError(RuntimeError):
    """The agent could not be launched."""


@dataclass
class AgentRun:
    """The outcome of one agent episode."""

    id: str
    wall_s: float
    exit_code: int
    #: ``claude``'s own final result text, for the transcript.
    result_text: str
    error: str | None = None
    #: What the model alias actually resolved to. ``--model opus`` is an alias
    #: that drifts, so a run is only reproducible if the resolved id is kept.
    model_resolved: str | None = None
    #: True when this episode was read back off disk instead of run. Reported,
    #: never inferred: a resumed run must not read as a fresh one.
    resumed: bool = False
    #: True when the runner killed the agent at ``--agent-timeout``. Recorded as
    #: a flag rather than left to be parsed back out of ``error``, because
    #: ``--resume`` has to tell a timeout from every other failure.
    timed_out: bool = False


def claude_binary() -> str:
    """Locate the installed ``claude``."""
    found = shutil.which("claude")
    if not found:
        raise RunnerError(
            "`claude` not found on PATH — the runner drives the installed "
            "Claude Code binary. Install it, or use the claude-agent-sdk path."
        )
    return found


def claude_version() -> str:
    """The binary's version, recorded so a result is attributable to a build."""
    try:
        out = subprocess.run(
            [claude_binary(), "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return out.stdout.strip() or "unknown"


def build_prompt(record: RqRecord, *, kg_hint: str) -> str:
    """Assemble what the agent is actually asked.

    ``kg_hint``:
        ``none`` — the summary as written. Choosing the graph is part of the task.
        ``tags`` — plus a line naming the KGs from ``#+ tags:``.

    The assembled text is written to the run directory, so what the agent
    received is auditable rather than reconstructed from flags.
    """
    parts = [record.summary]
    if kg_hint == "tags" and record.tags:
        if len(record.tags) == 1:
            parts.append(f"Use this knowledge graph: {record.tags[0]}.")
        else:
            named = ", ".join(record.tags)
            parts.append(f"Use these knowledge graphs: {named}.")
    parts.append(CSV_SUFFIX)
    return "\n\n".join(parts)


def mcp_config(
    level: Level,
    *,
    profile_path: Path | None,
    log_path: Path,
    csv_path: Path,
    disabled_tools: tuple[str, ...] = (),
    leak_exempt: tuple[str, ...] = (),
) -> str:
    """The ``--mcp-config`` payload: spawn our proxy, and only our proxy.

    Every path is absolute. The agent host spawns the proxy with the *agent's*
    scratch cwd, not ours, so a relative ``--out`` would send the call log and
    the submitted CSV to ``<attempt>/cwd/<relative path>`` — where nothing looks
    for them. The runner would then find no answer and score a real episode
    zero, with no metrics and no startup error to give the loss away.

    ``disabled_tools`` rides here rather than being applied runner-side, which
    is what makes ``--resume`` safe across an ablation: the withheld names land
    in ``command.txt``, and :func:`recorded` compares that byte for byte, so an
    ablated attempt can never be handed back for a full one. Sorted for the
    same reason — the rendered command has to be stable across invocations.
    """
    args = [
        "-m",
        "okn_benchmark.proxy_main",
        "--level",
        LEVEL_NAMES[level],
        "--log",
        str(log_path.resolve()),
        "--csv",
        str(csv_path.resolve()),
    ]
    for name in sorted(disabled_tools):
        args += ["--without-tool", name]
    for name in sorted(leak_exempt):
        args += ["--leak-exempt", name]
    if profile_path is not None:
        args += ["--profile", str(profile_path.resolve())]
    return json.dumps(
        {
            "mcpServers": {
                SERVER_KEY: {
                    # The interpreter running us has okn_benchmark installed;
                    # a bare `python3` from PATH would not.
                    "command": sys.executable,
                    "args": args,
                }
            }
        }
    )


def command(
    level: Level,
    *,
    profile_path: Path | None,
    log_path: Path,
    csv_path: Path,
    model: str,
    effort: str | None = None,
    max_turns: int | None = None,
    disabled_tools: tuple[str, ...] = (),
    leak_exempt: tuple[str, ...] = (),
) -> list[str]:
    """The full ``claude`` invocation for one episode."""
    cmd = [
        claude_binary(),
        "-p",
        "--output-format",
        "json",
        "--model",
        model,
        "--system-prompt",
        SYSTEM_PROMPT,
        "--mcp-config",
        mcp_config(
            level,
            profile_path=profile_path,
            log_path=log_path,
            csv_path=csv_path,
            disabled_tools=disabled_tools,
            leak_exempt=leak_exempt,
        ),
        "--strict-mcp-config",
        # Isolation — see the module docstring. Note there is deliberately
        # no --bare: it refuses to read the OAuth login this depends on.
        "--setting-sources",
        "",
        "--exclude-dynamic-system-prompt-sections",
        # Skills are not settings, so --setting-sources does not reach them.
        "--disable-slash-commands",
        "--disallowed-tools",
        *DISALLOWED,
        # Only the proxy is connected and every built-in is gone, so there is
        # nothing left to approve but our own read-only tools.
        "--permission-mode",
        "bypassPermissions",
    ]
    # Reasoning effort materially changes how hard the agent works, so leaving
    # it implicit makes a run unreproducible and incomparable with any other
    # setting. Recorded with the condition, alongside the model.
    if effort is not None:
        cmd += ["--effort", effort]
    if max_turns is not None:
        cmd += ["--max-turns", str(max_turns)]
    return cmd


async def run_once(
    record: RqRecord,
    *,
    level: Level,
    profile_path: Path | None,
    out_dir: Path,
    model: str,
    kg_hint: str,
    effort: str | None = None,
    timeout: float = 900.0,
    max_turns: int | None = None,
    resume: bool = False,
    disabled_tools: tuple[str, ...] = (),
    leak_exempt: tuple[str, ...] = (),
) -> AgentRun:
    """Run one question in one condition, writing its artefacts to ``out_dir``.

    With ``resume``, an episode already recorded in ``out_dir`` is returned
    instead of being run again — but only if it was produced by exactly the
    command and prompt this call would issue. See :func:`recorded`.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    prompt = build_prompt(record, kg_hint=kg_hint)

    log_path = out_dir / paths.CALLS_JSON
    csv_path = out_dir / paths.ANSWER_CSV

    cmd = command(
        level,
        profile_path=profile_path,
        log_path=log_path,
        csv_path=csv_path,
        model=model,
        effort=effort,
        max_turns=max_turns,
        disabled_tools=disabled_tools,
        leak_exempt=leak_exempt,
    )

    if resume:
        already = recorded(
            out_dir,
            cmd=cmd,
            prompt=prompt,
            question_id=record.id,
            timeout=timeout,
        )
        if already is not None:
            return already

    (out_dir / paths.PROMPT_TXT).write_text(prompt, encoding="utf-8")
    # Re-runnable *in place*: the --mcp-config JSON embeds absolute --log and
    # --csv paths, so it is tied to the directory that produced it.
    (out_dir / paths.COMMAND_TXT).write_text("\n".join(cmd) + "\n", encoding="utf-8")

    # An empty working directory is the isolation boundary: auto-memory and
    # project CLAUDE.md are both keyed by cwd, so neither exists here.
    scratch = out_dir / paths.SCRATCH_DIR
    scratch.mkdir(exist_ok=True)

    start = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=scratch,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(prompt.encode("utf-8")), timeout=timeout
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        # A timeout is an outcome, not an interruption: record it like any
        # other, so `--resume` reuses it rather than spending the timeout again.
        return _record(
            out_dir,
            AgentRun(
                id=record.id,
                wall_s=round(time.perf_counter() - start, 2),
                exit_code=-1,
                result_text="",
                error=f"agent timed out after {timeout}s",
                timed_out=True,
            ),
            timeout=timeout,
        )
    wall = round(time.perf_counter() - start, 2)

    text = stdout.decode("utf-8", "replace")
    (out_dir / paths.AGENT_JSON).write_text(text, encoding="utf-8")
    if stderr:
        (out_dir / paths.AGENT_STDERR).write_text(
            stderr.decode("utf-8", "replace"), encoding="utf-8"
        )

    return _record(
        out_dir,
        AgentRun(
            id=record.id,
            wall_s=wall,
            exit_code=proc.returncode if proc.returncode is not None else -1,
            result_text=_final_text(text),
            model_resolved=_resolved_model(text),
            error=None
            if proc.returncode == 0
            else f"claude exited {proc.returncode}: "
            + stderr.decode("utf-8", "replace").strip()[:300],
        ),
        timeout=timeout,
    )


# --- resuming --------------------------------------------------------------

#: Value of ``episode.json``'s ``source`` when the runner timed the episode
#: itself, as against recovering it from the agent host's own report.
MEASURED = "measured"


def _record(
    out_dir: Path,
    run: AgentRun,
    *,
    source: str = MEASURED,
    timeout: float | None = None,
) -> AgentRun:
    """Write what the runner observed, and return it unchanged.

    Written last and unconditionally: `--resume` treats this file's presence as
    "this attempt finished", so anything written after it could be missing from
    an episode that resume would nonetheless call complete.

    ``timeout`` is the deadline the episode was given. It is not in the ``claude``
    command — it is a runner-side wait — so it is not in ``command.txt`` either,
    and this is the only place a later resume can read it back from.
    """
    (out_dir / paths.EPISODE_JSON).write_text(
        json.dumps(
            {
                "id": run.id,
                "wall_s": run.wall_s,
                "exit_code": run.exit_code,
                "error": run.error,
                "model_resolved": run.model_resolved,
                "result_text": run.result_text,
                "timed_out": run.timed_out,
                "agent_timeout_s": timeout,
                "source": source,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return run


def recorded(
    out_dir: Path,
    *,
    cmd: list[str],
    prompt: str,
    question_id: str = "",
    timeout: float | None = None,
) -> AgentRun | None:
    """The episode already in ``out_dir``, or ``None`` if there is none to reuse.

    Reuse is conditional on the recorded ``command.txt`` and ``prompt.txt``
    matching what is about to be run, byte for byte. That is the guard that
    keeps resume from blending two things: switching the profile from a remote
    server to a local one leaves the condition name, the model and the effort
    all unchanged, so nothing else on disk would notice, and half the attempts
    would silently belong to a different deployment.

    ``timeout`` closes the one hole that guard cannot see. ``--agent-timeout`` is
    a runner-side wait, so it never reaches ``command.txt``: raising it and
    resuming would otherwise hand back the very timeouts the raise was meant to
    retry. A timeout the operator has since decided to extend is not a settled
    result, so it is re-run; every other outcome still resumes.
    """
    if _read(out_dir / paths.PROMPT_TXT) != prompt:
        return None
    if _read(out_dir / paths.COMMAND_TXT) != "\n".join(cmd) + "\n":
        return None

    episode = _read_json(out_dir / paths.EPISODE_JSON)
    if episode is not None:
        if _extended_past(episode, timeout):
            return None
        if _died_without_answering(out_dir, episode):
            return None
        return AgentRun(
            id=str(episode.get("id") or question_id),
            wall_s=float(episode.get("wall_s", 0.0)),
            exit_code=int(episode.get("exit_code", 0)),
            result_text=str(episode.get("result_text", "")),
            error=episode.get("error"),
            model_resolved=episode.get("model_resolved"),
            timed_out=bool(episode.get("timed_out")),
            resumed=True,
        )
    return _from_agent_report(out_dir, question_id)


def _died_without_answering(out_dir: Path, episode: dict[str, Any]) -> bool:
    """Did the agent exit non-zero having submitted nothing?

    That is an environment failure, not a result. A session limit, an expired
    login or a crashed host all land here — the episode ran for two seconds,
    reached no tools and measured nothing about the server. Caching it would
    make ``--resume`` hand the failure back on every later attempt, so the whole
    sweep stays broken until the directories are cleared by hand.

    A non-zero exit *after* submitting is left alone: the agent answered and
    then died, and the answer is a real measurement. A timeout is excluded too
    — :func:`_extended_past` already decides that case on the deadline.
    """
    if episode.get("timed_out"):
        return False
    if int(episode.get("exit_code", 0) or 0) == 0:
        return False
    return not (out_dir / paths.ANSWER_CSV).is_file()


def _extended_past(episode: dict[str, Any], timeout: float | None) -> bool:
    """Whether ``episode`` timed out on a deadline since raised.

    Falls back to the error text for episodes recorded before ``timed_out``
    existed — those carry the message the timeout path has always written.
    """
    timed_out = episode.get("timed_out")
    if timed_out is None:
        timed_out = str(episode.get("error") or "").startswith("agent timed out")
    if not timed_out or timeout is None:
        return False
    was = episode.get("agent_timeout_s")
    # An unrecorded deadline cannot be compared. Reusing is the conservative
    # reading: it keeps resume from silently re-running episodes it used to keep.
    return was is not None and timeout > float(was)


def _from_agent_report(out_dir: Path, question_id: str) -> AgentRun | None:
    """Recover an episode written before ``episode.json`` existed.

    ``agent.json`` is the agent host's own report, written only once it exits
    cleanly, so its presence still means the episode finished. What it cannot
    give back is what the *runner* measured: ``duration_ms`` is the agent's own
    clock and excludes process startup and proxy connection, and there is no
    exit code in it at all. Both are recovered as best they can be and stamped
    ``source: agent.json``, so a timing read later is not taken for a measured
    one.
    """
    payload = _read_json(out_dir / paths.AGENT_JSON)
    if payload is None:
        return None
    failed = bool(payload.get("is_error"))
    raw = _read(out_dir / paths.AGENT_JSON) or ""
    return _record(
        out_dir,
        AgentRun(
            id=question_id,
            wall_s=round(float(payload.get("duration_ms", 0.0)) / 1000.0, 2),
            exit_code=1 if failed else 0,
            result_text=_final_text(raw),
            model_resolved=_resolved_model(raw),
            error=f"claude reported {payload.get('subtype') or 'an error'}"
            if failed
            else None,
            resumed=True,
        ),
        source=paths.AGENT_JSON,
    )


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _read_json(path: Path) -> dict[str, Any] | None:
    text = _read(path)
    if text is None:
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _resolved_model(stdout: str) -> str | None:
    """Which model actually served the episode.

    Claude Code reports per-model usage; the agent is whichever did the output
    work, since auxiliary models handle small side tasks with a handful of
    tokens.
    """
    try:
        usage = json.loads(stdout).get("modelUsage", {})
    except (ValueError, AttributeError):
        return None
    if not isinstance(usage, dict) or not usage:
        return None
    best = max(usage.items(), key=lambda kv: kv[1].get("outputTokens", 0))
    return str(best[1].get("canonicalModel") or best[0])


def _final_text(stdout: str) -> str:
    """Pull the final result string out of ``--output-format json``."""
    try:
        payload = json.loads(stdout)
    except ValueError:
        return stdout.strip()[:2000]
    if isinstance(payload, dict):
        return str(payload.get("result", ""))[:2000]
    return ""
