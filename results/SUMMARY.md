# What is an MCP server's tooling worth, and to which model?

The benchmark measures how well an agent turns a prose question into a correct SPARQL answer over
the Proto-OKN federation, and **how much of that success comes from the server's tooling rather
than from the model**. This study asks the follow-up: the tooling is worth something — but worth
it to whom?

Three models — Opus 5, Sonnet 5, Haiku 4.5 — answer the same twelve cross-graph questions under
the same three conditions, three attempts each: **324 episodes, none blocked**.

| Condition | What the agent has | KG named |
|---|---|---|
| `KG named` | the server's full toolkit | yes |
| `KG not named` | the server's full toolkit | no |
| `−6 tools` | the toolkit minus six discovery tools | yes |

The six withheld from the ablated arm are `get_description`, `get_query_template`, `get_schema`,
`list_graphs`, `route_query` and `visualize_schema` — the tools an agent would use to find out
what a graph contains before querying it. Withholding is enforced at the proxy, so a remembered
tool name cannot be called anyway.

Each model ran at its own default reasoning effort — `high` for Opus, `medium` for Sonnet, unset
for Haiku — so this compares the three as they come configured.

The headline: the three models fail in three different places. Opus is nearly flat across all
three conditions; Sonnet collapses when the graph is not named; Haiku never reaches the point
where the tooling could help it.

Every figure and table here comes from `runs-opus-cross/`, `runs-sonnet-cross/` or
`runs-haiku-cross/`, and can be traced to `summary.csv` (one row per attempt) or
`conditions/*.json` (settings, provenance and aggregates) in those directories. The same study
read question by question is in [`QUESTIONS.md`](QUESTIONS.md); how the figures are built and
rebuilt is in [`README.md`](README.md).

---

## 1. Methods

**Corpus.** 12 `.rq` files (`benchmarks/` in this repo), all on the `cross` tier. Each pairs a
prose `#+ summary:` — the prompt given to the agent — with a hand-written SPARQL answer key. The
summary states every limit and tie-breaker, so the result set is fully determined by the prose.
The summary never names the knowledge graph; choosing it is half the task.

**Knowledge graphs.** Each question joins a different pair, so twelve joins are exercised:

| | | |
|---|---|---|
| `biobricks-aopwiki` × `spoke-genelab` | `biomarkerkg` × `biobricks-aopwiki` | `digcfdekg` × `rdkg` |
| `gene-expression-atlas-okn` × `pankgraph` | `ncipidkg` × `prokn` | `nde` × `spoke-okn` |
| `oard-kg` × `biomarkerkg` | `pankgraph` × `prokn` | `prokn` × `spoke-okn` |
| `rdkg` × `oard-kg` | `spoke-genelab` × `gene-expression-atlas-okn` | `spoke-okn` × `digcfdekg` |

**The ablated arm** withholds six discovery tools from an otherwise-full toolkit:
`get_description`, `get_query_template`, `get_schema`, `list_graphs`, `route_query`,
`visualize_schema`. Withholding is enforced at the proxy on both halves of the protocol, so a
remembered tool name cannot be called anyway, and every refusal is recorded.

**Why there is no baseline arm.** The obvious control would be a SPARQL-only arm — one neutral
query tool, no server, no instructions. It cannot be used here, because it cannot be run with the
graph unnamed. An agent has no way to address the federated endpoint without the list of valid
graph names, and once it has that list it *recognises* the graph a question is about rather than
having to work it out. The control would therefore sit permanently on the "KG named" side and
could never provide the other half of the comparison.

None of the comparisons need it. Full toolkit against ablated toolkit measures what the six tools
add; graph named against graph not named measures what naming it saves. Both are differences
between arms that exist.

**Agents.** Three attempts per question, driven through `claude -p` 2.1.234, with a 900s
per-episode timeout:

| Model | Resolved | Effort |
|---|---|---|
| `claude-opus-5` | `claude-opus-5` | high |
| `claude-sonnet-5` | `claude-sonnet-5` | medium |
| `claude-haiku-4-5-20251001` | `claude-haiku-4-5` | unset |

**Each model ran at its own default reasoning effort** — `high` for Opus, `medium` for Sonnet,
unset for Haiku. The comparison is therefore between the three as they come configured, rather
than at a single effort level held across them.

