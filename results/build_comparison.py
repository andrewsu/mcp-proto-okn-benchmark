"""Build the cross-model figures in this folder.

The harness renders one runs root at a time, so nothing in ``okn-benchmark``
can draw three models on one pair of axes. These are hand-built, and this
script is here so they can be rebuilt rather than only admired.

    uv run python results/build_comparison.py

Visual language is imported from :mod:`okn_benchmark.figure` rather than
re-chosen, so a comparison figure sits beside a per-root one without the reader
having to relearn anything: same palette, same log axes, same hollow-means-
same deadline convention, same columns.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from okn_benchmark.figure import (
    _OUTCOME_FILL,
    AXIS,
    INK,
    MUTED,
    RAMP,
    SURFACE,
    _deadlines,
    _domain,
    _grid,
    _heat,
    _median,
    _outcome,
    _queries,
    _ramp_legend,
    _server_s,
    _swatch_legend,
    deadline_label,
    is_timeout,
    outcome_labels,
)
from okn_benchmark.report import _display_key, load_conditions

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent

#: The three runs, in capability order, with the colour each keeps throughout.
MODELS = (
    ("Opus 5", "runs-opus-cross"),
    ("Sonnet 5", "runs-sonnet-cross"),
    ("Haiku 4.5", "runs-haiku-cross"),
)
#: Cross-model figures read one arm, not all three: pooling 27 marks into a
#: column would hide the model differences behind the ablation ones. The
#: fully-equipped arm is the baseline the other two are measured against.
ARM = "mcp-proto-okn-all-tools__kg-named"

#: Squares are 1000px wide worth of grid; the shared renderer owns the rest.
ARM_LABELS = {("tags", 0): "KG named", ("none", 0): "KG not named"}


def cells(root: Path) -> list[dict[str, Any]]:
    """A root's conditions, in the order every table and legend shows them."""
    return sorted(load_conditions(root), key=lambda c: _display_key(c.get("meta", {})))


def arm_label(meta: dict[str, Any]) -> str:
    """The condition, without the model name that bands it."""
    hint = "KG named" if meta.get("kg_hint") == "tags" else "KG not named"
    withheld = meta.get("disabled_tools") or []
    return hint + (f", \u2212{len(withheld)} tools" if withheld else "")


def cost_of(root: Path, qid: str, arm: str, index: int) -> float | None:
    """What one attempt cost, or ``None`` when it stalled before reporting."""
    path = root / f"{qid}_results" / arm / f"attempt-{index}" / "agent.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("total_cost_usd")
    except (OSError, ValueError):
        return None
    return float(value) if isinstance(value, int | float) and value > 0 else None


def rows_for(cell_of: Any) -> list[tuple[tuple[str, str], dict[str, list[Any]]]]:
    """Nine banded rows: three models, each with its three conditions."""
    rows = []
    for label, root in MODELS:
        for c in cells(ROOT / root):
            arm = str(c.get("_dir"))
            per: dict[str, list[Any]] = {}
            for q in c.get("questions") or []:
                qid = str(q.get("id") or "")
                if not qid:
                    continue
                name = f"{label} \u00b7 {arm_label(c['meta'])}"
                per[qid] = [
                    cell_of(a, qid, name, ROOT / root, arm, i + 1)
                    for i, a in enumerate(q.get("attempts") or [])
                ]
            rows.append(((label, arm_label(c["meta"])), per))
    return rows


def totals_for(get: Any, fmt: Any) -> list[str]:
    """One summed total per row, in the same order as :func:`rows_for` builds them.

    Marked with a leading >= when the row holds an attempt killed at the timeout:
    a killed attempt's server time stopped early and its cost was never reported,
    so either total understates, and it understates most in the arms that
    struggled most.
    """
    out = []
    for _, root in MODELS:
        for c in cells(ROOT / root):
            arm = str(c.get("_dir"))
            total, bounded = 0.0, False
            for q in c.get("questions") or []:
                for i, a in enumerate(q.get("attempts") or []):
                    v = get(a, str(q.get("id") or ""), ROOT / root, arm, i + 1)
                    if v is None or is_timeout(a):
                        bounded = True
                    if v is not None:
                        total += v
            out.append(("\u2265" if bounded else "") + fmt(total))
    return out


def exact_totals() -> list[str]:
    """Exact attempts per row.

    A tally, not a sum, so it carries no >= mark: a killed attempt is definitively
    not exact, which makes the count exact even where the summed quantities are
    only lower bounds.
    """
    out = []
    for _, root in MODELS:
        for c in cells(ROOT / root):
            att = [a for q in c.get("questions") or [] for a in q.get("attempts") or []]
            out.append(f"{sum(1 for a in att if _outcome(a) == 0)}/{len(att)}")
    return out


def every_value(get: Any) -> list[float]:
    """Every measured value across all three models.

    The ramp has to span all of them, or a square's shade would mean something
    different in each band and the figure would not be a comparison at all.
    """
    out = []
    for _, root in MODELS:
        for c in cells(ROOT / root):
            arm = str(c.get("_dir"))
            for q in c.get("questions") or []:
                for i, a in enumerate(q.get("attempts") or []):
                    v = get(a, str(q.get("id") or ""), ROOT / root, arm, i + 1)
                    if v is not None:
                        out.append(v)
    return out


