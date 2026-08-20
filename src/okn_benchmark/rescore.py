"""Re-apply the current scorer to results already on disk.

Scoring rules change; episodes are expensive. Every input the scorer needs is
already recorded — the submitted ``answer.csv`` and the ``ground_truth`` it was
judged against both live in the question folder — so re-scoring needs no model,
no server and no endpoint. It is a local, deterministic pass.

That matters beyond convenience. A scorer change otherwise leaves a run tree
holding numbers from two different scorers, and nothing in the tree says which
is which. Re-running to fix that spends model time to correct arithmetic, and
produces *different episodes* in the process, so the thing being compared has
quietly moved. Re-scoring keeps the episodes fixed and changes only the
judgement, which is the only honest way to restate an old result.

What it does **not** do: re-run answer keys. Ground truth is taken as recorded.
If the corpus itself changed, the fingerprint in ``ground_truth.json`` is what
detects that, and the fix is a new run rather than a re-score.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths
from .results import Attempt, CellResult, QuestionResult, parse_csv
from .score import DEFAULT_PRECISION, NUMERIC_REL_TOL, compare


@dataclass
class Change:
    """One question whose score moved."""

    condition: str
    question: str
    before: str
    after: str

    def __str__(self) -> str:
        """One line for the terminal."""
        return f"{self.condition} · {self.question}: {self.before} -> {self.after}"


@dataclass
class RescoreReport:
    """What a re-score touched, and what moved."""

    conditions: int = 0
    questions: int = 0
    attempts: int = 0
    changes: list[Change] = field(default_factory=list)
    #: Questions whose recorded ground truth could not be found. Their stored
    #: scores are left exactly as they were rather than being zeroed.
    without_truth: list[str] = field(default_factory=list)


def _ground_truth(root: Path, question_id: str) -> list[dict[str, Any]] | None:
    """The rows a question was scored against.

    Prefers ``ground_truth.json``: it carries the reference rows as the run
    itself held them, where the CSV has been through a string rendering. Falls
    back to the CSV so a tree written before that file existed still re-scores.
    """
    payload_path = paths.ground_truth_json(root, question_id)
    if payload_path.is_file():
        try:
            payload = json.loads(payload_path.read_text(encoding="utf-8"))
        except ValueError:
            payload = {}
        rows = payload.get("rows")
        if isinstance(rows, list) and rows:
            return rows

    csv_path = paths.ground_truth_csv(root, question_id)
    if csv_path.is_file():
        return parse_csv(csv_path.read_text(encoding="utf-8"))
    return None


def _attempts(
    cell: Path,
    stored: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    *,
    precision: int,
) -> list[Attempt]:
    """Rebuild a cell's attempts, re-scoring each submitted CSV.

    Everything except the comparison is carried over from the stored attempt:
    timings and tool counts describe the episode, and re-scoring must not
    pretend to have re-measured them.
    """
    by_index = {int(a.get("index", i + 1)): a for i, a in enumerate(stored)}
    out: list[Attempt] = []

    for directory in paths.attempt_dirs(cell):
        index = paths.attempt_index(directory)
        prior = by_index.get(index, {})
        answer = directory / paths.ANSWER_CSV

        comparison = None
        if answer.is_file():
            rows = parse_csv(answer.read_text(encoding="utf-8"))
            comparison = compare(reference, rows, precision=precision)

        timing = prior.get("timing") or {}
        out.append(
            Attempt(
                index=index,
                comparison=comparison,
                metrics=prior.get("metrics") or {},
                wall_s=float(timing.get("wall_s", 0.0)),
                agent_s=float(timing.get("agent_s", 0.0)),
                # The episode's own error, not the scorer's. An agent that
                # timed out still timed out however the answer is judged.
                error=prior.get("error"),
            )
        )
    return out


def _label(question: dict[str, Any]) -> str:
    """How a stored question's score reads, for a before/after line.

    Built on ``attempted``, not ``runs``. Excluding a blocked episode moves the
    denominator and leaves the launch count alone, so a label keyed on ``runs``
    reported "no change" for precisely the correction it exists to surface.

    F1 is always part of it, and at four decimals. Under repeats the label was
    once the exact count alone, so a scorer change that moved only the partial
    credit was invisible: ``rescore`` printed "no scores changed" while a
    reported mean F1 had in fact shifted. A tool that says nothing changed must
    have looked at everything it is claiming about.
    """
    runs = question.get("runs") or 0
    attempted = question.get("attempted", runs) or 0
    exact = question.get("exact_count") or 0
    blocked = question.get("blocked", 0) or 0
    f1 = question.get(
        "f1", (question.get("comparison") or {}).get("normalized", {}).get("f1")
    )

    parts: list[str] = []
    if runs > 1:
        parts.append(f"{exact}/{attempted} exact")
    if isinstance(f1, int | float):
        parts.append(f"f1={f1:.4f}")
    if not parts:
        parts.append("unscored")
    if blocked:
        parts.append(f"{blocked} blocked")
    return ", ".join(parts)


def rescore(root: Path, *, precision: int = DEFAULT_PRECISION) -> RescoreReport:
    """Re-score every condition under ``root`` in place.

    Rewrites each ``result.json``, each ``conditions/<name>.json`` and both
    summary CSVs. The caller re-renders the markdown.
    """
    report = RescoreReport()

    for path in sorted(paths.conditions_dir(root).glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        meta = payload.get("meta") or {}
        condition = meta.get("condition") or path.stem

        questions: list[QuestionResult] = []
        for stored in payload.get("questions") or []:
            question_id = stored.get("id")
            if not question_id:
                continue
            report.questions += 1

            reference = _ground_truth(root, question_id)
            if reference is None:
                # Nothing to score against. Keeping the recorded outcome is the
                # conservative choice: re-scoring against nothing would turn a
                # missing file into a wall of false failures.
                report.without_truth.append(question_id)
                questions.append(_carry_over(stored))
                continue

            attempts = _attempts(
                paths.cell_dir(root, question_id, condition),
                stored.get("attempts") or [],
                reference,
                precision=precision,
            )
            report.attempts += len(attempts)

            result = QuestionResult(
                id=question_id,
                tier=stored.get("tier"),
                tags=stored.get("tags") or [],
                attempts=attempts,
                reference_s=float((stored.get("timing") or {}).get("reference_s", 0.0)),
                skipped=bool(stored.get("skipped")),
                error=stored.get("error"),
            )
            questions.append(result)

            before, after = _label(stored), _label(result.as_dict())
            if before != after:
                report.changes.append(Change(condition, question_id, before, after))

            cell = paths.cell_dir(root, question_id, condition)
            if attempts:
                cell.mkdir(parents=True, exist_ok=True)
                (cell / paths.RESULT_JSON).write_text(
                    json.dumps(result.as_dict(), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )

        # The scoring block is the record of which scorer produced these
        # numbers, so it has to move with them.
        meta["scoring"] = {
            "precision_digits": precision,
            "numeric_rel_tol": NUMERIC_REL_TOL,
        }
        CellResult(meta=meta, questions=questions).dump(path)
        report.conditions += 1

    return report


def _carry_over(stored: dict[str, Any]) -> QuestionResult:
    """A question left exactly as recorded, because it could not be re-scored."""
    return QuestionResult(
        id=stored["id"],
        tier=stored.get("tier"),
        tags=stored.get("tags") or [],
        attempts=[],
        reference_s=float((stored.get("timing") or {}).get("reference_s", 0.0)),
        skipped=True,
        error=stored.get("error") or "no recorded ground truth to re-score against",
    )