**Isolation.** A proxy sits between the agent and the server: it filters the tool set, strips or
forwards the server's instructions, injects the answer channel and times every call. Each
episode runs in an empty scratch directory with no settings sources, no skills and no delegation
tools, so nothing but the tools under test can reach the data.

**Ground truth.** Answer keys are executed against the QLever federation endpoint; the rows are
cached and fingerprinted per question, so editing a key invalidates only that question.

**Execution.** Strictly serial — timings are meaningless under contention.

## 2. How answers are scored

Answers are compared **by denotation, not by SELECT clause**: column names and column order are
ignored, so an answer is free to name its variables however it likes. Where it does use the
reference's column names, values are matched column by column, which catches a row that swaps
two same-typed fields. Two further adjustments make comparison fair across engines — IRI
normalization to local names, and a numeric tolerance for computed decimals.

Three numbers appear below and must not be conflated:

- **always exact** — questions that matched on *every* attempt. Deliberately harsh: a question
  passing two attempts of three counts as zero.
- **ever exact** — questions that matched on at least one attempt. The gap from *always* is
  flakiness, which is what repeats exist to expose.
- **success rate** — for each question, the fraction of attempts that matched, averaged over
  questions.

*Attempts exact*, below, is `ordered_exact` — right rows **and** right order, the stricter of the
two criteria and the one the figures' totals count. The order-insensitive `exact` is one higher
for Sonnet and two higher for Haiku.

---

## 3. What each attempt produced

![Outcome per Attempt, by Model](outcome-by-model.png)

> Figure 1. Outcome of all 324 episodes, one square per attempt. The twelve cross-graph
> questions run across the columns, each labelled by the first of the two knowledge graphs it
> joins, and each was attempted three times: the three squares in a group are attempts 1 to 3 of
> the same question under the same condition. The nine rows are three models, each under three
> conditions — KG named, KG not named, and KG named minus six tools. Colour gives the outcome:
> dark blue, right rows in the right order; pale blue, right rows in the wrong order; grey, wrong
> rows; hollow, killed at the 900 s timeout without answering. The right-hand column counts fully
> correct attempts out of the 36 in each row. Figures 2 to 4 share this layout.

Two of the three conditions are degraded on purpose, so a success rate pooled over all 324
attempts would not describe anything. The equipped arm is the baseline to read: **76 of its 108
attempts were fully correct**, from 34/36 for Opus down to 13/36 for Haiku.

What the pool does show is the *shape* of failure. Of the 122 attempts that were not fully
correct, 94 returned wrong rows, 25 were killed at the timeout, and only 3 got the right rows in
the wrong order. Ordering is almost never what goes wrong — which is why the strict and
order-insensitive scores differ on 3 attempts out of 324.

The bands separate by **model far more than by condition**. Opus's worst arm (32/36) beats
Sonnet's best (29/36), which beats Haiku's best (13/36) by more than a factor of two. Whatever
the tooling is worth, it is worth less than the gap between these models.

| Model | Condition | Always exact | Ever exact | Success rate | Mean F1 | Attempts exact |
|---|---|---|---|---|---|---|
| **Opus 5** | all tools · KG named | **11/12** | 12/12 | 94% | 0.94 | 34/36 |
| | all tools · KG not named | 10/12 | 12/12 | 92% | 0.92 | 33/36 |
| | −6 tools · KG named | 9/12 | 12/12 | 89% | 0.91 | 32/36 |
| **Sonnet 5** | all tools · KG named | **7/12** | 12/12 | 81% | 0.83 | 29/36 |
| | all tools · KG not named | 3/12 | 11/12 | 61% | 0.69 | 21/36 |
| | −6 tools · KG named | 6/12 | 11/12 | 69% | 0.79 | 25/36 |
| **Haiku 4.5** | all tools · KG named | **1/12** | 8/12 | 36% | 0.50 | 13/36 |
| | all tools · KG not named | 0/12 | 5/12 | 22% | 0.33 | 8/36 |
| | −6 tools · KG named | 0/12 | 7/12 | 25% | 0.39 | 7/36 |

Read down the *always exact* column and the three models tell three different stories:

- **Opus barely moves.** 11 → 10 → 9 across conditions, and **ever exact stays at 12/12 in every
  condition** — there is no question it cannot do without the tools, only questions it does less
  reliably. The tooling buys consistency, not capability.
