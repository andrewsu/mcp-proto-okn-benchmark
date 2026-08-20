"""The figure the generated markdown summary opens with.

Server time is otherwise only ever reported as a per-condition mean, and a mean
is the wrong summary for this quantity. Measured across every runs root in this
project the values span 0.69s to 1591s with three quarters below ~100s, and the
three attempts of a *single* cell routinely differ by a factor of three to five
— occasionally by two orders of magnitude. Averaging that away hides the one
thing a reader needs before quoting a timing number.

So the figure plots **every attempt** as its own mark, in one column per
question. Vertical scatter within a column *is* the run-to-run spread.

There is deliberately **no jitter or dodging**: every mark for a question sits
on that question's own x. On the real runs only 7-9% of the within-question
pairs land closer together than a mark's width, so spreading them sideways
bought almost nothing and cost the thing that matters — a column you can read
at a glance instead of decoding. Colour carries the condition; the surface ring
keeps the few genuine coincidences legible.

Decisions worth not relitigating:

- **Log scale.** A linear axis puts three quarters of the points in the bottom
  tenth of the panel. Minor ticks at 2x and 5x of each decade are drawn because
  a log axis with only decade lines invites a linear reading of the gaps.
- **Unmeasured attempts are dropped and counted, never clamped.** A mark on the
  axis floor reads as "very fast", which is the opposite of "not measured". The
  count is stated in a footnote instead.
- **Timed-out attempts are hollow.** Their server time counts only what they
  spent before the kill, not a
  finished measurement, and 25 of the 324 episodes recorded here are timeouts.
- **One light theme, explicit background.** The figure is referenced with
  ``<img>``. Inside an externally-referenced SVG, ``prefers-color-scheme``
  follows the *operating system*, not the host page's own theme toggle, so a
  theme-aware figure is right about half the time and jarring the rest. A
  predictable light figure with its own opaque background beats that.
- **No interaction layer.** An ``<img>`` runs no script and takes no hover, so
  the usual tooltip is replaced by a ``<title>`` per mark (which browsers show
  when the SVG is opened directly, and assistive tech reads), plus the tables in
  the markdown below, which are the table view.

The first three palette slots are the set validated for all-pairs CVD
separation; slot 3 sits below 3:1 against the surface, which the legend labels
in ink answer. Past three conditions the all-pairs gate no longer holds and
identity leans on the legend and the per-mark titles.

Written as hand-emitted SVG. This package depends on ``mcp`` and ``httpx`` and
nothing else, which is worth more than the convenience of a plotting library
used in exactly one place.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from . import paths
from .report import (
    _condition,
    _display_key,
    is_timeout,
    load_conditions,
    timeout_s,
)

#: question id -> condition index -> the attempts' (value, stalled) pairs.
Points = dict[str, dict[int, list[tuple[float, bool]]]]

#: Categorical slots, assigned by index and never cycled. A ninth condition
#: gets the neutral rather than a repeat: a repeated hue reads as the same
#: series, which is worse than no colour at all.
PALETTE = (
    "#2a78d6",  # blue
    "#eb6834",  # orange
    "#1baf7a",  # aqua
    "#eda100",  # yellow
    "#e87ba4",  # magenta
    "#008300",  # green
    "#4a3aa7",  # violet
    "#e34948",  # red
)
NEUTRAL = "#898781"

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
SECONDARY = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"

_W = 1000
_PAD_L = 66
_PAD_R = 18
_PLOT_H = 300

#: Approximate advance width of the monospace x-label face, in px per char.
_LABEL_PX = 6.3

_SANS = "system-ui, -apple-system, Segoe UI, sans-serif"
_MONO = "ui-monospace, Menlo, monospace"


def _server_s(attempt: dict[str, Any]) -> float | None:
    """Seconds inside the server under test, or ``None`` if not measured.

    Zero counts as not measured: a log axis has no zero, and an episode that
    reached the server always spends *some* time there.
    """
    for source, key in (
        (attempt.get("timing"), "server_s"),
        (attempt.get("metrics"), "server_time_s"),
    ):
        if isinstance(source, dict):
            value = source.get(key)
            if isinstance(value, int | float) and value > 0:
                return float(value)
    return None


def _axis_labels(ids: list[str]) -> list[str]:
    """Question ids with a shared trailing tier dropped.

    Every id in a tier ends the same way, so the suffix distinguishes nothing
    along the axis while eating horizontal room the long ids need. The tier is
    named in the figure's own surroundings — the report states it, and a figure
    lifted into a slide carries it in the title.

    Only stripped when *all* ids agree, so a mixed-tier root keeps the full ids
    rather than being silently flattened.

    >>> _axis_labels(["a_cross", "b_cross"])
    ['a', 'b']
    >>> _axis_labels(["a_cross", "b_hard"])
    ['a_cross', 'b_hard']
    """
    if len(ids) < 2 or any("_" not in i for i in ids):
        return list(ids)
    if len({i.rsplit("_", 1)[-1] for i in ids}) != 1:
        return list(ids)
    return [i.rsplit("_", 1)[0] for i in ids]


def _legend_labels(metas: list[dict[str, Any]]) -> list[str]:
    """Condition names, with a shared server prefix dropped.

    Every condition in a root usually names the same server, and *What was run*
    states it a few lines below. Repeating it across every legend entry crowds
    out the part that actually differs.
    """
    labels = [_condition(m) for m in metas]
    servers = {str(m.get("server", "-")) for m in metas}
    if len(servers) == 1:
        prefix = f"{servers.pop()}, "
        if all(label.startswith(prefix) for label in labels):
            return [label[len(prefix) :] for label in labels]
    return labels


def _ticks(lo: float, hi: float) -> tuple[list[float], list[float]]:
    """Labelled decade ticks and unlabelled 2x/5x minors within ``lo``..``hi``."""
    majors: list[float] = []
    minors: list[float] = []
    for exp in range(math.floor(math.log10(lo)), math.ceil(math.log10(hi)) + 1):
        decade = 10.0**exp
        if lo <= decade <= hi:
            majors.append(decade)
        for factor in (2.0, 5.0):
            value = decade * factor
            if lo <= value <= hi:
                minors.append(value)
    # Under three decades the decade lines alone leave too few labels to read a
    # value off — cost spans about one and a half — so the 2x/5x steps get
    # labelled too, giving the familiar 1-2-5 series.
    if len(majors) < 3:
        return sorted(majors + minors), []
    return majors, minors


def _domain(values: list[float]) -> tuple[float, float]:
    """Log-axis bounds, snapped out to a decade unless that wastes the panel."""
    lo_raw, hi_raw = min(values), max(values)
    low, high = math.log10(lo_raw), math.log10(hi_raw)
    bottom, top = math.floor(low), math.ceil(high)
    # Snapping to the enclosing decade keeps the ticks round, but snapping a
    # value that only just cleared one leaves most of a decade empty.
    lo = 10.0**bottom if low - bottom <= 0.35 else 10.0 ** (low - 0.08)
    hi = 10.0**top if top - high <= 0.35 else 10.0 ** (high + 0.08)
    # One distinct value that is an exact power of ten collapses both ends onto
    # it, and the scale then divides by a zero-width span. Give it a decade to
    # sit in the middle of instead.
    if hi <= lo:
        lo, hi = 10.0 ** (low - 0.5), 10.0 ** (low + 0.5)
    return lo, hi


#: How an attempt that ran out of time is named, everywhere. Built in one place
#: rather than written out per figure: these figures are read stacked in the same
#: document, and one concept under three names ("stalled", "timed out", "hit the
#: deadline") reads as three different things going wrong.
DEADLINE = "hit the agent timeout"


def deadline_label(deadlines: Iterable[float]) -> str:
    """Name the timeout, with its length, for the attempts that hit it.

    "Deadline" alone tells a reader a limit was reached but not what the limit
    was, which is the first thing they want to know. The number is therefore in
    the label — but taken from the data, since it is a run-time flag that has not
    been constant. Where a root holds more than one, all of them are named rather
    than picking one and quietly misdescribing the rest.

    >>> deadline_label([900.0, 900.0])
    'hit the 900s timeout'
    >>> deadline_label([900.0, 1800.0])
    'hit the agent timeout (900s or 1800s)'
    >>> deadline_label([])
    'hit the agent timeout'
    """
    seen = sorted(set(deadlines))
    if len(seen) == 1:
        return f"hit the {seen[0]:g}s timeout"
    if seen:
        return f"{DEADLINE} (" + " or ".join(f"{v:g}s" for v in seen) + ")"
    return DEADLINE


def _strip_plot(
    metas: list[dict[str, Any]],
    points: Points,
    *,
    title: str,
    y_label: str,
    tick: Callable[[float], str],
    value: Callable[[float], str],
    missing: str,
    unmeasured: int,
    deadline: str = DEADLINE,
) -> str | None:
    """One strip plot. The geometry is shared; the meaning is the caller's.

    Two figures are drawn from this — server seconds and dollars — and they are
    the same picture of the same 108 episodes. Sharing the renderer is what
    keeps their axes, colours, ordering and stall marking from drifting into a
    pair that cannot be read against each other.
    """
    if not points:
        return None

    ids = sorted(points)
    labels = _axis_labels(ids)
    # A key for a mark the figure never draws is worse than no key: the cost
    # figure plots no stalls at all, because a killed episode never reported one.
    any_stalled = any(
        st for per in points.values() for vs in per.values() for _, st in vs
    )
    every = [v for per in points.values() for vs in per.values() for v, _ in vs]
    lo, hi = _domain(every)
    majors, minors = _ticks(lo, hi)
    low, high = math.log10(lo), math.log10(hi)

    names = _legend_labels(metas)
    colours = [PALETTE[i] if i < len(PALETTE) else NEUTRAL for i in range(len(metas))]

    # The x labels are rotated, so they reach down and to the LEFT of their
    # band. Sized from the longest one rather than a fixed guess: at a fixed
    # left pad the first label runs off the canvas, which is how this was
    # caught. Two passes, because the band width the padding feeds into is
    # itself a function of the padding.
    reach = 0.707 * _LABEL_PX * max(len(t) for t in labels)
    pad_l = float(_PAD_L)
    for _ in range(2):
        band = (_W - pad_l - _PAD_R) / len(ids)
        pad_l = max(float(_PAD_L), reach - band / 2 + 10)
    band = (_W - pad_l - _PAD_R) / len(ids)
    pad_b = max(60.0, reach + 26)
    if unmeasured:
        pad_b += 18  # room for the footnote under the labels, not across them

    # Legend wraps rather than running off the edge; the top band grows with it.
    rows: list[list[int]] = [[]]
    used = 0.0
    for i, name in enumerate(names):
        width = 30 + 6.4 * len(name)
        if used + width > _W - pad_l - _PAD_R and rows[-1]:
            rows.append([])
            used = 0.0
        rows[-1].append(i)
        used += width
    pad_t = 34 + 20 * len(rows)
    height = pad_t + _PLOT_H + pad_b
    bottom = pad_t + _PLOT_H

    def x_of(index: int) -> float:
        return pad_l + band * (index + 0.5)

    def y_of(v: float) -> float:
        return bottom - _PLOT_H * (math.log10(v) - low) / (high - low)

    out: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_W} {height:.0f}" '
        f'width="{_W}" height="{height:.0f}" font-family={quoteattr(_SANS)} role="img">',
        f"<title>{escape(title)}</title>",
        "<desc>"
        + escape(
            f"{title}. Strip plot on a logarithmic scale: one mark per attempt, "
            f"in one column per question, {len(ids)} questions across "
            f"{len(metas)} conditions. Hollow marks are attempts that hit the "
            "agent deadline without submitting."
        )
        + "</desc>",
        f'<rect width="{_W}" height="{height:.0f}" fill="{SURFACE}"/>',
        f'<text x="{pad_l:.0f}" y="24" font-size="15" font-weight="600" '
        f'fill="{INK}">{escape(title)}</text>',
    ]

    for r, row in enumerate(rows):
        lx = pad_l
        ly = 44 + 20 * r
        for i in row:
            out.append(
                f'<circle cx="{lx + 4:.1f}" cy="{ly - 4:.1f}" r="4" fill="{colours[i]}"/>'
                f'<text x="{lx + 14:.1f}" y="{ly:.1f}" font-size="12" '
                f'fill="{SECONDARY}">{escape(names[i])}</text>'
            )
            lx += 30 + 6.4 * len(names[i])
        if r == len(rows) - 1 and any_stalled:
            out.append(
                f'<circle cx="{lx + 4:.1f}" cy="{ly - 4:.1f}" r="4" fill="{SURFACE}" '
                f'stroke="{MUTED}" stroke-width="1.6"/>'
                f'<text x="{lx + 14:.1f}" y="{ly:.1f}" font-size="12" fill="{MUTED}">'
                f"{escape(deadline)}</text>"
            )

    for v in minors:
        y = y_of(v)
        out.append(
            f'<line x1="{pad_l:.0f}" x2="{_W - _PAD_R}" y1="{y:.1f}" y2="{y:.1f}" '
            f'stroke="{GRID}" stroke-width="1" stroke-opacity="0.5"/>'
        )
    for v in majors:
        y = y_of(v)
        out.append(
            f'<line x1="{pad_l:.0f}" x2="{_W - _PAD_R}" y1="{y:.1f}" y2="{y:.1f}" '
            f'stroke="{GRID}" stroke-width="1"/>'
            f'<text x="{pad_l - 10:.0f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" '
            f'fill="{MUTED}" font-family={quoteattr(_MONO)}>{tick(v)}</text>'
        )
    out.append(
        f'<line x1="{pad_l:.0f}" x2="{_W - _PAD_R}" y1="{bottom:.1f}" y2="{bottom:.1f}" '
        f'stroke="{AXIS}" stroke-width="1"/>'
    )
    mid = pad_t + _PLOT_H / 2
    out.append(
        f'<text transform="rotate(-90 16 {mid:.1f})" x="16" y="{mid + 4:.1f}" '
        f'text-anchor="middle" font-size="11.5" fill="{SECONDARY}">'
        f"{escape(y_label)}</text>"
    )

    step = 1 if band >= 16 else 2
    for i, text in enumerate(labels):
        if i % step:
            continue
        x = x_of(i)
        out.append(
            f'<text x="{x:.1f}" y="{bottom + 14:.1f}" text-anchor="end" font-size="10.5" '
            f'fill="{MUTED}" font-family={quoteattr(_MONO)} '
            f'transform="rotate(-45 {x:.1f} {bottom + 14:.1f})">{escape(text)}</text>'
        )

    # Every mark for a question sits on that question's own x, with no sideways
    # nudging. Measured on the real runs, only 7-9% of the pairs within a
    # question land closer than a mark's width, so dodging them apart bought
    # very little and cost a lot: it turned a column into a smear that had to be
    # decoded before it could be read. Colour separates the conditions and the
    # surface ring separates whatever still coincides.
    for i, qid in enumerate(ids):
        cx = x_of(i)
        for ci, values in sorted(points[qid].items()):
            for datum, stalled in values:
                cy = y_of(datum)
                colour = colours[ci]
                shape = (
                    f'fill="{SURFACE}" stroke="{colour}" stroke-width="1.8"'
                    if stalled
                    else f'fill="{colour}" stroke="{SURFACE}" stroke-width="1"'
                )
                label = f"{names[ci]} · {qid} · {value(datum)}" + (
                    f" · {deadline}" if stalled else ""
                )
                out.append(
                    f'<circle class="mark" cx="{cx:.1f}" cy="{cy:.1f}" r="3" {shape}>'
                    f"<title>{escape(label)}</title></circle>"
                )

    if unmeasured:
        plural = "s" if unmeasured != 1 else ""
        out.append(
            f'<text x="{pad_l:.0f}" y="{height - 12:.0f}" font-size="11" fill="{MUTED}">'
            f"{escape(missing.format(n=unmeasured, s=plural))}</text>"
        )

    out.append("</svg>")
    return "\n".join(out) + "\n"


def _conditions(root: Path) -> list[dict[str, Any]]:
    """Conditions in display order, so both figures agree on colour and legend."""
    return sorted(load_conditions(root), key=lambda c: _display_key(c.get("meta", {})))


def server_time_svg(root: Path) -> str | None:
    """Per-attempt server time, or ``None`` if nothing to plot.

    Pure: reads the conditions index and returns markup. Nothing is written, so
    this stays safe to call against a frozen root.
    """
    loaded = _conditions(root)
    points: Points = {}
    unmeasured = 0
    for ci, cell in enumerate(loaded):
        for question in cell.get("questions") or []:
            qid = str(question.get("id") or "")
            if not qid:
                continue
            for attempt in question.get("attempts") or []:
                seconds = _server_s(attempt)
                if seconds is None:
                    unmeasured += 1
                    continue
                points.setdefault(qid, {}).setdefault(ci, []).append(
                    (seconds, is_timeout(attempt))
                )
    return _strip_plot(
        [c.get("meta", {}) for c in loaded],
        points,
        title="Server Time per Attempt",
        y_label="server seconds, log scale",
        tick=lambda v: f"{v:g}s",
        value=lambda v: f"{v:.1f}s",
        missing="{n} attempt{s} recorded no server time and are not plotted",
        deadline=deadline_label(_deadlines(root)),
        unmeasured=unmeasured,
    )


def _queries(attempt: dict[str, Any]) -> float | None:
    """How many queries the attempt ran, or ``None`` if it ran none.

    Zero is not a measurement to shade: a log ramp has no zero, and an episode
    that never reached the endpoint is a different thing from a cheap one. In
    practice every recorded attempt ran at least two.
    """
    metrics = attempt.get("metrics")
    if isinstance(metrics, dict):
        value = metrics.get("queries_run")
        if isinstance(value, int | float) and value > 0:
            return float(value)
    return None


def _cost_usd(root: Path, qid: str, condition: str, index: int) -> float | None:
    """What one attempt cost, from the agent host's own report.

    Read from ``agent.json`` rather than anything the harness computes: the
    price of a run is the agent's to report, not ours to infer from tokens.

    ``None`` when the file is absent, which in practice means exactly one
    thing — the episode was killed at the deadline before the host could write
    it. Every missing cost in this project is an attempt that hit the deadline.
    """
    path = paths.attempt_dir(root, qid, condition, index) / paths.AGENT_JSON
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    cost = payload.get("total_cost_usd") if isinstance(payload, dict) else None
    if isinstance(cost, int | float) and cost > 0:
        return float(cost)
    return None


def cost_svg(root: Path) -> str | None:
    """Per-attempt cost in USD, or ``None`` if nothing to plot.

    Unlike server time this is not in the conditions index, so it is gathered
    from each attempt directory. Pure: nothing is written.
    """
    loaded = _conditions(root)
    points: Points = {}
    unmeasured = 0
    for ci, cell in enumerate(loaded):
        condition = str(cell.get("_dir") or "")
        for question in cell.get("questions") or []:
            qid = str(question.get("id") or "")
            if not qid:
                continue
            for attempt in question.get("attempts") or []:
                index = int(attempt.get("index") or 0)
                cost = _cost_usd(root, qid, condition, index) if index else None
                if cost is None:
                    unmeasured += 1
                    continue
                points.setdefault(qid, {}).setdefault(ci, []).append(
                    (cost, is_timeout(attempt))
                )
    return _strip_plot(
        [c.get("meta", {}) for c in loaded],
        points,
        title="Cost per Attempt (USD)",
        y_label="US dollars, log scale",
        tick=lambda v: f"${v:g}",
        value=lambda v: f"${v:.3f}",
        missing=(
            "{n} stalled attempt{s} cost money but never reported it, so the "
            "totals here are a lower bound"
        ),
        deadline=deadline_label(_deadlines(root)),
        unmeasured=unmeasured,
    )


def queries_grid_svg(root: Path) -> str | None:
    """The grid, shaded by how many queries each attempt ran.

    Nothing writes this into a runs root any more: the figures live in
    ``results/``, built across all three models by ``build_comparison.py``, and a
    root holds data and tables only. Kept because it renders one root on its own,
    which is what a fourth model would need on the day it is added.

    The third effort heatmap, and the one that separates two ways of working
    hard: an arm can spend its time waiting on a few heavy queries or firing
    many light ones, and server seconds alone cannot tell those apart.

    Unlike cost, nothing is ever missing here — the call log is written as the
    episode runs, so an attempt killed at the timeout still reports what it got
    through. That count is what it ran before being stopped, not what it would
    have run, which is why such rows are still marked as understating.
    """
    every = [
        v
        for cell in _conditions(root)
        for q in cell.get("questions") or []
        for a in q.get("attempts") or []
        if (v := _queries(a)) is not None
    ]
    if not every:
        return None
    lo, hi = _domain(every)
    mid = _median(every)
    shade = _heat(lo, hi, mid)
    killed = _deadlines(root)

    def cell(attempt: dict[str, Any], qid: str, name: str) -> Cell:
        ran = _queries(attempt)
        if ran is None:
            return (
                SURFACE,
                f' stroke="{AXIS}" stroke-width="1.2"',
                f"{name} · {qid} · ran no queries",
            )
        stopped = timeout_s(attempt)
        attrs = f' stroke="{INK}" stroke-width="1.6"' if stopped is not None else ""
        label = f"{name} · {qid} · {ran:.0f} {'query' if ran == 1 else 'queries'}"
        if stopped is not None:
            label += f" · {deadline_label([stopped])}"
        return (shade(ran), attrs, label)

    return _grid(
        _rows_from(root, cell),
        legend=_ramp_legend(
            lo,
            hi,
            mid,
            lambda v: f"{v:g}",
            deadline_label(killed),
            (RAMP[-3], f' stroke="{INK}" stroke-width="1.6"') if killed else None,
            unit=" queries",
        ),
        totals=(
            "total",
            _row_totals(root, lambda a, q, c: _queries(a), lambda v: f"{v:.0f}"),
        ),
        title="Queries per Attempt, by Condition",
        desc=(
            "A heatmap of questions across conditions, one square per attempt, "
            "shaded by how many queries the attempt ran."
        ),
    )


#: What one attempt produced, worst last. Ordered, because the states are a
#: ladder: right rows in the right order, right rows in the wrong order, wrong
#: rows, and no answer at all. The last rung's wording is completed per root by
#: :func:`outcome_labels`, which fills in the deadline that was actually used.
OUTCOMES = (
    "right rows and order",
    "right rows, wrong order",
    "wrong rows",
    f"{DEADLINE}, no answer",
)


def outcome_labels(deadlines: Iterable[float]) -> tuple[str, ...]:
    """:data:`OUTCOMES` with the timeout rung named for this root's deadline."""
    return (*OUTCOMES[:-1], f"{deadline_label(deadlines)}, no answer")