def write(svg: str | None, name: str) -> None:
    """Write one figure, refusing rather than emitting an empty one."""
    if svg is None:
        raise SystemExit(f"nothing to plot for {name}")
    (HERE / name).write_text(svg, encoding="utf-8")
    print(f"  wrote results/{name}")


def main() -> None:
    """Build the four comparison figures."""
    # this figure spans three roots, so its label has to span every deadline
    # any of them used — 900s throughout except one Haiku attempt at 1800s
    all_deadlines = [s for _, root in MODELS for s in _deadlines(ROOT / root)]
    deadline = deadline_label(all_deadlines)
    states = outcome_labels(all_deadlines)
    # --- server time -------------------------------------------------------
    get_time = lambda a, qid, root, arm, i: _server_s(a)  # noqa: E731
    times = every_value(get_time)
    lo, hi = _domain(times)
    mid = _median(times)
    shade = _heat(lo, hi, mid)

    def time_cell(a, qid, name, root, arm, i):
        seconds = _server_s(a)
        if seconds is None:
            return (
                SURFACE,
                f' stroke="{AXIS}" stroke-width="1.2"',
                f"{name} · {qid} · not measured",
            )
        attrs = f' stroke="{INK}" stroke-width="1.6"' if is_timeout(a) else ""
        return (shade(seconds), attrs, f"{name} · {qid} · {seconds:.1f}s")

    write(
        _grid(
            rows_for(time_cell),
            legend=_ramp_legend(
                lo,
                hi,
                mid,
                lambda v: f"{v:g}s",
                deadline,
                (RAMP[-3], f' stroke="{INK}" stroke-width="1.6"'),
            ),
            totals=("total", totals_for(get_time, lambda v: f"{v:.0f}s")),
            title="Server Time per Attempt, by Model",
            desc="Heatmap of seconds spent inside the server, three models x three conditions.",
        ),
        "server-time-by-model.svg",
    )

    # --- cost --------------------------------------------------------------
    get_cost = lambda a, qid, root, arm, i: cost_of(root, qid, arm, i)  # noqa: E731
    costs = every_value(get_cost)
    lo, hi = _domain(costs)
    mid_cost = _median(costs)
    shade_cost = _heat(lo, hi, mid_cost)

    def cost_cell(a, qid, name, root, arm, i):
        usd = cost_of(root, qid, arm, i)
        if usd is None:
            return (
                SURFACE,
                f' stroke="{AXIS}" stroke-width="1.2"',
                f"{name} · {qid} · {deadline}, no cost reported",
            )
        return (shade_cost(usd), "", f"{name} · {qid} · ${usd:.3f}")

    write(
        _grid(
            rows_for(cost_cell),
            legend=_ramp_legend(
                lo,
                hi,
                mid_cost,
                lambda v: f"${v:.2f}",
                f"{deadline} — no cost reported",
                (SURFACE, f' stroke="{AXIS}" stroke-width="1.2"'),
            ),
            totals=("total", totals_for(get_cost, lambda v: f"${v:.2f}")),
            title="Cost per Attempt, by Model",
            desc="Heatmap of US dollars per attempt, three models x three conditions.",
        ),
        "cost-by-model.svg",
    )

    # --- queries -----------------------------------------------------------
    get_ran = lambda a, qid, root, arm, i: _queries(a)  # noqa: E731
    ran = every_value(get_ran)
    lo, hi = _domain(ran)
    mid_ran = _median(ran)
    shade_ran = _heat(lo, hi, mid_ran)

    def query_cell(a, qid, name, root, arm, i):
        """One square: how many queries this attempt ran."""
        count = _queries(a)
        if count is None:
            return (
                SURFACE,
                f' stroke="{AXIS}" stroke-width="1.2"',
                f"{name} · {qid} · ran no queries",
            )
        attrs = f' stroke="{INK}" stroke-width="1.6"' if is_timeout(a) else ""
        word = "query" if count == 1 else "queries"
        return (shade_ran(count), attrs, f"{name} · {qid} · {count:.0f} {word}")

    write(
        _grid(
            rows_for(query_cell),
            legend=_ramp_legend(
                lo,
                hi,
                mid_ran,
                lambda v: f"{v:g}",
                deadline,
                (RAMP[-3], f' stroke="{INK}" stroke-width="1.6"'),
                unit=" queries",
            ),
            totals=("total", totals_for(get_ran, lambda v: f"{v:.0f}")),
            title="Queries per Attempt, by Model",
            desc="Heatmap of queries run per attempt, three models x three conditions.",
        ),
        "queries-by-model.svg",
    )

    # --- accuracy ----------------------------------------------------------
    def outcome_cell(a, qid, name, root, arm, i):
        rung = _outcome(a)
        stroke = (
            f' stroke="{MUTED}" stroke-width="1.4"' if rung == len(states) - 1 else ""
        )
        return (_OUTCOME_FILL[rung], stroke, f"{name} · {qid} · {states[rung]}")

    write(
        _grid(
            rows_for(outcome_cell),
            legend=lambda x0: _swatch_legend(x0, states),
            totals=("exact", exact_totals()),
            title="Outcome per Attempt, by Model",
            desc="324 episodes: three models x three conditions x twelve questions.",
        ),
        "outcome-by-model.svg",
    )


if __name__ == "__main__":
    main()