- **Sonnet is the model the KG hint matters to.** Not naming the graph costs it **4 questions**
  (7 → 3) and 8 attempts (29 → 21) — the largest single effect anywhere in the study. Withholding
  the six tools costs it less, one question.
- **Haiku never gets far enough for the question to apply.** 1/12 in its best condition. Its
  *ever exact* of 8/12 shows the questions are not beyond it in principle, but nothing is
  reliable, and the two deltas (−1 and −1 question) are inside the noise of a 12-question set.

The hollow squares concentrate too: **Opus has none at all** in 108 episodes, against 13 for
Sonnet and 12 for Haiku. Stalling is a model property here, not a condition one.

---

---

## 4. Where the time goes

![Server Time per Attempt, by Model](server-time-by-model.png)

> Figure 2. Server time per attempt, in the layout of Figure 1. Shading is logarithmic and
> diverges about the median attempt (33.9 s): blue below it, red above. Outlined squares were
> killed at the timeout, so their time stopped early and those row totals understate.

The third row of each band reddens visibly, the second only slightly. Both ablations raise
endpoint load in every model, but by very different amounts — and the **median attempt** is the
honest comparator here, since row totals are distorted by a handful of very long episodes:

| Median attempt | KG named | KG not named | vs named | −6 tools | vs named |
|---|---|---|---|---|---|
| Opus 5 | 6.3s | 8.8s | 1.4× | 59.5s | **9.5×** |
| Sonnet 5 | 14.5s | 20.5s | 1.4× | 75.9s | 5.3× |
| Haiku 4.5 | 24.3s | 35.5s | 1.5× | 108.4s | 4.5× |

Not naming the graph costs about 1.4× in every model; withholding the six tools costs 4.5–9.5×.
Whatever the agent does to recover a graph it has not been told about, it does not do it by
hammering the endpoint — that comes later, in Figure 4.

Opus's equipped arm is the bluest region of the figure: a median attempt spends 6.3 seconds at
the endpoint, and the whole corpus takes 501 seconds. That is roughly an eighth of what the same
model needs without the tools, bought for a two-question accuracy drop — the sharpest
illustration in the study that **the tooling buys efficiency rather than capability** — while
nothing is rationed. Section 9 rations it, and the distinction does not survive.

The baselines rise as the models weaken: Haiku's *equipped* median is already 3.9× Opus's. A
weaker model spends more at the endpoint before anything is taken away.

---

---

## 5. How much work reached the endpoint

![Queries per Attempt, by Model](queries-by-model.png)

> Figure 3. SPARQL queries run per attempt, same layout, on a ramp diverging about the median
> attempt (14 queries). The call log is written as an episode runs, so an attempt killed at the
> timeout still reports what it got through.

Query counts rise when the tools go — Opus 344 → 533, Haiku 541 → 940 — but nowhere near as fast
as server time did. Dividing one figure by the other gives the **weight of an average query**:

| | KG named | −6 tools |
|---|---|---|
| Opus 5 | 1.46 s/query | **6.94 s/query** |
| Sonnet 5 | 3.59 s/query | 6.09 s/query |
| Haiku 4.5 | 6.02 s/query | 4.56 s/query |

Opus's queries become **4.8× more expensive each**. It is not issuing more of the same work:
without `get_schema` and the router it writes broader, heavier queries — rediscovering the shape
of the graph by scanning it.

Every arm ran **zero failed queries**. Whatever else the ablation changes, it does not make these
models produce invalid SPARQL.

---

---

## 6. What it cost

![Cost per Attempt, by Model](cost-by-model.png)

> Figure 4. Cost per attempt in US dollars, same layout, about a median attempt of $0.52. Blank
> squares are episodes killed before the agent host reported a cost, so those row totals are lower
> bounds. This is the only place in the study where cost is quantified.

Cost does not track server time. For both Opus and Sonnet the costliest arm is `KG not named`,
while the slowest arm at the endpoint is `−6 tools`:

| | Costliest arm | Slowest arm at the server |
|---|---|---|
| Opus 5 | KG not named — $44.14 | −6 tools — 3,697s |
| Sonnet 5 | KG not named — ≥$40.89 | −6 tools — ≥4,564s |