#: A one-hue ramp down to neutral rather than four identities — these are
#: degrees of the same thing, not four unrelated categories. The last is drawn
#: hollow, matching the other figures where hollow means "never answered".
_OUTCOME_FILL = ("#2a78d6", "#9ec5f4", "#c3c2b7", SURFACE)


def _outcome(attempt: dict[str, Any]) -> int:
    """Which rung of :data:`OUTCOMES` this attempt landed on.

    ``ordered_exact`` is checked before ``exact`` because it is the stricter
    claim: across this project the two differ on 3 attempts out of 324, and
    collapsing them would throw away the only thing that distinguishes a
    perfect answer from one that got the rows right and the sort wrong.
    """
    if is_timeout(attempt):
        return 3
    if attempt.get("ordered_exact"):
        return 0
    if attempt.get("exact"):
        return 1
    return 2


#: A diverging ramp, cool to warm, centred on a near-neutral. Diverging rather
#: than one hue because thirteen steps of a single hue are not reliably tellable
#: apart — perception tops out around six — and because the question a reader
#: brings to these grids is "which cells are unusual", not "rank every cell".
#:
#: Diverging means the midpoint has to *mean* something, so it is anchored on the
#: corpus median and the legend says so in words. Blue is faster or cheaper than
#: typical, red slower or dearer. Warm against cool: the poles have to read as
#: opposite, which two cool hues never would.
RAMP = (
    "#184f95",
    "#256abf",
    "#3987e5",
    "#86b6ef",
    "#cde2fb",
    "#f0efec",
    "#fadbd9",
    "#f2a9a6",
    "#e87a76",
    "#d64b47",
    "#9e2b28",
)

