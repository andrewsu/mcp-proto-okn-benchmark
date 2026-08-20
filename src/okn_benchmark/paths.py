"""Every path and filename under a run directory, in one place.

A run tree is organised by **question**, not by condition:

.. code-block:: text

    runs/
      README.md                          generated summary
      summary.csv                        one row per question x condition
      conditions/
        sparql-only__kg-not-named.json   condition metadata + aggregate, once
      spoke-okn_simple_results/
        ground_truth.csv                 expected rows
        ground_truth.json                provenance a CSV cannot carry
        summary.csv                      this question across every condition
        sparql-only__kg-not-named/
          result.json
          attempt-1/
            prompt.txt answer.csv calls.json agent.json command.txt episode.json cwd/

That is how results are *read* — "how did every condition do on this question,
and how does each answer compare with the expected rows?" — even though a run is
*produced* one condition at a time, fanning out across question folders.

Centralising the names is not tidiness. They were previously composed ad hoc in
five modules, and the tree was created implicitly by five separate
``mkdir(parents=True)`` calls. That is how a run came to write a *directory*
named ``ground-truth.json``: one caller passed a file path where the writer
appended its own filename, and nothing was in a position to notice.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

# --- filenames -------------------------------------------------------------

#: Per-question expected rows, in the same shape as ``ANSWER_CSV`` so the two
#: can simply be diffed.
GROUND_TRUTH_CSV = "ground_truth.csv"
#: Endpoint, engine, answer-key fingerprint, the query itself, and its runtime.
GROUND_TRUTH_JSON = "ground_truth.json"
#: One question in one condition, across all its attempts.
RESULT_JSON = "result.json"
#: A condition's metadata and aggregate. This is the file that older docstrings
#: called ``meta.json``, a file that was never actually written.
CONDITION_JSON_SUFFIX = ".json"
#: Scannable tables, at the runs root and inside each question folder.
SUMMARY_CSV = "summary.csv"
#: The generated markdown summary.
README_MD = "README.md"


# Per-attempt artifacts.
PROMPT_TXT = "prompt.txt"
ANSWER_CSV = "answer.csv"
CALLS_JSON = "calls.json"
AGENT_JSON = "agent.json"
AGENT_STDERR = "agent.stderr"
COMMAND_TXT = "command.txt"
#: What the *runner* observed about the episode — wall time, exit code, the
#: resolved model. Written last, whatever the outcome, so its presence is also
#: what marks an attempt finished rather than interrupted. ``run --resume``
#: reads it.
EPISODE_JSON = "episode.json"
#: Empty scratch directory the agent runs in. Auto-memory and project
#: ``CLAUDE.md`` are keyed by working directory, so an empty one reaches neither.
SCRATCH_DIR = "cwd"

# --- directory names -------------------------------------------------------

#: Marks a runs root as published: the harness reads it but never writes to it.
#: The file's text is the reason, echoed in every refusal.
#:
#: A results tree is generated as well as recorded — ``README.md`` and
#: ``summary.csv`` are rewritten by ``run``, ``report`` and ``rescore``, and
#: ``rescore`` rewrites every ``result.json`` in place. Once a root has been
#: published, that is a liability rather than a convenience: a changed report
#: format, or one mistyped ``--out``, silently rewrites results nobody meant to
#: touch. Freezing turns those writes into refusals.
FROZEN = ".frozen"

#: Holds one JSON per condition.
CONDITIONS_DIR = "conditions"
#: Appended to a question id to form its folder.
QUESTION_DIR_SUFFIX = "_results"
#: Prefix for a single episode's directory, numbered from 1. "Attempt" rather
#: than "run": a *run* is now an invocation of ``okn-benchmark run``.
ATTEMPT_PREFIX = "attempt-"


#: Above this many withheld tools, the folder name carries a digest instead of
#: the names. Two fit legibly in a path; a longer list makes the folder unusable
#: at a shell prompt, and the full list is in ``conditions/<name>.json`` either
#: way.
NAMED_ABLATIONS = 2


def _ablation_suffix(disabled_tools: tuple[str, ...] | list[str]) -> str:
    """The part of a condition name that says what was withheld.

    Empty for an un-ablated run, so every folder recorded before per-tool
    ablation existed keeps exactly the name it has.
    """
    names = sorted(disabled_tools)
    if not names:
        return ""
    if len(names) <= NAMED_ABLATIONS:
        return "__no-" + "-".join(names)
    digest = hashlib.sha256(",".join(names).encode("utf-8")).hexdigest()[:6]
    return f"__no-{len(names)}-tools-{digest}"


def condition_name(
    *,
    level: str,
    server: str | None,
    kg_hint: str,
    disabled_tools: tuple[str, ...] | list[str] = (),
) -> str:
    """The folder name for a condition, derived from the run's own flags.

    Deriving rather than accepting a name means the label and the flags cannot
    disagree — the previous interface let a caller write level-A results into a
    directory called ``mcp-okn-all-tools``.

    >>> condition_name(level="A", server=None, kg_hint="none")
    'sparql-only__kg-not-named'
    >>> condition_name(level="C", server="mcp-okn", kg_hint="tags")
    'mcp-okn-all-tools__kg-named'
    >>> condition_name(level="C", server="mcp-okn", kg_hint="tags",
    ...                disabled_tools=["route_query"])
    'mcp-okn-all-tools__kg-named__no-route_query'
    >>> condition_name(level="C", server="mcp-okn", kg_hint="tags",
    ...                disabled_tools=["route_query", "get_join_strategy"])
    'mcp-okn-all-tools__kg-named__no-get_join_strategy-route_query'
    >>> condition_name(level="C", server="mcp-okn", kg_hint="none",
    ...                disabled_tools=["c", "a", "b"])
    'mcp-okn-all-tools__kg-not-named__no-3-tools-205830'
    """
    tools = "sparql-only" if level == "A" else f"{server or 'server'}-all-tools"
    hint = "kg-named" if kg_hint == "tags" else "kg-not-named"
    return f"{tools}__{hint}{_ablation_suffix(disabled_tools)}"


def frozen_marker(root: Path) -> Path:
    """The freeze marker for a runs root, whether or not it exists."""
    return root / FROZEN


def frozen_reason(root: Path) -> str | None:
    """Why ``root`` is frozen, or ``None`` if it is not.

    An empty or unreadable marker still freezes the root — the file's presence
    is the decision, and its text is only the explanation. Failing open on a
    marker we could not read would defeat the point of having one.
    """
    marker = frozen_marker(root)
    if not marker.is_file():
        return None
    try:
        return marker.read_text(encoding="utf-8").strip() or "no reason recorded"
    except OSError:
        return "no reason recorded"


def freeze(root: Path, reason: str) -> Path:
    """Write the freeze marker, and return its path."""
    marker = frozen_marker(root)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(reason.strip() + "\n", encoding="utf-8")
    return marker


def is_inside(path: Path, root: Path) -> bool:
    """Is ``path`` ``root`` itself, or somewhere beneath it?

    Used to keep ``report --markdown`` from writing into a frozen root by way
    of a path that does not look like one.
    """
    try:
        resolved, base = path.resolve(), root.resolve()
    except OSError:  # pragma: no cover - defensive
        return False
    return resolved == base or base in resolved.parents


def conditions_dir(root: Path) -> Path:
    """Where per-condition metadata lives."""
    return root / CONDITIONS_DIR


def condition_json(root: Path, condition: str) -> Path:
    """A condition's metadata and aggregate."""
    return conditions_dir(root) / f"{condition}{CONDITION_JSON_SUFFIX}"