Haiku is omitted because for it the two coincide, and its three totals are near-identical lower
bounds.

Per attempt, Haiku costs $0.25–$0.33 against Opus's $0.74–$1.23. But it answered 28 attempts
correctly to Opus's 99, in twice the wall-clock time. Over the whole study Opus cost $105.02 and
Sonnet ≥$100.01, for 99 and 75 correct attempts. **The cheap model was not a cheap way to run
this benchmark.**

---

---

## 7. Totals

Per arm, in absolute terms — the same numbers the figures' row totals carry:

| Model | Condition | Server time | Queries | Cost | Stalls |
|---|---|---|---|---|---|
| **Opus 5** | all tools · KG named | 501s | 344 | $26.76 | 0 |
| | all tools · KG not named | 1,445s | 413 | $44.14 | 0 |
| | −6 tools · KG named | 3,697s | 533 | $34.12 | 0 |
| **Sonnet 5** | all tools · KG named | ≥1,947s | 542 | ≥$29.97 | 3 |
| | all tools · KG not named | ≥2,476s | 723 | ≥$40.89 | 7 |
| | −6 tools · KG named | ≥4,564s | 749 | ≥$29.15 | 3 |
| **Haiku 4.5** | all tools · KG named | ≥3,256s | 541 | ≥$9.18 | 5 |
| | all tools · KG not named | 2,394s | 576 | $11.75 | 0 |
| | −6 tools · KG named | ≥4,285s | 940 | ≥$11.88 | 7 |

`≥` marks a row containing an episode killed at the 900s timeout: its server time stopped early
and its cost was never reported, so both understate, and they understate most in the arms that
struggled most.

Per model, across all three arms:

| Model | Attempts exact | Stalls | Wall clock | Server time | Queries | Cost |
|---|---|---|---|---|---|---|
| Opus 5 | **99/108** | 0 | 5.7 h | 5,643s | 1,290 | $105.02 |
| Sonnet 5 | 75/108 | 13 | 10.0 h | ≥8,987s | 2,014 | ≥$100.01 |
| Haiku 4.5 | 28/108 | 12 | 10.6 h | ≥9,935s | 2,057 | ≥$32.81 |

Opus answered 3.5× as many attempts correctly as Haiku, in **half the wall-clock time**, for
three times the price. Sonnet cost essentially the same as Opus for three-quarters of the
accuracy and twice the time. **A smaller model was not a cheaper way to run this benchmark**
— only Haiku was materially cheaper, and it was the one that mostly did not work.

## 8. Which tools were used

`query`, `get_join_strategy` and `submit_csv` appear in every arm. `route_query` and
`list_graphs` appear almost exclusively when the KG is *not* named, which is the KG-hint axis
behaving as designed. `get_join_strategy` is used throughout — this is the cross tier, where a
join always has to be worked out.

---

## 9. Capability under a resource budget

Sections 4 to 7 report both ablations as costs in time and money, and section 3 reports almost
none in accuracy — Opus's *ever exact* never leaves 12/12 whatever is taken away. Those two
readings coexist only because nothing here was rationed: the single ceiling was the 900s agent
timeout, which bound on 25 of 324 episodes and on none that answered correctly. **Under a budget,
efficiency is capability** — and the study can be asked that question without running anything,
because what each attempt spent is already recorded per episode. Below, an attempt counts only if
it was correct **and** stayed inside the budget.

Nothing in this section is a lower bound. It reads the resource use of *correct* episodes only,
and an episode killed at the timeout produced no answer — a failure at every budget, never in a
numerator. The `≥` that qualifies the totals in section 7 has no counterpart here, and
`build_budget.py` refuses to print at all if any correct episode has an incomplete record.

### Under a server-time budget

| Model | Condition | ≤10s | ≤20s | ≤40s | ≤80s | no cap |
|---|---|---|---|---|---|---|
| **Opus 5** | all tools · KG named | 26 | 29 | 31 | 34 | 34 |
|  | all tools · KG not named | 18 | 21 | 24 | 28 | 33 |
|  | −6 tools · KG named | 4 | 5 | 10 | 17 | 32 |
| **Sonnet 5** | all tools · KG named | 13 | 19 | 23 | 25 | 29 |
|  | all tools · KG not named | 5 | 10 | 15 | 18 | 21 |
|  | −6 tools · KG named | 2 | 3 | 5 | 13 | 25 |
| **Haiku 4.5** | all tools · KG named | 4 | 6 | 11 | 12 | 13 |
|  | all tools · KG not named | 2 | 3 | 3 | 6 | 8 |
|  | −6 tools · KG named | 0 | 0 | 0 | 1 | 7 |