#: fill, extra SVG attributes, and the hover title, for one square.
Cell = tuple[str, str, str]


def _grid(
    rows: list[tuple[tuple[str, str], dict[str, list[Cell]]]],
    *,
    legend: Callable[[float], tuple[list[str], float]],
    desc: str,
    title: str,
    totals: tuple[str, list[str]] | None = None,
) -> str | None:
    """The shared grid: one square per attempt, questions across, rows down.

    Both grid figures are the same picture of the same episodes with a different
    quantity in the squares, so the geometry, banding and label treatment live
    here once. Only the fill of a square and the shape of the key differ.

    ``title`` is drawn at the top and doubles as the SVG's accessible name, so
    the two can never disagree. It names what the rows vary — "by condition" for
    a single model's arms, "by model" where three models are stacked — because a
    figure lifted out of its README arrives with no caption to say.

    ``totals`` is ``(heading, one string per row)``, drawn as a right-hand column.
    The squares say where an arm spent its time, money or accuracy but not how
    much, so without it the rows cannot be ranked without leaving the figure. The
    heading is required rather than assumed, because the three figures total three
    different quantities and a bare column of numbers would not say which.
    """
    if not rows:
        return None
    ids = sorted({q for _, per in rows for q in per})
    if not ids:
        return None
    labels = _axis_labels(ids)

    model_w = 6.9 * max(len(m) for (m, _), _ in rows)
    cond_w = 6.4 * max(len(c) for (_, c), _ in rows)
    banded = any(m for (m, _), _ in rows)
    pad_l = 22 + (model_w + 16 if banded else 0) + cond_w + 12
    reach = 0.707 * _LABEL_PX * max(len(t) for t in labels)

    legend_svg, legend_h = legend(pad_l + 5)
    head_h = 30.0
    pad_t = 10 + legend_h + head_h
    # the total column eats into the grid rather than widening the canvas: these
    # figures are embedded at a fixed width, and a wider one would simply scale down
    total_w = (
        _LABEL_PX * max(len(t) for t in (totals[1] + [totals[0]])) + 14
        if totals
        else 0.0
    )
    pad_r = _PAD_R + total_w
    group = (_W - pad_l - pad_r) / len(ids)
    side = min(16.0, (group - 10 - 6) / 3)
    row_h = side + 7
    band_gap = 22.0
    bands = len({m for (m, _), _ in rows})
    extra = (bands - 1) * band_gap if banded else 0.0
    if totals:
        pad_t += 14  # a heading row above the first total, before height is taken
    height = pad_t + len(rows) * row_h + extra + reach + 26

    out: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_W} {height:.0f}" '
        f'width="{_W}" height="{height:.0f}" font-family={quoteattr(_SANS)} role="img">',
        f"<title>{escape(title)}</title>",
        f"<desc>{escape(desc)}</desc>",
        f'<rect width="{_W}" height="{height:.0f}" fill="{SURFACE}"/>',
        f'<text x="22" y="22" font-size="15" font-weight="600" fill="{INK}">'
        f"{escape(title)}</text>",
        # the legend places itself from y=0, so the heading band is a translate
        # rather than an offset threaded through every tick and swatch
        f'<g transform="translate(0 {head_h:.0f})">',
        *legend_svg,
        "</g>",
    ]

    if totals:
        out.append(
            f'<text x="{_W - _PAD_R:.1f}" y="{pad_t - 6:.1f}" text-anchor="end" '
            f'font-size="10.5" fill="{MUTED}" font-family={quoteattr(_MONO)}>'
            f"{escape(totals[0])}</text>"
        )

    seen: list[str] = []
    for ri, ((model, cond), per) in enumerate(rows):
        if model not in seen:
            seen.append(model)
        y = pad_t + ri * row_h + (len(seen) - 1) * band_gap * (1 if banded else 0)
        if banded and ri and rows[ri - 1][0][0] != model:
            o = y - band_gap / 2
            out.append(
                f'<line x1="22" x2="{_W - _PAD_R}" y1="{o:.1f}" y2="{o:.1f}" '
                f'stroke="{GRID}" stroke-width="1"/>'
            )
        if banded and (ri == 0 or rows[ri - 1][0][0] != model):
            out.append(
                f'<text x="{22 + model_w:.1f}" y="{y + row_h + side * 0.4:.1f}" '
                f'text-anchor="end" font-size="12.5" font-weight="600" fill="{INK}">'
                f"{escape(model)}</text>"
            )
        out.append(
            f'<text x="{pad_l - 12:.1f}" y="{y + side * 0.75:.1f}" text-anchor="end" '
            f'font-size="11" fill="{SECONDARY}">{escape(cond)}</text>'
        )
        if totals:
            out.append(
                f'<text x="{_W - _PAD_R:.1f}" y="{y + side * 0.75:.1f}" '
                f'text-anchor="end" font-size="11" fill="{SECONDARY}" '
                f"font-family={quoteattr(_MONO)}>{escape(totals[1][ri])}</text>"
            )
        for qi, qid in enumerate(ids):
            x0 = pad_l + group * qi + 5
            for ai, (fill, attrs, label) in enumerate(per.get(qid, [])):
                out.append(
                    f'<rect class="cell" x="{x0 + ai * (side + 3):.1f}" y="{y:.1f}" '
                    f'width="{side:.1f}" height="{side:.1f}" rx="2" fill="{fill}"'
                    f"{attrs}><title>{escape(label)}</title></rect>"
                )

    base = pad_t + len(rows) * row_h + extra + 12
    for qi, text in enumerate(labels):
        x = pad_l + group * (qi + 0.5)
        out.append(
            f'<text x="{x:.1f}" y="{base:.1f}" text-anchor="end" font-size="10.5" '
            f'fill="{MUTED}" font-family={quoteattr(_MONO)} '
            f'transform="rotate(-45 {x:.1f} {base:.1f})">{escape(text)}</text>'
        )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _swatch_legend(
    x0: float, states: tuple[str, ...] = OUTCOMES
) -> tuple[list[str], float]:
    """The discrete outcome states, on one row where they fit.

    Wrapping is measured rather than assumed. The old rule broke after the second
    swatch unconditionally, which split legends that had room to spare — and the
    states are a ladder, so a break in the middle of it reads as two groups.
    """
    step = [30 + 6.4 * len(s) for s in states]
    width = sum(step[:-1]) + 16 + 6.4 * len(states[-1])
    single = x0 + width <= _W - _PAD_R

    out: list[str] = []
    lx, ly = x0, 20.0
    for i, state in enumerate(states):
        # keyed on the fill, not the position: the timeout rung is the hollow one,
        # and a root without timeouts has no fourth state for a positional test to
        # find — it would put the outline on "wrong rows" instead
        stroke = (
            f' stroke="{MUTED}" stroke-width="1.4"'
            if _OUTCOME_FILL[i] == SURFACE
            else ""
        )
        out.append(
            f'<rect x="{lx:.1f}" y="{ly - 9:.1f}" width="10" height="10" rx="2" '
            f'fill="{_OUTCOME_FILL[i]}"{stroke}/>'
            f'<text x="{lx + 16:.1f}" y="{ly:.1f}" font-size="12" fill="{SECONDARY}">'
            f"{escape(state)}</text>"
        )
        lx += step[i]
        if i == 1 and not single:
            lx, ly = x0, ly + 20
    return out, 30.0 if single else 50.0


