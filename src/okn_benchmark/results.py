"""Turn a submitted CSV into rows, and hold one question's scored outcome."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .score import Comparison


def parse_csv(text: str) -> list[dict[str, Any]]:
    """Parse a submitted CSV into rows.

    Tolerant on purpose: the agent is being scored on the data it found, not on
    its CSV hygiene. Blank lines are dropped, and a stray fenced code block
    (```csv ... ```) is unwrapped — models emit those often enough that failing
    on one would measure formatting rather than querying.
    """
    body = text.strip()
    if body.startswith("```"):
        lines = body.splitlines()
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        body = "\n".join(lines).strip()
    if not body:
        return []

    reader = csv.DictReader(io.StringIO(body))
    rows: list[dict[str, Any]] = []
    for raw in reader:
        # A short row pads with None; a long one collects under None. Keep the
        # named cells and drop the overflow rather than rejecting the answer.
        row = {k: v for k, v in raw.items() if k is not None}
        if any(v not in (None, "") for v in row.values()):
            rows.append(row)
    return rows


def _cell(value: Any) -> str:
    """Render one value the way an agent would be expected to write it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def write_csv(
    rows: list[dict[str, Any]], columns: list[str] | None, path: Path
) -> Path:
    r"""Write result rows as CSV — the same shape an agent submits.

    Ground truth in the same format as ``answer.csv`` means the two can simply
    be diffed. ``columns`` preserves the answer key's SELECT order so they line
    up; without it, first-seen key order is used.

    Lines end in ``\n``, not the ``\r\n`` :mod:`csv` defaults to. Agents submit
    ``\n``, so the default made a *correct* answer differ from ground truth on
    every single line under ``diff`` — the file whose whole purpose is to be
    diffable, failing at it invisibly, since the two render identically on screen.
    """
    names = list(columns or [])
    for row in rows:
        for key in row:
            if key not in names:
                names.append(key)

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(names)
        for row in rows:
            writer.writerow([_cell(row.get(n)) for n in names])
    return path


@dataclass
class Attempt:
    """One episode: the agent answering a question once."""

    #: 1-based, matching the ``run-N`` directory it was written to.
    index: int
    #: None when the agent never submitted anything.
    comparison: Comparison | None
    metrics: dict[str, Any] = field(default_factory=dict)
    wall_s: float = 0.0
    #: Wall-clock minus time spent inside the server.
    agent_s: float = 0.0
    error: str | None = None

    @property
    def blocked(self) -> bool:
        """Did this episode never reach the tools at all?

        Zero calls and nothing submitted. That is not a wrong answer — the
        agent was never in a position to give one, usually because the proxy
        failed to start and the host registered no tools. Counting it as a miss
        attributes a plumbing failure to the server under test.

        Requires **positive evidence**. Concluding "blocked" from missing
        metrics would quietly drop genuine failures out of the denominator,
        which is the one direction that inflates a score; a miss wrongly kept
        in only understates it. So an unrecorded episode counts as a miss, as
        it always did.
        """
        # A comparison exists only because a CSV was submitted, so this episode
        # reached the tools whatever else is recorded.
        if self.comparison is not None:
            return False
        recorded = self.metrics.get("blocked")
        if recorded is not None:
            return bool(recorded)
        if "total_calls" not in self.metrics:
            return False
        return not self.metrics["total_calls"] and not self.metrics.get("submitted")

    @property
    def blocked_reason(self) -> str | None:
        """Why the proxy never served, if it said."""
        reason = self.metrics.get("startup_error")
        return str(reason) if reason else None

    @property
    def exact(self) -> bool:
        """Did the answer match, allowing for IRI serialization?"""
        return bool(self.comparison and self.comparison.normalized.exact)

    @property
    def ordered_exact(self) -> bool:
        """Did it match in the order the prompt asked for?"""
        return bool(self.comparison and self.comparison.normalized.ordered_exact)

    @property
    def strict_exact(self) -> bool:
        """Did the answer match without IRI normalization or numeric snapping?

        The gap from :attr:`exact` is how far the servers' serializations
        diverge, which is worth seeing rather than hiding.
        """
        return bool(self.comparison and self.comparison.strict.exact)

    @property
    def f1(self) -> float:
        """Partial credit, so a near-miss scores above zero."""
        return self.comparison.normalized.f1 if self.comparison else 0.0

    @property
    def diagnosis(self) -> str | None:
        """One line explaining a miss, or ``None`` if it matched."""
        cols = self.comparison.columns if self.comparison else None
        return cols.summary() if cols else None

    def as_dict(self) -> dict[str, Any]:
        """Render for JSON output."""
        return {
            "index": self.index,
            "exact": self.exact,
            "ordered_exact": self.ordered_exact,
            "f1": round(self.f1, 4),
            "blocked": self.blocked,
            "blocked_reason": self.blocked_reason,
            "error": self.error,
            "diagnosis": self.diagnosis,
            "comparison": self.comparison.as_dict() if self.comparison else None,
            "metrics": self.metrics,
            "timing": {
                "wall_s": self.wall_s,
                "server_s": self.metrics.get("server_time_s", 0.0),
                "agent_s": self.agent_s,
            },
        }