Ration the endpoint and the ablated arm collapses where uncapped it looked nearly free. Opus
falls from 32 correct to **5 at a 20-second budget**, while its equipped arm only goes 34 → 29: a
two-attempt difference becomes a twenty-four-attempt one. The KG-hint arm barely notices
(33 → 21), because it was never spending its resource here.

### Under a cost budget

| Model | Condition | ≤$0.25 | ≤$0.50 | ≤$1.00 | ≤$1.50 | no cap |
|---|---|---|---|---|---|---|
| **Opus 5** | all tools · KG named | 0 | 18 | 26 | 30 | 34 |
|  | all tools · KG not named | 0 | 3 | 19 | 26 | 33 |
|  | −6 tools · KG named | 0 | 8 | 21 | 28 | 32 |
| **Sonnet 5** | all tools · KG named | 1 | 15 | 21 | 21 | 29 |
|  | all tools · KG not named | 0 | 3 | 11 | 13 | 21 |
|  | −6 tools · KG named | 0 | 13 | 17 | 20 | 25 |
| **Haiku 4.5** | all tools · KG named | 11 | 13 | 13 | 13 | 13 |
|  | all tools · KG not named | 6 | 8 | 8 | 8 | 8 |
|  | −6 tools · KG named | 1 | 6 | 7 | 7 | 7 |

Ration tokens instead and the ordering reverses in the two models with room to show it. At $0.50
Opus scores 18 equipped and 8 with the six tools withheld, but only **3 with the graph unnamed**;
Sonnet is 15 equipped, 13 ablated, 3 unnamed. The arm that survives an endpoint budget is the one
a token budget breaks. Haiku does not reverse — its ablated arm is the worse of the two on both
axes — but Haiku is the model section 10 reports as saturated, and its uncapped 13 / 8 / 7 is
already inside the noise of a twelve-question set.

This is the "two currencies" result of section 10 restated as capability rather than as overhead:
whether withholding a tool costs you *answers* depends on which resource you are short of.

### Budget needed to reach 50% of the equipped arm's uncapped score

| Model | Target | Condition | Server budget | vs equipped | Cost budget | vs equipped |
|---|---|---|---|---|---|---|
| **Opus 5** | 17/36 | all tools · KG named | 5.8s | 1.0× | $0.49 | 1.0× |
|  |  | all tools · KG not named | 8.9s | 1.5× | $0.90 | 1.8× |
|  |  | −6 tools · KG named | 76.2s | 13.1× | $0.78 | 1.6× |
| **Sonnet 5** | 15/36 | all tools · KG named | 10.4s | 1.0× | $0.49 | 1.0× |
|  |  | all tools · KG not named | 39.0s | 3.7× | $1.85 | 3.7× |
|  |  | −6 tools · KG named | 92.6s | 8.9× | $0.57 | 1.1× |
| **Haiku 4.5** | 7/36 | all tools · KG named | 24.2s | 1.0× | $0.18 | 1.0× |
|  |  | all tools · KG not named | 82.7s | 3.4× | $0.27 | 1.5× |
|  |  | −6 tools · KG named | 319.2s | 13.2× | $0.61 | 3.4× |

Reading a single fixed budget invites picking a flattering one, and the tables above span an
eight-fold range in server time and a six-fold one in cost — enough room for a reader to find
almost any headline. Inverting the question resists that:
for each model, the smallest budget at which an arm still gets half of what the equipped arm
managed with no budget at all.

The server column separates cleanly, and the same way in all three models — withholding the six
tools costs **8.9–13.2× the endpoint budget**, withholding the graph name 1.5–3.7×. The cost
column is both smaller and inconsistent in direction (1.8× / 3.7× / 1.5× against 1.6× / 1.1× /
3.4×), so the token-budget reversal above is a two-model observation and not a law. The
endpoint-budget result is the one that carries.

### This budget was applied after the fact