def _deadlines(root: Path) -> list[float]:
    """Every deadline that actually killed an attempt in this root."""
    return [
        seconds
        for cell in _conditions(root)
        for q in cell.get("questions") or []
        for a in q.get("attempts") or []
        if (seconds := timeout_s(a)) is not None
    ]


def _rows_from(
    root: Path, value: Any
) -> list[tuple[tuple[str, str], dict[str, list[Cell]]]]:
    """One row per condition, each square built by ``value(attempt)``."""
    rows: list[tuple[tuple[str, str], dict[str, list[Cell]]]] = []
    for cell in _conditions(root):
        meta = cell.get("meta", {})
        name = _legend_labels([meta])[0]
        per: dict[str, list[Cell]] = {}
        for q in cell.get("questions") or []:
            qid = str(q.get("id") or "")
            if not qid:
                continue
            per[qid] = [value(a, qid, name) for a in q.get("attempts") or []]
        rows.append((("", name), per))
    return rows


def outcome_svg(root: Path) -> str | None:
    """A grid of every attempt's outcome, or ``None`` if there is nothing to show.

    Not a strip plot: the value here is categorical, so there is no scale to put
    it on. One square per attempt, grouped by question and stacked by condition,
    which fits all 108 episodes in a block small enough to take in at once.
    """
    deadlines = _deadlines(root)
    # the first three rungs are a ladder worth showing whole; the fourth is an
    # event, and is only named when it occurred
    states = outcome_labels(deadlines) if deadlines else OUTCOMES[:-1]

    def cell(attempt: dict[str, Any], qid: str, name: str) -> Cell:
        rung = _outcome(attempt)
        stroke = (
            f' stroke="{MUTED}" stroke-width="1.4"'
            if _OUTCOME_FILL[rung] == SURFACE
            else ""
        )
        # a square names the deadline it actually hit, not the root's summary of
        # them, so a mixed root stays exact at the level of one attempt
        seconds = timeout_s(attempt)
        label = (
            f"{deadline_label([seconds])}, no answer"
            if seconds is not None
            else states[rung]
        )
        return (_OUTCOME_FILL[rung], stroke, f"{name} · {qid} · {label}")

    exact: list[str] = []
    for c in _conditions(root):
        attempts = [
            a for q in c.get("questions") or [] for a in q.get("attempts") or []
        ]
        exact.append(f"{sum(1 for a in attempts if _outcome(a) == 0)}/{len(attempts)}")

    return _grid(
        _rows_from(root, cell),
        totals=("exact", exact),
        legend=lambda x0: _swatch_legend(x0, states),
        title="Outcome per Attempt, by Condition",
        desc=(
            "A grid of questions across conditions, one square per attempt, shaded "
            "by whether it reproduced the answer key's rows and their order."
        ),
    )


