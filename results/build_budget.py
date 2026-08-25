"""Re-read the recorded episodes under a resource budget.

    uv run python results/build_budget.py

The study ran with no ceiling but the 900s agent timeout, so the ablations
land in SUMMARY.md as efficiency costs rather than accuracy ones. Under a
budget they are the same thing, and asking that question needs no new
episodes: what each attempt consumed is already recorded, so a budget can be
applied to the finished runs. An episode counts only if it was correct *and*
stayed within the budget.

This script writes the tables in "Capability under a resource budget" to
stdout as markdown, so they can be regenerated rather than only trusted.
Nothing here re-runs an agent or touches an endpoint.

One thing the analysis does not have to qualify: it reads the resource use of
*correct* episodes only, and an episode killed at the timeout produced no
answer, so it is a failure at every budget and never enters a numerator. The
``>=`` that marks a lower bound in SUMMARY.md's totals has no counterpart
here -- verified by ``_check``, which fails loudly rather than quietly
reporting a bound as a number.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: The three runs, in capability order -- the order every table in SUMMARY.md
#: uses, so a reader meets them the same way each time.
MODELS = (("Opus 5", "opus"), ("Sonnet 5", "sonnet"), ("Haiku 4.5", "haiku"))

#: The three arms, equipped first because it is the baseline the other two are
#: measured against.
ARMS = (("all tools · KG named", "named"),
        ("all tools · KG not named", "unnamed"),
        ("−6 tools · KG named", "ablated"))

#: Budgets to tabulate. Chosen to bracket each arm's median attempt rather than
#: to flatter a conclusion: the point of showing a range is that no single
#: budget is privileged, and a reader who wants a different one can see the
#: shape of the curve on either side of it.
SERVER_CAPS = (10.0, 20.0, 40.0, 80.0)
COST_CAPS = (0.25, 0.50, 1.00, 1.50)

#: Fraction of the equipped arm's uncapped score that the inverted table asks
#: every arm to reach. Half is low enough that all nine arms can get there --
#: at 3/4 the two weakest arms never do, and a table of "never" says less than
#: a ratio does.
TARGET = 0.5


class Episode:
    """One attempt: whether it was right, and what it spent getting there."""

    def __init__(self, ok: bool, server_s: float, cost: float | None) -> None:
        self.ok = ok
        self.server_s = server_s
        self.cost = cost


def _arm(row: dict[str, str]) -> str:
    if "no-6-tools" in row["condition"]:
        return "ablated"
    return "named" if row["kg_hint"] == "tags" else "unnamed"


def load(slug: str) -> dict[str, list[Episode]]:
    """Every episode of one runs root, grouped by arm.

    Cost comes from the per-attempt ``agent.json`` rather than ``summary.csv``,
    which does not carry it. A missing file means the agent host never exited
    cleanly, so the price was never reported -- ``None``, not zero.
    """
    root = ROOT / f"runs-{slug}-cross"
    out: dict[str, list[Episode]] = {"named": [], "unnamed": [], "ablated": []}
    with (root / "summary.csv").open() as fh:
        for row in csv.DictReader(fh):
            agent = (
                root
                / f"{row['question']}_results"
                / row["condition"]
                / f"attempt-{row['attempt']}"
                / "agent.json"
            )
            cost = None
            if agent.exists():
                cost = json.loads(agent.read_text()).get("total_cost_usd")
            out[_arm(row)].append(
                Episode(
                    ok=row["ordered"].strip().lower() in ("true", "1"),
                    server_s=float(row["server_s"]),
                    cost=cost,
                )
            )
    return out


def _check(runs: dict[str, dict[str, list[Episode]]]) -> None:
    """Refuse to report if any correct episode has an incomplete record.

    The whole claim that these numbers are not lower bounds rests on this, and
    a silent hole would look exactly like a real result.
    """
    for slug, arms in runs.items():
        for arm, eps in arms.items():
            missing = [e for e in eps if e.ok and e.cost is None]
            if missing:
                raise SystemExit(
                    f"{slug}/{arm}: {len(missing)} correct episode(s) have no "
                    "recorded cost, so a cost budget cannot be applied to them"
                )


def within(eps: list[Episode], attr: str, cap: float) -> int:
    """Episodes that were correct *and* stayed inside ``cap``."""
    return sum(1 for e in eps if e.ok and getattr(e, attr) is not None
               and getattr(e, attr) <= cap)


def budget_for(eps: list[Episode], attr: str, target: int) -> float | None:
    """The smallest budget at which ``target`` episodes still count.

    That is the ``target``-th cheapest correct episode: anything less excludes
    it. ``None`` when the arm never reaches the target at any budget, which is
    a different statement from "needs a large one".
    """
    spent = sorted(getattr(e, attr) for e in eps if e.ok and getattr(e, attr) is not None)
    return spent[target - 1] if len(spent) >= target else None


def _table(runs, attr, caps, fmt, head) -> str:
    lines = [f"| Model | Condition | {' | '.join(head)} | no cap |",
             "|---|---|" + "---|" * (len(caps) + 1)]
    for name, slug in MODELS:
        for i, (arm_label, arm) in enumerate(ARMS):
            eps = runs[slug][arm]
            cells = [str(within(eps, attr, c)) for c in caps]
            cells.append(str(sum(1 for e in eps if e.ok)))
            model = f"**{name}**" if i == 0 else ""
            lines.append(f"| {model} | {arm_label} | {' | '.join(cells)} |")
    return "\n".join(lines)


def _inverted(runs) -> str:
    lines = ["| Model | Target | Condition | Server budget | vs equipped | "
             "Cost budget | vs equipped |",
             "|---|---|---|---|---|---|---|"]
    for name, slug in MODELS:
        base = sum(1 for e in runs[slug]["named"] if e.ok)
        target = math.ceil(TARGET * base)
        ref_s = budget_for(runs[slug]["named"], "server_s", target)
        ref_c = budget_for(runs[slug]["named"], "cost", target)
        for i, (arm_label, arm) in enumerate(ARMS):
            eps = runs[slug][arm]
            s = budget_for(eps, "server_s", target)
            c = budget_for(eps, "cost", target)
            cells = [
                f"{s:.1f}s" if s else "never",
                f"{s / ref_s:.1f}×" if s and ref_s else "—",
                f"${c:.2f}" if c else "never",
                f"{c / ref_c:.1f}×" if c and ref_c else "—",
            ]
            model = f"**{name}**" if i == 0 else ""
            tgt = f"{target}/36" if i == 0 else ""
            lines.append(f"| {model} | {tgt} | {arm_label} | {' | '.join(cells)} |")
    return "\n".join(lines)


def main() -> None:
    runs = {slug: load(slug) for _, slug in MODELS}
    _check(runs)

    print("### Under a server-time budget\n")
    print(_table(runs, "server_s", SERVER_CAPS, "{:.0f}s",
                 [f"≤{c:.0f}s" for c in SERVER_CAPS]))
    print("\n### Under a cost budget\n")
    print(_table(runs, "cost", COST_CAPS, "${:.2f}",
                 [f"≤${c:.2f}" for c in COST_CAPS]))
    print(f"\n### Budget needed to reach {TARGET:.0%} of the equipped arm's "
          "uncapped score\n")
    print(_inverted(runs))


if __name__ == "__main__":
    main()