def question_dir(root: Path, question_id: str) -> Path:
    """Everything about one ``.rq`` file."""
    return root / f"{question_id}{QUESTION_DIR_SUFFIX}"


def question_id_from_dir(path: Path) -> str | None:
    """Recover the question id from a folder name, or ``None`` if it isn't one."""
    name = path.name
    if not name.endswith(QUESTION_DIR_SUFFIX) or name == QUESTION_DIR_SUFFIX:
        return None
    return name[: -len(QUESTION_DIR_SUFFIX)]


def question_dirs(root: Path) -> list[Path]:
    """Every question folder under a runs root, sorted."""
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and question_id_from_dir(p))


def cell_dir(root: Path, question_id: str, condition: str) -> Path:
    """One question in one condition."""
    return question_dir(root, question_id) / condition


def attempt_dir(root: Path, question_id: str, condition: str, index: int) -> Path:
    """One episode. ``index`` is 1-based, matching the directory name."""
    return cell_dir(root, question_id, condition) / f"{ATTEMPT_PREFIX}{index}"


def attempt_dirs(cell: Path) -> list[Path]:
    """Every attempt directory in a cell, in numeric order."""
    if not cell.is_dir():
        return []
    found = [
        p for p in cell.iterdir() if p.is_dir() and p.name.startswith(ATTEMPT_PREFIX)
    ]
    return sorted(found, key=attempt_index)


def attempt_index(path: Path) -> int:
    """The 1-based episode number an attempt directory carries in its name.

    Parsed rather than enumerated so ``attempt-10`` sorts after ``attempt-2``,
    and so a re-score can line a directory up with its recorded attempt.
    """
    try:
        return int(path.name[len(ATTEMPT_PREFIX) :])
    except ValueError:  # pragma: no cover - defensive
        return 0


def ground_truth_csv(root: Path, question_id: str) -> Path:
    """Expected rows for a question, at the top of its folder."""
    return question_dir(root, question_id) / GROUND_TRUTH_CSV


def ground_truth_json(root: Path, question_id: str) -> Path:
    """Provenance for a question's expected rows."""
    return question_dir(root, question_id) / GROUND_TRUTH_JSON


def question_summary_csv(root: Path, question_id: str) -> Path:
    """A question across every condition and attempt."""
    return question_dir(root, question_id) / SUMMARY_CSV


def run_summary_csv(root: Path) -> Path:
    """Every question and condition in one table."""
    return root / SUMMARY_CSV


def readme(root: Path) -> Path:
    """The generated markdown summary."""
    return root / README_MD