def _median(values: list[float]) -> float:
    """The middle value, which is where the ramp's neutral is pinned."""
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _heat(lo: float, hi: float, mid: float) -> Callable[[float], str]:
    """A shader mapping a value onto :data:`RAMP`, log-symmetric about ``mid``.

    Log for the same reason every axis here is — these quantities span two to
    three orders of magnitude. Symmetric about the median so the neutral lands
    on it exactly, and each arm is scaled by whichever side reaches further, so
    a value's distance from typical is comparable in both directions.
    """
    centre = math.log10(mid)
    span = max(centre - math.log10(lo), math.log10(hi) - centre) or 1.0

    def shade(value: float) -> str:
        t = max(-1.0, min(1.0, (math.log10(value) - centre) / span))
        return RAMP[round((t + 1) / 2 * (len(RAMP) - 1))]

    return shade


def _tidy(value: float) -> float:
    """Round to three significant figures, so a median reads 34.2 not 34.174."""
    if value <= 0:
        return value
    digits = 2 - math.floor(math.log10(abs(value)))
    return round(value, max(0, digits))


def _ramp_legend(
    lo: float,
    hi: float,
    mid: float,
    fmt: Callable[[float], str],
    note: str,
    key: tuple[str, str] | None,
    unit: str = "",
) -> Callable[[float], tuple[list[str], float]]:
    """A diverging bar labelled at both ends and, crucially, at the middle.

    A diverging ramp whose midpoint is not stated is a trap: the reader assumes
    it means zero, or nothing, when here it means the median. So the centre tick
    says ``median`` in words and gives the value.

    The median sits on its own row under the two ends rather than between them.
    Inline, it collides whenever the median lands near either end — ``$0.32``
    and ``$1.00`` printed as ``$0.32$1.00`` — and which figures collide depends
    on the data, so an inline layout would be legible in some roots and not in
    others. A hairline drops from the bar to the label to say where it points.
    """
    centre = math.log10(mid)
    span = max(centre - math.log10(lo), math.log10(hi) - centre) or 1.0
    width = 20.0

    def at(value: float) -> float:
        t = max(-1.0, min(1.0, (math.log10(value) - centre) / span))
        return (t + 1) / 2 * len(RAMP) * width

    def legend(x0: float) -> tuple[list[str], float]:
        out: list[str] = []
        for i, step in enumerate(RAMP):
            out.append(
                f'<rect x="{x0 + i * width:.1f}" y="10" width="{width:.1f}" '
                f'height="10" fill="{step}"/>'
            )
        for value, anchor in ((lo, "start"), (hi, "end")):
            out.append(
                f'<text x="{x0 + at(value):.1f}" y="34" text-anchor="{anchor}" '
                f'font-size="10.5" fill="{MUTED}" font-family={quoteattr(_MONO)}>'
                f"{escape(fmt(_tidy(value)))}</text>"
            )
        centre_x = x0 + at(mid)
        out.append(
            f'<line x1="{centre_x:.1f}" y1="20" x2="{centre_x:.1f}" y2="38" '
            f'stroke="{AXIS}" stroke-width="1"/>'
            f'<text x="{centre_x:.1f}" y="50" text-anchor="middle" font-size="10.5" '
            f'fill="{MUTED}" font-family={quoteattr(_MONO)}>'
            f"{escape('median ' + fmt(_tidy(mid)) + unit)}</text>"
        )
        # no key when nothing in this root hit the timeout: a legend entry for a
        # thing that never happened reads as a thing the reader failed to spot
        if key is not None:
            bar = x0 + len(RAMP) * width + 26
            out.append(
                f'<rect x="{bar:.1f}" y="10" width="10" height="10" rx="2" '
                f'fill="{key[0]}"{key[1]}/>'
                f'<text x="{bar + 16:.1f}" y="19" font-size="12" fill="{SECONDARY}">'
                f"{escape(note)}</text>"
            )
        return out, 62.0

    return legend