@dataclass
class QuestionResult:
    """One question, in one condition, over one or more attempts.

    Repeats exist because a single episode cannot distinguish "the agent cannot
    do this" from "the agent does this sometimes". Aggregates therefore report
    *always* and *ever* separately: the gap between them is the flakiness.
    """

    id: str
    tier: str | None
    tags: list[str]
    attempts: list[Attempt] = field(default_factory=list)
    #: How long the answer key itself took, as a floor for comparison.
    reference_s: float = 0.0
    #: Set when the question had no usable answer key, so nothing was scored.
    skipped: bool = False
    error: str | None = None

    @property
    def runs(self) -> int:
        """How many episodes were launched for this question."""
        return len(self.attempts)

    @property
    def ran(self) -> list[Attempt]:
        """Episodes that actually reached the tools.

        Every rate below is computed over these. An episode where the proxy
        never started measured nothing about the server, and averaging it in
        biases the score down by however often the plumbing failed — silently,
        and against whichever server happened to be under test at the time.
        """
        return [a for a in self.attempts if not a.blocked]

    @property
    def attempted(self) -> int:
        """How many episodes produced a measurement."""
        return len(self.ran)

    @property
    def blocked_count(self) -> int:
        """Episodes that never reached the tools."""
        return self.runs - self.attempted

    @property
    def blocked_out(self) -> bool:
        """Were *all* episodes blocked, so nothing was measured at all?"""
        return self.runs > 0 and self.attempted == 0

    @property
    def blocked_reason(self) -> str | None:
        """The first recorded reason the proxy failed to start."""
        for a in self.attempts:
            if a.blocked and a.blocked_reason:
                return a.blocked_reason
        return None

    @property
    def exact_count(self) -> int:
        """Episodes that ran and matched."""
        return sum(a.exact for a in self.ran)

    @property
    def exact_rate(self) -> float:
        """Fraction of *measured* episodes that matched."""
        return self.exact_count / self.attempted if self.attempted else 0.0

    @property
    def always_exact(self) -> bool:
        """Did every episode that ran match?

        False when nothing ran: a question that was never measured has not been
        answered correctly, whatever the reason.
        """
        return self.attempted > 0 and self.exact_count == self.attempted

    @property
    def ever_exact(self) -> bool:
        """Did any episode match?"""
        return self.exact_count > 0

    @property
    def flaky(self) -> bool:
        """Did the same question both pass and fail *when it ran*?

        The signal repeats exist to produce. Blocked episodes are excluded, or
        every plumbing failure would masquerade as model flakiness — which is
        exactly the misreading this whole distinction exists to prevent.
        """
        return self.attempted > 1 and 0 < self.exact_count < self.attempted

    @property
    def exact(self) -> bool:
        """Matched on every attempt. Identical to ``exact`` at one run."""
        return self.always_exact

    @property
    def ordered_exact(self) -> bool:
        """Matched in the requested order on every episode that ran."""
        return self.attempted > 0 and all(a.ordered_exact for a in self.ran)

    @property
    def strict_exact(self) -> bool:
        """Matched without normalization on every episode that ran.

        Aggregated over attempts like every figure beside it. Reading attempt 1
        alone put a one-episode sample in a table of all-episode aggregates, and
        the two are not comparable: a flaky question that happened to pass first
        time counted as strictly exact while its neighbouring column, computed
        over every attempt, called it a miss. That produced reports where strict
        stood *above* normalized — impossible when both are measured the same
        way, since normalization can only ever turn a miss into a match.
        """
        return self.attempted > 0 and all(a.strict_exact for a in self.ran)

    @property
    def f1(self) -> float:
        """Mean partial credit across episodes that ran."""
        return sum(a.f1 for a in self.ran) / self.attempted if self.attempted else 0.0

    @property
    def metrics(self) -> dict[str, Any]:
        """The first *measured* episode's metrics, for single-run reporting.

        Skipping blocked episodes here matters: a blocked one has no tools and
        no queries, so taking attempt 1 blindly reports an empty tool list for
        a question that used plenty.
        """
        ran = self.ran
        if ran:
            return ran[0].metrics
        return self.attempts[0].metrics if self.attempts else {}

    @property
    def mean_queries(self) -> float:
        """Queries per attempt.

        Averaged rather than taken from the first attempt, so it can be read
        beside ``exact_count/runs`` without the two describing different
        episodes.
        """
        if not self.attempted:
            return 0.0
        total = sum(float(a.metrics.get("queries_run", 0)) for a in self.ran)
        return total / self.attempted

    @property
    def mean_tool_calls(self) -> dict[str, float]:
        """Tool calls per attempt, so a repeated question is comparable with one run."""
        totals: dict[str, float] = {}
        for a in self.ran:
            for name, count in a.metrics.get("tool_calls", {}).items():
                totals[name] = totals.get(name, 0.0) + count
        n = self.attempted
        return {k: v / n for k, v in totals.items()} if n else {}

    @property
    def wall_s(self) -> float:
        """Mean wall-clock across episodes that ran."""
        n = self.attempted
        return sum(a.wall_s for a in self.ran) / n if n else 0.0

    @property
    def agent_s(self) -> float:
        """Mean agent time across episodes that ran."""
        n = self.attempted
        return sum(a.agent_s for a in self.ran) / n if n else 0.0

    @property
    def server_s(self) -> float:
        """Mean server time across episodes that ran."""
        n = self.attempted
        if not n:
            return 0.0
        return sum(float(a.metrics.get("server_time_s", 0.0)) for a in self.ran) / n

    @property
    def note(self) -> str | None:
        """A one-line caveat about how many episodes actually ran."""
        if not self.blocked_count:
            return None
        reason = f" ({self.blocked_reason})" if self.blocked_reason else ""
        if self.blocked_out:
            return f"nothing measured — no episode reached the tools{reason}"
        plural = "s" if self.blocked_count > 1 else ""
        return (
            f"{self.blocked_count} of {self.runs} episode{plural} never reached "
            f"the tools{reason}"
        )

    @property
    def right_rows_wrong_field(self) -> bool:
        """Some attempt found the right rows and disagreed about one field.

        Worth separating from a real miss: row-level matching gives this the
        same zero as a failed query, so without it the two are indistinguishable.
        """
        return any(
            a.comparison and a.comparison.columns and a.comparison.columns.one_field_off
            for a in self.attempts
        )

    @property
    def diagnosis(self) -> str | None:
        """One line explaining a miss, or ``None`` if every attempt matched."""
        for a in self.attempts:
            if a.diagnosis:
                return a.diagnosis
        return None

    def as_dict(self) -> dict[str, Any]:
        """Render for ``result.json``."""
        first = self.attempts[0] if self.attempts else None
        return {
            "id": self.id,
            "tier": self.tier,
            "tags": self.tags,
            "skipped": self.skipped,
            "error": self.error or (first.error if first else None),
            "diagnosis": self.diagnosis,
            "runs": self.runs,
            # Episodes that produced a measurement. Every rate below is over
            # this, not over `runs`.
            "attempted": self.attempted,
            "blocked": self.blocked_count,
            "blocked_reason": self.blocked_reason,
            "exact_count": self.exact_count,
            "exact_rate": round(self.exact_rate, 4),
            "flaky": self.flaky,
            # Aggregates across every attempt. Reporting used to read these off
            # ``comparison`` and ``metrics``, which describe the *first* attempt
            # only — so a question that passed 2 of 3 rendered F1 1.00 next to
            # its own 2/3 tally.
            "f1": round(self.f1, 4),
            "ordered_exact": self.ordered_exact,
            "mean_queries": round(self.mean_queries, 1),
            "mean_tool_calls": {
                k: round(v, 1) for k, v in sorted(self.mean_tool_calls.items())
            },
            #: The first attempt, kept for its scoring detail.
            "comparison": first.comparison.as_dict()
            if first and first.comparison
            else None,
            "metrics": self.metrics,
            "timing": {
                "wall_s": round(self.wall_s, 2),
                "server_s": round(self.server_s, 2),
                "agent_s": round(self.agent_s, 2),
                "reference_s": self.reference_s,
            },
            "attempts": [a.as_dict() for a in self.attempts],
        }