Every number above is **censoring, not a run under a constraint**. Each episode was recorded with
no budget in force, and a budget is then drawn across what it happened to spend. That assumes the
agent's trajectory would have been identical up to the moment the budget bound — which is exactly
what the 900s timeout does, and exactly what a real budget would not do.

The assumption fails in a known direction. An agent *told* it has twenty seconds of endpoint time
would triage: fewer exploratory queries, narrower patterns, an earlier commit to an answer. It
should therefore score **better** than truncating its unconstrained trajectory predicts. Read the
capped columns as a floor on the capped arm's score, and the gaps as a ceiling on the effect.
What this establishes is that the effect exists and which resource it is denominated in — not
its size.

### Running it prospectively

The harness is most of the way there. `--agent-timeout` is already a prospective wall-clock
budget, and the proxy already times every call, so a cumulative server-time budget is the same
mechanism one level down: refuse once an episode's endpoint total passes the ceiling, and record
the refusal the way a withheld tool's is recorded, so a budget-exhausted episode is
distinguishable in the log from a wrong answer. A token budget is harder and would not be
symmetric — the agent host reports cost only on a clean exit, so it would have to be approximated
from token accounting mid-episode rather than enforced exactly.

Two design points would matter more than the mechanism. **Whether the agent is told its budget**
decides what is being measured: an unannounced ceiling reproduces the censoring above under real
conditions, while an announced one measures triage, which is the more useful capability and the
harder scoring problem. And **the budget has to be fixed across arms**, not per-arm, or the
comparison dissolves. Both make it a fourth axis rather than a fourth condition, and axes are
expensive: three budget levels across the three existing arms is nine cells, 324 episodes per
model — the whole study again, three times over. A single ceiling added to the three arms is 108
episodes, and answers the narrower question of whether the censoring above survives enforcement.

---

## 10. Overall assessment

### The two ablations stress different resources

Across all three models the two axes separate cleanly — and they separate the same way in each
one, which is what makes the result trustworthy at n = 12.

| Relative to the equipped arm | Accuracy | Median server time | Queries | Cost |
|---|---|---|---|---|
| **KG not named** | −1 / −8 / −5 attempts | 1.4× / 1.4× / 1.5× | 1.20× / 1.33× / 1.06× | **1.65× / 1.36× / 1.28×** |
| **−6 tools** | −2 / −4 / −6 attempts | **9.5× / 5.3× / 4.5×** | 1.55× / 1.38× / 1.74× | 1.27× / 0.97× / 1.29× |

*Values are Opus / Sonnet / Haiku.*

**Withholding the KG name is a reasoning cost.** Token cost rises in all three models
(1.28–1.65×) while endpoint work barely moves. The agent has to work out which two graphs the
question is about, and that happens in the model rather than at the endpoint.

**Withholding the six discovery tools is an endpoint cost.** The median attempt gets 4.5–9.5×
slower at the server in all three models, while token cost stays essentially flat (0.97–1.29×).
The agent compensates for the missing schema by interrogating the graph directly.

So an ablation that looks mild on one axis can be severe on the other, and neither time nor money
alone describes what a tool is worth. `get_schema` and the router are cheap in tokens and enormous
in endpoint load; naming the graph is the reverse.

Section 9 restates this as capability rather than overhead. Give an agent a fixed endpoint budget
and the ablated arm starts losing answers it does not lose here; give it a fixed token budget and
the unnamed-graph arm does instead. Which tool is worth having depends on which resource is
scarce — a question this study can only ask retrospectively, and section 9 says so.

### What running the ablation on weaker models adds

The intuitive expectation — that a weaker model leans on the tools more, so the ablation shows a
larger effect — is only half right, and the half that fails is the half that matters for
measurement.

**The attempt-level signal does grow as the model weakens.** Removing the six tools costs Opus 2
attempts, Sonnet 4 and Haiku 6. On that measure the weaker the model, the more the tools are
demonstrably worth.

**The question-level signal collapses.** On *always exact* the same ablation costs −2, −1 and −1.
Haiku starts at 1/12 and cannot fall below 0/12, so the metric saturates before the effect can be
seen; its two ablation deltas are indistinguishable from each other and from noise.