def _row_totals(
    root: Path,
    value: Callable[[dict[str, Any], str, str], float | None],
    fmt: Callable[[float], str],
) -> list[str]:
    """One summed total per condition, in the order :func:`_rows_from` builds rows.

    A total is marked ``≥`` when the row holds an attempt that was killed at the
    timeout. Both quantities understate there and for the same reason: a killed
    attempt's server time is whatever accrued before the kill, and its cost was
    never reported at all. Presenting either as a settled figure would overstate
    how cheap or how quick the arm was, in exactly the arms that struggled most.
    """
    out: list[str] = []
    for cell in _conditions(root):
        condition = str(cell.get("_dir") or "")
        total, bounded = 0.0, False
        for q in cell.get("questions") or []:
            qid = str(q.get("id") or "")
            for a in q.get("attempts") or []:
                seen = value(a, qid, condition)
                if seen is None or is_timeout(a):
                    bounded = True
                if seen is not None:
                    total += seen
        out.append(("\u2265" if bounded else "") + fmt(total))
    return out


def server_time_grid_svg(root: Path) -> str | None:
    """The grid, shaded by how long each attempt spent inside the server.

    A heatmap rather than a strip plot because the question it answers is
    different: not "how are the times distributed" but "where in the corpus does
    the server time actually go".
    """
    every = [
        v
        for cell in _conditions(root)
        for q in cell.get("questions") or []
        for a in q.get("attempts") or []
        if (v := _server_s(a)) is not None
    ]
    if not every:
        return None
    lo, hi = _domain(every)
    mid = _median(every)
    shade = _heat(lo, hi, mid)
    killed = _deadlines(root)

    def cell(attempt: dict[str, Any], qid: str, name: str) -> Cell:
        seconds = _server_s(attempt)
        if seconds is None:
            return (
                SURFACE,
                f' stroke="{AXIS}" stroke-width="1.2"',
                f"{name} · {qid} · not measured",
            )
        killed = timeout_s(attempt)
        attrs = f' stroke="{INK}" stroke-width="1.6"' if killed is not None else ""
        label = f"{name} · {qid} · {seconds:.1f}s" + (
            f" · {deadline_label([killed])}" if killed is not None else ""
        )
        return (shade(seconds), attrs, label)

    return _grid(
        _rows_from(root, cell),
        legend=_ramp_legend(
            lo,
            hi,
            mid,
            lambda v: f"{v:g}s",
            deadline_label(killed),
            # the key has to look like the cell it describes: a shaded square
            # wearing the heavy outline, not the ramp's neutral, which would be
            # indistinguishable from an unmeasured one
            (RAMP[-3], f' stroke="{INK}" stroke-width="1.6"') if killed else None,
        ),
        title="Server Time per Attempt, by Condition",
        desc=(
            "A heatmap of questions across conditions, one square per attempt, "
            "shaded on a logarithmic ramp by seconds spent inside the server."
        ),
        totals=(
            "total",
            _row_totals(root, lambda a, q, c: _server_s(a), lambda v: f"{v:.0f}s"),
        ),
    )


