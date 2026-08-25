# Cross-model figures

Four figures putting all three models on one pair of axes, plus the script that builds them.
The study is written up in [`SUMMARY.md`](SUMMARY.md), which reads these four figures in order;
the per-question detail behind them is in [`QUESTIONS.md`](QUESTIONS.md). Both also exist as
self-contained HTML — [`SUMMARY.html`](SUMMARY.html) and [`QUESTIONS.html`](QUESTIONS.html), with
the figures embedded and nothing to resolve — rebuilt by `uv run python results/build_html.py`.

| Figure | Shows |
|---|---|
| [`outcome-by-model.svg`](outcome-by-model.svg) | what each attempt produced — right rows and order, right rows in the wrong order, wrong rows, or nothing |
| [`server-time-by-model.svg`](server-time-by-model.svg) | seconds each attempt spent inside the server under test |
| [`queries-by-model.svg`](queries-by-model.svg) | how many queries each attempt ran |
| [`cost-by-model.svg`](cost-by-model.svg) | what each attempt cost, in US dollars |

## How to read them

All four share one layout, so any two can be compared square for square.

**Rows** are the nine arms — three models, each banded into its three conditions, in the order
`KG named`, `KG not named`, `KG named −6 tools`. The fully-equipped arm leads because it is the
baseline the other two are measured against.

**Columns** are the twelve questions, three squares each: one per attempt, left to right.

**Shading** on the three quantitative figures is logarithmic and *diverging about the median
attempt*: blue is below typical, red above. The neutral midpoint is the median of the whole
figure and the legend states its value. This encodes deviation rather than raw magnitude, which
is what makes an outlier visible in a grid of 324 squares; the ramp's two ends still carry their
absolute values.

**A heavy outline** marks an attempt killed at the 900s agent timeout. On `outcome-by-model` such
an attempt is drawn hollow instead — it produced no answer, so there is no outcome to colour. On
`cost-by-model` it is blank: the agent host writes `agent.json` only on a clean exit, so no price
was ever reported. It is left blank rather than shaded at the pale end, which would read as
"cheap" when it means "unknown, and certainly not free".

**The right-hand column** totals each row over all 36 of its attempts. A total marked `≥`
contains a killed attempt and therefore understates — and it understates most in the arms that
struggled most, which is the misleading direction. On `outcome-by-model` the column is a tally of
exact attempts instead, and carries no `≥`: a killed attempt is definitively not exact, so the
count is exact even where the sums are only bounds.

Every square has a tooltip naming the model, arm, question and value.

## A caution about the totals

The row totals here are sums over all 36 attempts of an arm. The `Server` and `Queries` columns
in each root's generated `README.md` are **one pass** — the per-question mean summed over twelve
questions — so they are roughly a third of these. Neither is wrong; they answer different
questions. Do not put them in the same table.

## Both formats

Each figure exists as `.svg` and `.png`. The SVG is the source of truth — sharper at any zoom,
a fifth of the size, and what `build_comparison.py` writes. The PNGs are rendered from it at 2×
(2000px wide) for venues that will not take SVG: manuscript submission, Word, PowerPoint.
[`SUMMARY.md`](SUMMARY.md) links the PNGs so it stays portable into those tools; the table above
links the SVGs.

## The budget tables

Section 9 of [`SUMMARY.md`](SUMMARY.md) has no figure. It is a re-reading of the same 324
episodes under a resource ceiling — an attempt counts only if it was correct *and* stayed inside
the budget — so there is nothing new to plot, only the recorded numbers counted a different way.
Its three tables are written by:

```bash
uv run python results/build_budget.py
```

which prints them as markdown to stdout, to be pasted back into the section. It reads the three
roots and nothing else: no model, no endpoint, no network. It also refuses to print if any
correct episode is missing its recorded cost, because the section's claim that its numbers are
not lower bounds rests on that and a silent hole would look like a result.

## Rebuilding

These four are hand-built. The harness renders one runs root at a time and cannot draw three
models on one pair of axes, so nothing regenerates them automatically:

```bash
uv run python results/build_comparison.py
```

The script reads the three roots directly and writes all four figures. To refresh the PNGs
afterwards:

```bash
./results/build_png.sh
```

It renders each SVG through headless Chrome — the same engine the figures were designed against
— so the PNG shows what a reader sees in the browser. Set `SCALE=3` for a higher-DPI render. Re-run it after any
`run`, `rescore` or `report` that changes a root, or the figures will quietly disagree with the
tables they sit beside.

It shares its palette, ramp, layout and timeout conventions with the harness's own figure code
(`src/okn_benchmark/figure.py`), which is what keeps a comparison figure readable straight after
a per-root one.