@dataclass
class CellResult:
    """One cell of the run matrix: a condition applied to a whole corpus."""

    meta: dict[str, Any]
    questions: list[QuestionResult]

    @property
    def scored(self) -> list[QuestionResult]:
        """Questions that actually had ground truth to score against."""
        return [q for q in self.questions if not q.skipped]

    def summary(self) -> dict[str, Any]:
        """Aggregates across the cell."""
        scored = self.scored
        n = len(scored)
        if not n:
            return {"n": 0}

        # Averaged over attempts, so a cell run three times is comparable with
        # one run once rather than showing three times the work.
        tools: dict[str, float] = {}
        reached: dict[str, int] = {}
        blocked: dict[str, int] = {}
        queries = errored = introspective = 0.0
        for q in scored:
            # Over episodes that ran: a blocked one contributes no calls, and
            # dividing by `runs` would report a lower query count for a server
            # whose connection dropped, as though it had been more efficient.
            per = max(q.attempted, 1)
            for a in q.ran:
                for name, count in a.metrics.get("tool_calls", {}).items():
                    tools[name] = tools.get(name, 0.0) + count / per
                # A plain total, not a mean: "did the agent ever reach for what
                # we took away" is a yes/no about the arm, and averaging it over
                # attempts would round a single telling attempt down to nothing.
                for name, count in (a.metrics.get("withheld_attempts") or {}).items():
                    reached[name] = reached.get(name, 0) + int(count)
                # Also a total, and for the same reason: one blocked leak is a
                # back door that existed, whether or not it was typical.
                for name, count in (a.metrics.get("leaks_blocked") or {}).items():
                    blocked[name] = blocked.get(name, 0) + int(count)
                queries += a.metrics.get("queries_run", 0) / per
                errored += a.metrics.get("queries_errored", 0) / per
                introspective += a.metrics.get("queries_introspective", 0) / per

        runs = {q.runs for q in scored}
        return {
            "n": n,
            "runs_per_question": sorted(runs)[0] if len(runs) == 1 else sorted(runs),
            # Questions that matched on *every* attempt. At one run this is the
            # plain pass count.
            "exact": sum(q.always_exact for q in scored),
            # Questions that matched at least once. The gap from `exact` is the
            # flakiness the repeats were run to expose.
            "ever_exact": sum(q.ever_exact for q in scored),
            "flaky": sum(q.flaky for q in scored),
            # Episodes that never reached the tools, and questions left with no
            # measurement at all. Reported rather than folded into the score:
            # the rates above are over what ran, so without this the reader
            # cannot tell how much actually ran.
            "blocked_episodes": sum(q.blocked_count for q in scored),
            "blocked_out": sum(q.blocked_out for q in scored),
            # Mean per-question success rate — the headline under repeats, and
            # identical to exact/n when each question ran once.
            "exact_rate": round(sum(q.exact_rate for q in scored) / n, 4),
            "ordered_exact": sum(q.ordered_exact for q in scored),
            "mean_f1": round(sum(q.f1 for q in scored) / n, 4),
            "submitted": sum(1 for q in scored if q.metrics.get("submitted", False)),
            "strict_exact": sum(q.strict_exact for q in scored),
            # Misses that found the right rows and differed only on a field.
            # Scored zero like any other miss, but a different kind of failure.
            "right_rows_wrong_field": sum(
                1 for q in scored if q.right_rows_wrong_field
            ),
            # One decimal, like `tool_calls` below — these are the same
            # quantity counted two ways, and rounding only one of them printed
            # `queries 157` beside `run_sparql×157.3` in the same report. The
            # integer was the misleading one: it reads as a tally when nothing
            # ran 157 queries. It is a mean over attempts.
            "queries_run": round(queries, 1),
            "queries_errored": round(errored, 1),
            # Queries spent asking the graph about its own shape. High here
            # means the arm was rebuilding what a schema tool would have given.
            "queries_introspective": round(introspective, 1),
            "tool_calls": {k: round(v, 1) for k, v in sorted(tools.items())},
            "distinct_tools": sorted(tools),
            # Withheld tools the agent tried to call anyway. Absent from an
            # un-ablated cell, so nothing recorded before this reads differently.
            "withheld_attempts": dict(sorted(reached.items())),
            # Replies the leak guard cut, per tool. Non-zero means a surviving
            # tool was serving the withheld capability back.
            "leaks_blocked": dict(sorted(blocked.items())),
            "wall_s": round(sum(q.wall_s for q in scored), 1),
            "server_s": round(sum(q.server_s for q in scored), 1),
            "agent_s": round(sum(q.agent_s for q in scored), 1),
        }

    def dump(self, path: Path) -> None:
        """Write the cell's results and summary."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "meta": self.meta,
                    "summary": self.summary(),
                    "questions": [q.as_dict() for q in self.questions],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def load_cell(path: Path) -> dict[str, Any]:
    """Read a cell's ``results.json`` back for reporting."""
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]