def cost_grid_svg(root: Path) -> str | None:
    """The grid, shaded by what each attempt cost.

    An attempt that hit the deadline is killed before the agent host writes its report, so it
    has no cost to shade. Those squares are left blank and keyed as such rather
    than shaded at the light end, which would read as "cheap" when it means
    "unknown, and certainly not free".
    """
    priced: dict[tuple[str, str, int], float] = {}
    for cell_data in _conditions(root):
        condition = str(cell_data.get("_dir") or "")
        for q in cell_data.get("questions") or []:
            qid = str(q.get("id") or "")
            for a in q.get("attempts") or []:
                index = int(a.get("index") or 0)
                usd = _cost_usd(root, qid, condition, index) if qid and index else None
                if usd is not None:
                    priced[(condition, qid, index)] = usd
    if not priced:
        return None
    lo, hi = _domain(list(priced.values()))
    mid = _median(list(priced.values()))
    shade = _heat(lo, hi, mid)
    killed = _deadlines(root)
    note = deadline_label(killed)

    def rows() -> list[tuple[tuple[str, str], dict[str, list[Cell]]]]:
        built: list[tuple[tuple[str, str], dict[str, list[Cell]]]] = []
        for cell_data in _conditions(root):
            condition = str(cell_data.get("_dir") or "")
            name = _legend_labels([cell_data.get("meta", {})])[0]
            per: dict[str, list[Cell]] = {}
            for q in cell_data.get("questions") or []:
                qid = str(q.get("id") or "")
                if not qid:
                    continue
                squares: list[Cell] = []
                for a in q.get("attempts") or []:
                    usd = priced.get((condition, qid, int(a.get("index") or 0)))
                    if usd is None:
                        squares.append(
                            (
                                SURFACE,
                                f' stroke="{AXIS}" stroke-width="1.2"',
                                f"{name} · {qid} · {note}, no cost reported",
                            )
                        )
                    else:
                        squares.append((shade(usd), "", f"{name} · {qid} · ${usd:.3f}"))
                per[qid] = squares
            built.append((("", name), per))
        return built

    return _grid(
        rows(),
        legend=_ramp_legend(
            lo,
            hi,
            mid,
            lambda v: f"${v:.2f}",
            f"{note} — no cost reported",
            (SURFACE, f' stroke="{AXIS}" stroke-width="1.2"') if killed else None,
        ),
        totals=(
            "total",
            _row_totals(
                root,
                lambda a, q, c: _cost_usd(root, q, c, int(a.get("index") or 0)),
                lambda v: f"${v:.2f}",
            ),
        ),
        title="Cost per Attempt, by Condition",
        desc=(
            "A heatmap of questions across conditions, one square per attempt, "
            "shaded blue below the median cost and red above it."
        ),
    )