**And for Haiku the failure sits upstream of the tools.** Its *ever exact* is 8/12, 5/12 and 7/12
— it does not reliably reach a correct answer in any condition, and three questions are blank
across all nine of their attempts. What a tool would have saved a model that is not succeeding
either way is not measurable.

Sonnet is the informative middle case: capable enough for the metric to have room to move, weak
enough that it does move. The KG-name ablation costs it 8 attempts and 4 questions — the largest
single effect in the study, and one Opus is too strong to show.

**A tooling ablation therefore needs a model that can already do the task.** Too strong, and the
accuracy deltas are small while the real result moves into efficiency, as it does for Opus. Too
weak, and there is no signal at all. Report attempt-level counts alongside question-level ones, or
the weak-model arm will read as saying nothing when it is in fact where the raw counts move most.

---

## 11. Limitations

- **Small n.** Twelve questions, three attempts. One question flipping is worth 8.3 points —
  more than several of the differences reported here. The Haiku deltas in particular are inside
  that noise.
- **A single run, not an independent replication.** Every cell is three attempts of one pass.
- **One question concentrates a single failure mode.** `biomarkerkg` — the corpus's hardest, and
  the only question Opus fails in its best arm — turns on one type restriction: the property
  linking an event to its target is asserted on both key events and key event *relationships*,
  and an agent that does not restrict the type over-counts. The answer key and the prose are both
  correct; the models fell into the same trap. Traced in
  [`QUESTIONS.md`](QUESTIONS.md).
- **Cost and server time are lower bounds** wherever an episode stalled: 25 of 324 episodes were
  killed at the timeout, and `agent.json` is only written on a clean exit.
- **The budgets in section 9 were applied retrospectively.** No episode was run under a
  constraint; each was recorded unconstrained and then censored at a budget. A budget-aware agent
  would triage rather than be truncated, so those capped counts understate what a real capped run
  would score. The section states the direction of the error and what running it prospectively
  would take.
- **One server, one corpus, one tier**, from a local checkout rather than the deployment.

## 12. Reproducing the numbers

```bash
export CORPUS=benchmarks
uv run okn-benchmark reference --corpus "$CORPUS"          # ground truth, no model

for model in claude-opus-5 claude-sonnet-5 claude-haiku-4-5-20251001; do
  out=runs-${model}-cross
  # full toolkit, both KG-hint modes
  for hint in tags none; do
    uv run okn-benchmark run --corpus "$CORPUS" --tier cross --tools all-tools \
        --kg-hint "$hint" --out "$out" --profile profiles/mcp-proto-okn.local.toml \
        --model "$model" --repeat 3 --agent-timeout 900
  done
  # the same toolkit minus the six discovery tools
  uv run okn-benchmark run --corpus "$CORPUS" --tier cross --tools all-tools \
      --kg-hint tags --out "$out" --profile profiles/mcp-proto-okn.local.toml \
      --model "$model" --repeat 3 --agent-timeout 900 \
      --without-tool get_description --without-tool get_query_template \
      --without-tool get_schema --without-tool list_graphs \
      --without-tool route_query --without-tool visualize_schema
  uv run okn-benchmark report "$out" --markdown "$out/README.md"
done

uv run python results/build_comparison.py                  # the four cross-model figures
uv run python results/build_budget.py                      # the section 9 budget tables
```

`build_budget.py` re-reads the recorded episodes and needs no model, endpoint or network: the
budgets in section 9 are applied to runs that already exist.

Add `--effort high` for Opus and `--effort medium` for Sonnet to match the recorded runs; Haiku's
was left unset. Each is that model's default.

Where the figures live:

| File | Contents |
|---|---|
| `runs-*-cross/summary.csv` | one row per question × condition × attempt |
| `runs-*-cross/conditions/*.json` | condition settings, provenance and aggregates |
| `runs-*-cross/<question>_results/ground_truth.csv` | expected rows, diffable against any `answer.csv` |
| `runs-*-cross/README.md` | the generated per-model report |
| `results/*-by-model.svg` | the four cross-model figures, built by `build_comparison.py` |
| `results/build_budget.py` | the section 9 tables, recomputed from the same episodes |

Each `conditions/*.json` records the corpus and its ref, the profile, model, effort, agent
version, reference endpoint and engine, and the scoring parameters — so every number is
attributable to a specific build rather than to "the server" in the abstract.
