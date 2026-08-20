"""Render run results, as terminal tables or as a markdown document.

Three comparisons can carry a result, and which ones appear depends entirely on
which conditions the runs root actually holds:

*What do the server's tools add?*
    Level C against the level-A floor.
*What do the withheld tools add?*
    A full level-C arm against the same arm with named tools withheld — the
    per-tool ablation.
*What is naming the KG worth?*
    ``kg-hint=tags`` against ``none`` — the cost of graph selection on its own.

None of them is assumed. A root with no level-A condition simply does not
render the first, and says nothing about a floor it does not contain. That
matters because the floor is not a neutral control on the KG axis: it has to be
handed the shortname list for any legal query to be formed at all, so it always
names the graph, and a study built around the KG axis leaves it out
deliberately.

Comparisons are only drawn between cells that agree on everything except the one
axis being read — same corpus, same tier, and **same withheld tools**. Pairing an
ablated cell against a full one under any other heading would let it pose as the
full toolkit.

Tool usage sits next to the scores rather than below them, because it is the
more attributive answer: a tool that is never called contributes nothing
whatever the score difference says.

:func:`render_markdown` is written for a reader who did not run the benchmark.
The conditions are named in prose rather than as ``A``/``C``, and the caveats
travel with the numbers instead of being supplied verbally afterwards.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

from . import paths as P
from .proxy import LEVEL_NAMES, Level
from .results import load_cell, write_csv


def _withheld(meta: dict[str, Any]) -> tuple[str, ...]:
    """Tools the server serves that this condition was not given.

    Sorted, so it can be compared and rendered without the caller caring how it
    was written down. Empty for every condition recorded before per-tool
    ablation existed, which is what keeps those results reading as they did.
    """
    return tuple(sorted(str(t) for t in meta.get("disabled_tools") or ()))


def _cell_key(meta: dict[str, Any]) -> tuple[str, str, str, tuple[str, ...]]:
    """What distinguishes one cell from another.

    The withheld set is part of the identity. Without it an ablated cell and a
    full one collide, and whichever loaded second would silently stand in for
    the other in every comparison drawn.
    """
    return (
        str(meta.get("server", "-")),
        str(meta.get("level", "?")),
        str(meta.get("kg_hint", "?")),
        _withheld(meta),
    )


def _minus(meta: dict[str, Any]) -> str:
    """The withheld tools as a phrase, or empty when nothing was withheld.

    One name is worth spelling out; past that the phrase is the wrong place for
    the list, because it repeats on every row of every table. The full set is
    always one column away — the conditions table, the *Withheld* column, and
    ``conditions/<name>.json`` all carry it.

    >>> _minus({"disabled_tools": ["route_query"]})
    'minus route_query'
    >>> _minus({"disabled_tools": ["a", "b"]})
    'minus 2 tools'
    >>> _minus({})
    ''
    """
    names = _withheld(meta)
    if not names:
        return ""
    if len(names) == 1:
        return f"minus {names[0]}"
    return f"minus {len(names)} tools"


def _tools(meta: dict[str, Any]) -> str:
    """What the agent was given, for the fixed-width terminal tables.

    Results record the internal level letter; every rendered table says
    ``sparql-only`` or ``all-tools``, matching the flag and the folder name.
    Kept short enough for a column: a tool name here would push every other
    column out of alignment, and the withheld sets are listed under the table.

    >>> _tools({"level": "C"})
    'all-tools'
    >>> _tools({"level": "C", "disabled_tools": ["a", "b"]})
    'all-tools -2'
    """
    name = LEVEL_NAMES.get(cast("Level", meta.get("level")), "?")
    withheld = _withheld(meta)
    return f"{name} -{len(withheld)}" if withheld else name


def _introspection(summary: dict[str, Any]) -> str:
    """Queries spent asking the graph about its own shape, or ``—`` if unmeasured.

    A dash rather than ``0.0`` for a cell recorded before this metric existed.
    Those arms certainly did introspect — the sparql-only floor ran 158 such
    queries — so printing zero would state the opposite of what is known.

    >>> _introspection({"queries_introspective": 4.0})
    '4.0'
    >>> _introspection({"queries_run": 10})
    '—'
    """
    value = summary.get("queries_introspective")
    return "—" if value is None else f"{float(value):.1f}"


def _tools_column(meta: dict[str, Any]) -> str:
    """The ``tools`` cell in ``summary.csv``.

    Ablated arms are marked, because ``all`` on a row whose toolkit was cut down
    is simply wrong — and this CSV is the file people pivot on.

    >>> _tools_column({"level": "C"})
    'all'
    >>> _tools_column({"level": "C", "disabled_tools": ["a", "b"]})
    'all -2'
    >>> _tools_column({"level": "A"})
    'sparql-only'
    """
    if meta.get("level") != "C":
        return "sparql-only"
    withheld = _withheld(meta)
    return f"all -{len(withheld)}" if withheld else "all"


#: The recorded error a killed attempt carries, e.g. "agent timed out after
#: 900.0s". The deadline is not stored as a field of its own, so this prose is
#: the only place the number survives into the results index.
_TIMEOUT_RE = re.compile(r"^agent timed out after ([\d.]+)s")


def timeout_s(attempt: dict[str, Any]) -> float | None:
    """The deadline this attempt hit, in seconds, or ``None`` if it finished.

    Read rather than assumed: the deadline is a run-time flag, and one root here
    holds attempts killed at 900s alongside one killed at 1800s. A figure that
    hardcoded either number would be lying about a third of that root.
    """
    found = _TIMEOUT_RE.search(str(attempt.get("error") or ""))
    return float(found.group(1)) if found else None


def _deadline_prose(loaded: list[dict[str, Any]]) -> str:
    """Name the agent timeout in prose, with the length(s) actually used."""
    seen = sorted(
        {
            s
            for c in loaded
            for q in c.get("questions") or []
            for a in q.get("attempts") or []
            if (s := timeout_s(a)) is not None
        }
    )
    if len(seen) == 1:
        return f"{seen[0]:g}s agent timeout"
    if seen:
        return "agent timeout (" + " or ".join(f"{v:g}s" for v in seen) + ")"
    return "agent timeout"


def is_timeout(attempt: dict[str, Any]) -> bool:
    """Whether an attempt hit the agent deadline having submitted nothing.

    Shared with the figure deliberately. Two definitions of "timed out" that
    drift apart would let a table and the picture above it disagree about the
    same episode, and the reader would have no way to tell which was right.
    """
    return str(attempt.get("error") or "").startswith("agent timed out")


def _timed_out(cell: dict[str, Any]) -> int:
    """Attempts in ``cell`` that hit the agent deadline and submitted nothing.

    Derived from the recorded attempts rather than the summary, so it works on
    every root already on disk — nothing about what ``run`` writes changes.

    A timeout is not a wrong answer: the episode never reached a verdict. It is
    counted apart from *flaky* because the two say different things — flaky is a
    question the agent answers differently on different tries, a timeout is one
    it did not answer at all.
    """
    return sum(
        1
        for q in cell.get("questions") or []
        for a in q.get("attempts") or []
        if is_timeout(a)
    )


def _imported(metas: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The import provenance recorded on the conditions, if any agree on one.

    A root normally holds only episodes it ran itself. Where results were merged
    in from another root, that is a fact about the numbers and belongs beside
    them — a reader must not have to diff two folders to discover it.
    """
    seen: list[dict[str, Any]] = []
    for meta in metas:
        block = meta.get("imported")
        if isinstance(block, dict) and block not in seen:
            seen.append(block)
    return seen[0] if len(seen) == 1 else None


def _excluded(metas: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Questions dropped from a condition's aggregates, and why.

    Recorded and rendered rather than simply absent. A summary that quietly
    covers fewer questions than were run reads as a smaller corpus, which is a
    different claim: the reader cannot tell a corpus of twelve from a corpus of
    thirteen with one result withheld.
    """
    seen: dict[str, str] = {}
    for meta in metas:
        for entry in meta.get("excluded") or []:
            seen.setdefault(str(entry.get("id", "?")), str(entry.get("reason", "")))
    return sorted(seen.items())


def _corpus_label(corpus: dict[str, Any]) -> str:
    """How to name the corpus in a document meant to be shared.

    ``conditions/<name>.json`` keeps the absolute path, which is what makes a
    result attributable to specific inputs. A rendered report only needs to say
    *which* corpus — the operator's home directory is not part of the finding,
    and the generated README is the file a reader actually opens.

    A git corpus is named by its source, which is already location-independent.
    """
    source = str(corpus.get("source") or "")
    if source.startswith("git+"):
        ref = corpus.get("ref")
        return source + (f" @ {str(ref)[:12]}" if ref else "")
    root = str(corpus.get("root") or "?")
    return Path(root).name or root


def _fmt_pct(part: int, whole: int) -> str:
    if not whole:
        return "   -  "
    return f"{part}/{whole} {part / whole:>3.0%}"


def load_conditions(root: Path) -> list[dict[str, Any]]:
    """Every condition recorded under a runs root.

    A run tree is organised by question, so the conditions index is what makes
    the per-condition view recoverable without walking every question folder.
    """
    found: list[dict[str, Any]] = []
    for cj in sorted(P.conditions_dir(root).glob("*.json")):
        payload = load_cell(cj)
        payload["_dir"] = cj.stem
        payload["_root"] = root
        found.append(payload)
    return found


def render(root: Path) -> str:
    """Render every condition under a runs root as a text report."""
    loaded = load_conditions(root)
    cells: list[tuple[dict[str, Any], dict[str, Any]]] = []
    misses: list[tuple[str, str, str]] = []  # (condition, question id, diagnosis)
    for payload in loaded:
        meta, summary = payload.get("meta", {}), payload.get("summary", {})
        cells.append((meta, summary))
        label = str(payload["_dir"])
        for q in payload.get("questions", []):
            if q.get("diagnosis"):
                misses.append((label, str(q.get("id", "?")), str(q["diagnosis"])))

    if not cells:
        return "No results found. Point `report` at a runs root.\n"

    out: list[str] = []
    out.append("Scores")
    out.append(
        f"  {'server':<14} {'tools':<12} {'kg-hint':<8} {'n':>3}  "
        f"{'exact':>10} {'ordered':>10} {'strict':>10} {'mean F1':>8} {'answered':>10}"
    )
    for meta, s in sorted(cells, key=lambda c: _display_key(c[0])):
        n = s.get("n", 0)
        flaky = s.get("flaky", 0)
        out.append(
            f"  {meta.get('server', '-')!s:<14} {_tools(meta):<12} "
            f"{meta.get('kg_hint', '?')!s:<8} {n:>3}  "
            f"{_fmt_pct(s.get('exact', 0), n):>10} "
            f"{_fmt_pct(s.get('ordered_exact', 0), n):>10} "
            f"{_fmt_pct(s.get('strict_exact', 0), n):>10} "
            f"{s.get('mean_f1', 0):>8.2f} "
            f"{_fmt_pct(s.get('submitted', 0), n):>10}"
            + (f"   {flaky} flaky" if flaky else "")
        )

    # What the `-N` in the tools column stands for. The count keeps the table
    # aligned; this keeps it readable.
    ablations = sorted({_withheld(meta) for meta, _ in cells if _withheld(meta)})
    if ablations:
        out.append("")
        out.append("Withheld from the server's toolkit")
        for names in ablations:
            out.append(f"  -{len(names):<3} {', '.join(names)}")

    reached: dict[str, int] = {}
    blocked: dict[str, int] = {}
    for _, s in cells:
        for name, count in (s.get("withheld_attempts") or {}).items():
            reached[name] = reached.get(name, 0) + int(count)
        for name, count in (s.get("leaks_blocked") or {}).items():
            blocked[name] = blocked.get(name, 0) + int(count)
    if reached:
        named = ", ".join(f"{k} ×{v}" for k, v in sorted(reached.items()))
        out.append(f"  reached for anyway, and refused: {named}")
    if blocked:
        # The number that says whether the ablation held. A tool listed here was
        # serving the withheld capability back; a *surprising* tool here means
        # the guard is over-firing and wants --leak-exempt.
        named = ", ".join(f"{k} ×{v}" for k, v in sorted(blocked.items()))
        out.append(f"  leak guard cut graph names from replies by: {named}")

    dropped = _excluded([meta for meta, _ in cells])
    if dropped:
        out.append("")
        out.append("Excluded (counted in no table here)")
        for question_id, reason in dropped:
            out.append(f"  {question_id:<28} {reason}".rstrip())

    out.append("")
    out.append("Effort and cost")
    out.append(
        f"  {'server':<14} {'tools':<12} {'kg-hint':<8} "
        f"{'queries':>8} {'schema?':>8} {'errors':>7} {'distinct':>9} "
        f"{'wall s':>8} {'server s':>9} {'agent s':>8}"
    )
    for meta, s in sorted(cells, key=lambda c: _display_key(c[0])):
        out.append(
            f"  {meta.get('server', '-')!s:<14} {_tools(meta):<12} "
            f"{meta.get('kg_hint', '?')!s:<8} "
            f"{s.get('queries_run', 0):>8.1f} {_introspection(s):>8} "
            f"{s.get('queries_errored', 0):>7.1f} "
            f"{len(s.get('distinct_tools', [])):>9} "
            f"{s.get('wall_s', 0):>8.1f} {s.get('server_s', 0):>9.1f} "
            f"{s.get('agent_s', 0):>8.1f}"
        )

    out.append("")
    out.append("Tools actually called")
    for meta, s in sorted(cells, key=lambda c: _display_key(c[0])):
        calls = s.get("tool_calls", {})
        label = f"{meta.get('server', '-')}/{_tools(meta)}/{meta.get('kg_hint', '?')}"
        if not calls:
            out.append(f"  {label:<28} (none)")
            continue
        ranked = sorted(calls.items(), key=lambda kv: (-kv[1], kv[0]))
        out.append(f"  {label:<28} " + ", ".join(f"{k}×{v}" for k, v in ranked))

    if misses:
        out.append("")
        out.append("Why the misses missed")
        for label, qid, diagnosis in misses:
            out.append(f"  {label:<28} {qid}")
            out.append(f"  {'':<28}   {diagnosis}")
        near = sum(1 for c in cells for _ in [0] if c[1].get("right_rows_wrong_field"))
        if near:
            out.append("")
            out.append(
                "  A miss that found the right rows and differed only on a field "
                "scores the same"
            )
            out.append(
                "  zero as a failed query. Read those as a question the prompt "
                "underdetermines,"
            )
            out.append("  not as a capability gap.")

    deltas = _deltas(cells)
    if deltas:
        out.append("")
        out.append("Deltas")
        out.extend(f"  {line}" for line in deltas)

    return "\n".join(out) + "\n"


def _display_key(meta: dict[str, Any]) -> tuple[str, str, bool, int, tuple[str, ...]]:
    """The order cells are *shown* in: the fully-equipped condition first.

    Separate from :func:`_cell_key`, which is an identity and is unpacked to
    build the delta lookups — its shape cannot move. This one exists purely so
    a reader meets the baseline before the things taken away from it, rather
    than meeting them in whatever order ``kg_hint`` happens to sort in.
    """
    withheld = _withheld(meta)
    return (
        str(meta.get("server", "-")),
        str(meta.get("level", "?")),
        bool(withheld),  # everything intact first
        0 if meta.get("kg_hint") == "tags" else 1,  # then told the graph first
        withheld,
    )


def _condition(meta: dict[str, Any]) -> str:
    """Plain-English name for what a cell was measuring."""
    level = meta.get("level")
    server = meta.get("server", "-")
    tools = "SPARQL only" if level == "A" else f"{server}, all tools"
    minus = _minus(meta)
    if minus:
        tools = f"{tools} {minus}"
    hint = "KG named" if meta.get("kg_hint") == "tags" else "KG not named"
    return f"{tools} · {hint}"


def _scope(meta: dict[str, Any]) -> tuple[str, str]:
    """What a cell was run over. Deltas across different scopes are meaningless."""
    corpus = meta.get("corpus") or {}
    return (str(corpus.get("root", "?")), str(meta.get("tier") or "*"))


def _rate(s: dict[str, Any]) -> float | None:
    """Mean per-question success rate.

    Uses ``exact_rate`` where present, which averages over repeats. At one run
    per question that is exactly ``exact / n``, so single-run reports are
    unchanged.
    """
    n = s.get("n", 0)
    if not n:
        return None
    rate = s.get("exact_rate")
    if rate is not None:
        return float(rate)
    return float(s.get("exact", 0) or 0) / float(n)


def _adds_question(withheld: tuple[str, ...]) -> str:
    """Heading for an ablation comparison, naming the tools where it can.

    >>> _adds_question(("route_query",))
    'What does route_query add?'
    >>> _adds_question(("a", "b"))
    'What do a and b add?'
    >>> _adds_question(("a", "b", "c"))
    'What do these 3 tools add?'
    """
    if len(withheld) == 1:
        return f"What does {withheld[0]} add?"
    if len(withheld) <= P.NAMED_ABLATIONS:
        return f"What do {' and '.join(withheld)} add?"
    return f"What do these {len(withheld)} tools add?"


def _delta_records(
    cells: list[tuple[dict[str, Any], dict[str, Any]]],
) -> tuple[list[dict[str, Any]], int]:
    """The comparisons worth drawing, and how many corpus/tier scopes were seen.

    Comparisons are only made between cells run over the **same corpus and
    tier**. Subtracting a hard-tier score from a simple-tier one produces a
    number that looks like a finding and is not one, so mismatched scopes are
    simply not paired. The withheld-tool set is held equal for the same reason
    everywhere except the ablation comparison itself, which is the one that
    varies it deliberately.

    Every comparison is conditional on both its cells being present. A root that
    holds no level-A floor yields no floor comparison, rather than a gap.
    """
    Key = tuple[tuple[str, str], str, str, str, tuple[str, ...]]
    by: dict[Key, dict[str, Any]] = {}
    for meta, summary in cells:
        server, level, hint, withheld = _cell_key(meta)
        by[(_scope(meta), server, level, hint, withheld)] = summary

    records: list[dict[str, Any]] = []
    scopes = sorted({k[0] for k in by})

    for scope in scopes:
        here = [k for k in by if k[0] == scope]
        servers = sorted({k[1] for k in here if k[1] != "-"})
        hints = sorted({k[3] for k in here})

        # What the server's tools add. Level A is server-independent, so its
        # cell is recorded with no server ("-") and is the floor for every one.
        # Absent from a study built on the KG axis, which cannot use it: the
        # floor must name the graph to form a legal query at all.
        for hint in hints:
            floor = by.get((scope, "-", "A", hint, ()))
            base = _rate(floor) if floor else None
            if base is None:
                continue
            named = "KG named" if hint == "tags" else "KG not named"
            for server in servers:
                # Only the un-ablated arm is the server's full toolkit.
                full = by.get((scope, server, "C", hint, ()))
                top = _rate(full) if full else None
                if top is None:
                    continue
                records.append(
                    {
                        "question": "What do the server's tools add?",
                        "context": f"{server}, {named}",
                        "from_label": "SPARQL only",
                        "to_label": "all tools",
                        "from": base,
                        "to": top,
                    }
                )

        # What the withheld tools add: the same arm with and without them.
        for server in servers:
            for hint in hints:
                full = by.get((scope, server, "C", hint, ()))
                top = _rate(full) if full else None
                if top is None:
                    continue
                named = "KG named" if hint == "tags" else "KG not named"
                ablated = sorted(
                    k for k in here if k[1:4] == (server, "C", hint) and k[4]
                )
                for key in ablated:
                    base = _rate(by[key])
                    if base is None:
                        continue
                    withheld = key[4]
                    records.append(
                        {
                            "question": _adds_question(withheld),
                            "context": f"{server}, {named}",
                            "from_label": "withheld",
                            "to_label": "all tools",
                            "from": base,
                            "to": top,
                        }
                    )

        # What naming the KG is worth, within one server, level and toolkit.
        for server, level, withheld in sorted({(k[1], k[2], k[4]) for k in here}):
            a_s = by.get((scope, server, level, "none", withheld))
            b_s = by.get((scope, server, level, "tags", withheld))
            a, b = (_rate(a_s) if a_s else None), (_rate(b_s) if b_s else None)
            if a is None or b is None:
                continue
            tools = "SPARQL only" if level == "A" else f"{server}, all tools"
            if withheld:
                tools = f"{tools} {_minus({'disabled_tools': list(withheld)})}"
            records.append(
                {
                    "question": "What is naming the KG worth?",
                    "context": tools,
                    "from_label": "KG not named",
                    "to_label": "KG named",
                    "from": a,
                    "to": b,
                }
            )

    return records, len(scopes)


def _deltas(cells: list[tuple[dict[str, Any], dict[str, Any]]]) -> list[str]:
    """Render the comparisons as aligned text lines."""
    records, scopes = _delta_records(cells)
    # Sized to the content rather than fixed: an ablation heading names the
    # tools it is about, so the widest column here depends on the run.
    q_w = max((len(str(r["question"])) for r in records), default=34)
    c_w = max((len(str(r["context"])) for r in records), default=30)
    lines = [
        f"{r['question']:<{q_w}} {r['context']:<{c_w}} "
        f"{r['from']:>5.0%} → {r['to']:>5.0%}   {r['to'] - r['from']:+.0%}"
        for r in records
    ]
    if scopes > 1:
        lines.append("")
        lines.append(
            f"({scopes} corpus/tier scopes present — comparisons are made "
            "within a scope, never across)"
        )
    return lines


# --- markdown --------------------------------------------------------------


def _pct(part: int, whole: int) -> str:
    return "—" if not whole else f"{part}/{whole} ({part / whole:.0%})"


def _tick(value: bool) -> str:
    return "✓" if value else "✗"


def _asked(root: Path, condition: str, question_id: str) -> str:
    """The question as posed, read back from what the agent was actually given.

    Taken from ``prompt.txt`` rather than the corpus, so the summary reflects
    the run it describes and needs no access to the corpus to render. The
    harness-appended CSV instruction and any KG hint are dropped — those are
    the same in every arm and are described once, above.

    Reads the *first attempt's* prompt. An earlier version looked in the
    question directory, which stopped existing when ``--repeat`` moved prompts
    down a level — so every repeated run rendered with the question text
    silently missing.
    """
    prompt = P.attempt_dir(root, question_id, condition, 1) / P.PROMPT_TXT
    if not prompt.is_file():
        return ""
    first = prompt.read_text(encoding="utf-8").split("\n\n", 1)[0]
    return " ".join(first.split())


# --- provenance in the header ----------------------------------------------
#
# A run root can hold conditions recorded at different settings — `--label` lets
# two runs of the same condition differ deliberately. So none of these may be
# read off the first condition and stated as if it held for all of them; where
# they disagree, the header says so rather than quietly reporting one.


def _distinct(metas: list[dict[str, Any]], key: str) -> list[str]:
    """Distinct values of ``key`` across conditions, in first-seen order."""
    out: list[str] = []
    for m in metas:
        value = m.get(key)
        if value in (None, ""):
            continue
        text = str(value)
        if text not in out:
            out.append(text)
    return out


def _joined(values: list[str], *, empty: str = "?") -> str:
    return " · ".join(f"`{v}`" for v in values) if values else empty


def _model(metas: list[dict[str, Any]]) -> str:
    """The exact model id, not the alias that was typed.

    ``--model opus`` is an alias that moves; a result attributed to it is not
    attributable at all. The id every episode actually reported is the headline,
    and the alias is shown only when it differs — that pairing is what makes the
    number reproducible later.
    """
    resolved = _distinct(metas, "model_resolved")
    requested = _distinct(metas, "model")
    if not resolved:
        # Never substitute the alias silently: an unresolved run is a run whose
        # model is unknown, and saying so is the point.
        return f"{_joined(requested)} — alias unresolved, no episode reported an id"
    if requested and requested != resolved:
        return f"{_joined(resolved)} (requested as {_joined(requested)})"
    return _joined(resolved)


#: ``claude --version`` prints ``2.1.226 (Claude Code)``. The product name is
#: the same on every line it could ever appear on, so it carries no information.
_PRODUCT_SUFFIX_RE = re.compile(r"\s*\([^()]*\)\s*$")


def _count(value: float) -> str:
    """Render a per-attempt average without a pointless trailing zero."""
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.1f}"


def _version(value: str) -> str:
    """The version number, without the product name ``--version`` appends.

    Trimmed only for display. ``conditions/<name>.json`` keeps whatever the
    binary actually printed — a provenance record that has been tidied no
    longer matches what the tool reported.
    """
    return _PRODUCT_SUFFIX_RE.sub("", value).strip() or value


def _attempts(metas: list[dict[str, Any]]) -> str:
    """How many times each question was run."""
    repeats = _distinct(metas, "repeat") or ["1"]
    if len(repeats) > 1:
        return " · ".join(f"`{r}`" for r in repeats) + " per question, by condition"
    n = repeats[0]
    return "1 per question (no repeats)" if n == "1" else f"{n} per question"


def _has(metas: list[dict[str, Any]], level: str) -> bool:
    return any(m.get("level") == level for m in metas)


def _conditions_section(metas: list[dict[str, Any]]) -> list[str]:
    """The conditions table and how to read it, built from what is present.

    Generated rather than written out, because which comparisons a root supports
    is a property of the root. The previous fixed text named a SPARQL-only
    control in every document, including runs that deliberately have none — and
    a control the reader is told about but cannot find is worse than no prose at
    all.
    """
    rows: list[str] = []
    for meta in sorted(metas, key=_display_key):
        if meta.get("level") == "A":
            has = (
                "one neutral query tool and nothing else, "
                "not even the server's instructions"
            )
        else:
            has = f"the {meta.get('server', '-')} toolkit"
            withheld = _withheld(meta)
            if withheld:
                has += ", without " + ", ".join(f"`{t}`" for t in withheld)
        named = "yes" if meta.get("kg_hint") == "tags" else "no"
        rows.append(f"| *{_condition(meta)}* | {has} | {named} |")

    out = [
        f"{len(rows)} condition{'s' if len(rows) != 1 else ''} "
        f"{'are' if len(rows) != 1 else 'is'} compared:",
        "",
        "| Condition | What the agent has | Graph named in the prompt |",
        "|---|---|---|",
        *rows,
        "",
    ]

    if _has(metas, "A"):
        out += [
            "*SPARQL only* is the control, so **all tools − SPARQL only** is what the",
            "server's toolkit and instructions add over a bare ability to run SPARQL.",
            "",
            "*SPARQL only* touches no server, so it is run once per corpus and tier and",
            "reused for every server compared here, rather than re-run for each. *Once*",
            "is about the server axis, not the attempts — each question is attempted as",
            "many times as **Attempts** above says, in this condition exactly as in the",
            "others.",
            "",
        ]
    else:
        out += [
            "There is no SPARQL-only floor here, deliberately. That arm has to be handed",
            "the list of graph shortnames before it can form a legal query at all, and",
            "given the list it recognises the target rather than choosing it — so it",
            "always names the graph and cannot sit on both sides of the KG axis. The",
            "full toolkit is the reference instead.",
            "",
        ]

    if any(_withheld(m) for m in metas):
        out += [
            "The ablated arms are the same runs with named tools withheld at the proxy,",
            "so **all tools − withheld** is what those tools were worth. A withheld tool",
            "is refused on call as well as hidden from the tool list, and any attempt to",
            "reach one anyway is recorded.",
            "",
            "Withholding a tool is not the same as withholding what it does: this server",
            "returns its whole graph catalogue in an ordinary error reply, which is a",
            "working replacement for the graph listing an ablation removes. Guarded arms",
            "therefore also strip graph names the agent has not already used from replies",
            "and tool descriptions, and every cut is counted below.",
            "",
        ]

    if len({m.get("kg_hint") for m in metas}) > 1:
        out += [
            "**KG named − KG not named** is what naming the graph saves, read within one",
            "toolkit.",
            "",
        ]

    return out


def render_markdown(root: Path) -> str:
    """Render the same results as a self-explaining markdown document.

    Written for someone who did not run the benchmark: the conditions are named
    in prose, and the caveats travel with the numbers rather than being supplied
    verbally afterwards.

    """
    loaded = load_conditions(root)

    if not loaded:
        return "# Benchmark results\n\nNo results found.\n"

    metas = [c.get("meta", {}) for c in loaded]
    first = metas[0]
    corpus = first.get("corpus") or {}
    n = max((c.get("summary", {}).get("n", 0) for c in loaded), default=0)

    out: list[str] = ["# Benchmark results", ""]

    # --- what was run
    out += [
        "## What was run",
        "",
        f"- **Corpus** — `{_corpus_label(corpus)}` ({n} questions)",
        f"- **Model** — {_model(metas)}",
        f"- **Effort** — {_joined(_distinct(metas, 'effort'), empty='unset')}",
        f"- **Attempts** — {_attempts(metas)}",
        f"- **Agent** — Claude Code "
        f"{_joined([_version(v) for v in _distinct(metas, 'claude_version')])}",
        f"- **Answer keys** — {first.get('reference', {}).get('engine', '?')} via "
        f"`{first.get('reference', {}).get('endpoint', '?')}`",
        "- **Execution** — strictly serial; timings are meaningless under contention",
        "",
        "Each question gives the agent a prose description and asks it to return the",
        "answer as CSV. That CSV is scored against a hand-written SPARQL query.",
        "",
    ]
    # A summary that quietly covers fewer questions than the corpus holds reads as
    # a smaller corpus, which is a different claim — so what was dropped is named
    # here, not merely absent. The terminal renderer has always done this; the
    # markdown one is the file a reader actually opens.
    merged = _imported(metas)
    if merged:
        ids = merged.get("ids") or []
        out += [
            "### Where these results came from",
            "",
            f"{len(ids)} of the questions below were **not run by this root**. Their "
            f"episodes were recorded in `{merged.get('from_root', '?')}` against corpus "
            f"`{merged.get('from_corpus', '?')}` and merged in here.",
            "",
        ]
        if merged.get("note"):
            out += [f"Why that is sound: {merged['note']}.", ""]
        out += [
            "`rescore` re-scores them against this root's own `ground_truth.json`, so the "
            "numbers below are this corpus's verdict on those answers, not the other root's.",
            "",
            "| Imported question |",
            "|---|",
        ]
        out += [f"| `{qid}` |" for qid in ids]
        out.append("")

    dropped = _excluded(metas)
    if dropped:
        out += [
            "### Questions excluded from this run",
            "",
            f"`--exclude` dropped {len(dropped)} question(s) before anything ran, so "
            "every count above and every table below covers the remainder only.",
            "",
            "| Question | Dropped by |",
            "|---|---|",
        ]
        out += [f"| `{qid}` | {reason} |" for qid, reason in dropped]
        out.append("")

    out += _conditions_section(metas)

    # --- accuracy
    repeated = any((c.get("meta", {}).get("repeat") or 1) > 1 for c in loaded)
    if repeated:
        out += [
            "## Did it get the right answer?",
            "",
            "Each question was attempted several times. *Always* counts questions",
            "that passed every attempt; *ever* counts those that passed at least",
            "once. The gap between them is flakiness — and a flaky question is",
            "usually telling you about the question, not about the server.",
            "",
            f"*Timed out* counts attempts killed at the {_deadline_prose(loaded)}",
            "having submitted nothing. Those are not wrong answers — they never reached",
            "a verdict — but they still score as non-exact, so a condition with a",
            "high count is reporting reliability as much as accuracy.",
            "",
            "| Condition | Questions | Attempts each | Always | Ever | "
            "Success rate | Flaky | Timed out |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for c in sorted(loaded, key=lambda c: _display_key(c.get("meta", {}))):
            m, s = c.get("meta", {}), c.get("summary", {})
            q = s.get("n", 0)
            out.append(
                f"| {_condition(m)} | {q} | {m.get('repeat', 1)} | "
                f"{_pct(s.get('exact', 0), q)} | "
                f"{_pct(s.get('ever_exact', s.get('exact', 0)), q)} | "
                f"{s.get('exact_rate', 0):.0%} | {s.get('flaky', 0)} | "
                f"{_timed_out(c) or chr(8212)} |"
            )
        out.append("")
    else:
        out += [
            "## Did it get the right answer?",
            "",
            "| Condition | Questions | Exact | Right order | Answered |",
            "|---|---|---|---|---|",
        ]
        for c in sorted(loaded, key=lambda c: _display_key(c.get("meta", {}))):
            m, s = c.get("meta", {}), c.get("summary", {})
            q = s.get("n", 0)
            out.append(
                f"| {_condition(m)} | {q} | {_pct(s.get('exact', 0), q)} | "
                f"{_pct(s.get('ordered_exact', 0), q)} | "
                f"{_pct(s.get('submitted', 0), q)} |"
            )
        out.append("")

    # --- effort
    out += [
        "## How hard did it have to work?",
        "",
    ]
    out += [
        "*Server time* is measured inside the server under test; *agent time* is the",
        "rest of the wall clock, which is the model thinking.",
        "",
        "| Condition | Queries | Failed queries | Distinct tools | Wall | Server | Agent |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in sorted(loaded, key=lambda c: _display_key(c.get("meta", {}))):
        m, s = c.get("meta", {}), c.get("summary", {})
        out.append(
            f"| {_condition(m)} | {s.get('queries_run', 0):.1f} | "
            f"{s.get('queries_errored', 0)} | "
            f"{len(s.get('distinct_tools', []))} | "
            f"{s.get('wall_s', 0):.0f}s | {s.get('server_s', 0):.0f}s | "
            f"{s.get('agent_s', 0):.0f}s |"
        )
    out.append("")

    # --- tools
    out += [
        "## Which tools did it actually call?",
        "",
        "A tool that is never called contributes nothing, whatever the scores say.",
        "",
        "| Condition | Tools called | Withheld |",
        "|---|---|---|",
    ]
    reached: list[tuple[str, str, int]] = []
    for c in sorted(loaded, key=lambda c: _display_key(c.get("meta", {}))):
        m, s = c.get("meta", {}), c.get("summary", {})
        calls = s.get("tool_calls", {})
        ranked = sorted(calls.items(), key=lambda kv: (-kv[1], kv[0]))
        listed = ", ".join(f"`{k}` ×{v}" for k, v in ranked) or "—"
        # Named per row, so a tool missing from the left-hand column is
        # readable as taken away rather than merely ignored.
        withheld = ", ".join(f"`{t}`" for t in _withheld(m)) or "—"
        out.append(f"| {_condition(m)} | {listed} | {withheld} |")
        for name, count in sorted((s.get("withheld_attempts") or {}).items()):
            reached.append((_condition(m), name, int(count)))
    out.append("")

    if reached:
        out += [
            "The agent reached for a withheld tool and was refused:",
            "",
            "| Condition | Tool | Attempts |",
            "|---|---|---|",
        ]
        out += [f"| {cond} | `{name}` | {n} |" for cond, name, n in reached]
        out += [
            "",
            "> Reaching for a tool is not the same as needing it, but it does show the",
            "> agent had a use in mind — which a score alone cannot show.",
            "",
        ]

    cut: list[tuple[str, str, int]] = []
    for c in sorted(loaded, key=lambda c: _display_key(c.get("meta", {}))):
        m, s = c.get("meta", {}), c.get("summary", {})
        for name, count in sorted((s.get("leaks_blocked") or {}).items()):
            cut.append((_condition(m), name, int(count)))
    if cut:
        out += [
            "The leak guard cut graph names out of a reply:",
            "",
            "| Condition | Tool | Replies cut |",
            "|---|---|---|",
            *[f"| {cond} | `{name}` | {n} |" for cond, name, n in cut],
            "",
            "> Each of these was a route back to the capability the ablation removed.",
            "> A tool here that you meant to keep as a router wants `--leak-exempt`.",
            "",
        ]

    # --- misses
    misses = [
        (m, q)
        for c in loaded
        for m in [c.get("meta", {})]
        for q in c.get("questions", [])
        if q.get("diagnosis")
    ]
    if misses:
        out += ["## Why the misses missed", ""]
        out += ["| Condition | Question | Diagnosis |", "|---|---|---|"]
        for m, q in misses:
            out.append(f"| {_condition(m)} | `{q.get('id')}` | {q['diagnosis']} |")
        out += [
            "",
            "> Rows are compared whole, so an answer that finds the right rows and",
            "> differs on a single field scores the same zero as a failed query.",
            "> Read those as a question the prompt underdetermines, not as a",
            "> capability gap.",
            "",
        ]

    # --- deltas
    records, scopes = _delta_records(
        [(c.get("meta", {}), c.get("summary", {})) for c in loaded]
    )
    if records:
        out += [
            "## What made a difference",
            "",
            "| Question | Setting | | | Change |",
            "|---|---|---|---|---|",
        ]
        for r in records:
            out.append(
                f"| {r['question']} | {r['context']} | "
                f"{r['from_label']} {r['from']:.0%} | "
                f"{r['to_label']} {r['to']:.0%} | "
                f"**{r['to'] - r['from']:+.0%}** |"
            )
        out.append("")
        if scopes > 1:
            out += [
                f"> {scopes} corpus/tier scopes are present. Comparisons are made",
                "> within a scope, never across.",
                "",
            ]

    if 0 < n < 10:
        out += [
            f"> **Read the differences with care.** With {n} questions per condition,",
            f"> accuracy moves in steps of {1 / n:.0%}, so a single question flipping",
            "> swings a difference by that much. On a corpus this size the effort",
            "> columns are the reliable signal; the accuracy columns need more",
            "> questions to mean much.",
            "",
        ]

    # --- question by question
    #
    # The aggregates hide which question moved. With a handful of questions per
    # cell that is most of the information, so every question gets its own
    # table showing how each condition handled it.
    by_question: dict[str, list[dict[str, Any]]] = {}
    for c in loaded:
        for q in c.get("questions", []):
            by_question.setdefault(str(q.get("id", "?")), []).append(
                {"cell": c, "q": q}
            )

    if by_question:
        out += [
            "## Question by question",
            "",
            "Which question moved is invisible in the aggregates, and on a small",
            "corpus it is most of the information.",
            "",
        ]
        for qid, entries in sorted(by_question.items()):
            out += [f"### `{qid}`", ""]

            tags: list[str] = next(
                (e["q"]["tags"] for e in entries if e["q"].get("tags")), []
            )
            asked = next(
                (
                    a
                    for e in entries
                    if (a := _asked(root, str(e["cell"]["_dir"]), qid))
                ),
                "",
            )
            if asked:
                out += [f"> {asked}", ""]
            if tags:
                answer_in = ", ".join(f"`{t}`" for t in tags)
                out += [f"Answered by {answer_in}.", ""]

            if any(int(e["q"].get("runs", 1) or 1) > 1 for e in entries):
                out += [
                    "Every column is a **per-attempt average**: *Exact* counts "
                    "attempts that matched, and *Order*, *F1*, *Queries*, "
                    "*Tools*, *Wall* and *Server* are means over the same "
                    "attempts. *Order* ticks only if every attempt matched.",
                    "",
                ]
            out += [
                "| Condition | Exact | Order | F1 | Queries | Tools called | "
                "Wall | Server | Notes |",
                "|---|---|---|---|---|---|---|---|---|",
            ]
            # fall through; each row decides its own Exact cell
            # Same order as the aggregate tables: the control first, then
            # each server, so a row can be compared straight down the column.
            for e in sorted(
                entries, key=lambda e: _display_key(e["cell"].get("meta", {}))
            ):
                q, meta = e["q"], e["cell"].get("meta", {})
                cmp_ = q.get("comparison") or {}
                norm = cmp_.get("normalized", {})
                metrics = q.get("metrics", {})
                timing = q.get("timing", {})

                if q.get("skipped"):
                    out.append(
                        f"| {_condition(meta)} | — | — | — | — | — | — | — | "
                        f"{q.get('error', 'skipped')} |"
                    )
                    continue

                # Every cell in the row is a per-attempt aggregate. `comparison`
                # and `metrics` describe attempt 1 alone, so reading the row off
                # them put a first-attempt F1 beside an all-attempt tally and an
                # all-attempt mean wall clock. Fall back to them only for trees
                # written before the aggregates were stored.
                calls = q.get("mean_tool_calls") or metrics.get("tool_calls", {})
                ranked = sorted(calls.items(), key=lambda kv: (-kv[1], kv[0]))
                listed = ", ".join(f"`{k}` ×{_count(v)}" for k, v in ranked) or "—"
                runs = int(q.get("runs", 1) or 1)
                blocked = int(q.get("blocked", 0) or 0)
                # Episodes that produced a measurement. Older trees have no
                # such key and had no notion of blocking, so they are all runs.
                attempted = int(q.get("attempted", runs) or 0)

                note = q.get("diagnosis") or q.get("error") or ""
                if blocked:
                    # The rates exclude blocked episodes, so the row must say
                    # they happened — otherwise the reader sees a denominator
                    # that silently shrank.
                    reason = q.get("blocked_reason")
                    note = (
                        f"{blocked} of {runs} never reached the tools"
                        + (f" ({reason})" if reason else "")
                        + (f"; {note}" if note else "")
                    )

                f1 = q.get("f1", norm.get("f1", 0.0))
                ordered = q.get("ordered_exact", norm.get("ordered_exact", False))
                ran = q.get("mean_queries", metrics.get("queries_run", 0))
                # Under repeats the tally is the point: "2/3" says something a
                # tick cannot. The denominator is what ran, matching the rates.
                if not attempted:
                    exact_cell = "—"
                elif attempted > 1:
                    exact_cell = f"{q.get('exact_count', 0)}/{attempted}" + (
                        " ⚠" if q.get("flaky") else ""
                    )
                else:
                    exact_cell = _tick(bool(q.get("exact_count", 0)))
                out.append(
                    f"| {_condition(meta)} "
                    f"| {exact_cell} "
                    f"| {_tick(bool(ordered))} "
                    f"| {f1:.2f} "
                    f"| {_count(ran)} "
                    f"| {listed} "
                    f"| {timing.get('wall_s', 0):.0f}s "
                    f"| {timing.get('server_s', 0):.0f}s "
                    f"| {note} |"
                )
            out.append("")

            ref_s = next(
                (
                    e["q"].get("timing", {}).get("reference_s")
                    for e in entries
                    if e["q"].get("timing", {}).get("reference_s")
                ),
                None,
            )
            if ref_s:
                out += [
                    f"_The answer key itself runs in {ref_s:.1f}s — the floor any "
                    "agent query is judged against._",
                    "",
                ]

    # --- where the detail lives
    out += [
        "## Where the detail is",
        "",
        "| Condition folder | Condition |",
        "|---|---|",
    ]
    for c in sorted(loaded, key=lambda c: _display_key(c.get("meta", {}))):
        out.append(f"| `{c['_dir']}/` | {_condition(c.get('meta', {}))} |")
    out += [
        "",
        "Results are organised by **question**, not by condition:",
        "",
        "```",
        "<question>_results/",
        "  ground_truth.csv          expected rows",
        "  ground_truth.json         endpoint, engine, the answer key, its runtime",
        "  summary.csv               this question across every condition",
        "  <condition>/",
        "    result.json             the scored comparison, all attempts",
        "    attempt-1/",
        "```",
        "",
        "so `ground_truth.csv` can be diffed straight against any attempt's",
        "`answer.csv`. Each attempt directory holds:",
        "",
        "| File | Contents |",
        "|---|---|",
        "| `prompt.txt` | exactly what the agent was asked |",
        "| `answer.csv` | what it submitted |",
        "| `calls.json` | every tool call, timed — the metrics come from here |",
        "| `agent.json` | the agent's own transcript |",
        "| `command.txt` | the invocation, re-runnable **in place** (it embeds absolute log paths) |",
        "",
        "_Generated by `okn-benchmark report --markdown`._",
        "",
    ]

    return "\n".join(out)


# --- summary tables --------------------------------------------------------

#: Columns of both summary CSVs. One row per question x condition x attempt, so
#: a flaky question shows as several rows rather than being averaged away.
SUMMARY_COLUMNS = [
    "question",
    "tier",
    "condition",
    "server",
    "tools",
    "kg_hint",
    "attempt",
    "attempts_total",
    # Without this a blocked episode reads as exact=False, f1=0.0 — and anyone
    # averaging the CSV reintroduces the misattribution the scorer removed.
    "blocked",
    "exact",
    "ordered",
    "f1",
    "queries",
    "tools_called",
    "wall_s",
    "server_s",
    "notes",
]


def _summary_rows(root: Path) -> list[dict[str, Any]]:
    """One row per question x condition x attempt, across the whole runs tree.

    Conditions come out in the same order they are shown in, rather than in
    whatever order their filenames sort in. A spreadsheet is where these get
    read side by side with the report, and two orderings for one set of cells
    is a needless thing to have to reconcile.
    """
    rows: list[dict[str, Any]] = []
    for payload in sorted(
        load_conditions(root), key=lambda c: _display_key(c.get("meta", {}))
    ):
        meta = payload.get("meta", {})
        condition = str(payload["_dir"])
        for q in payload.get("questions", []):
            attempts = q.get("attempts") or []
            if not attempts:
                rows.append(
                    {
                        "question": q.get("id"),
                        "tier": q.get("tier"),
                        "condition": condition,
                        "server": meta.get("server"),
                        "tools": _tools_column(meta),
                        "kg_hint": meta.get("kg_hint"),
                        "attempt": "",
                        "attempts_total": 0,
                        "blocked": "",
                        "exact": "",
                        "ordered": "",
                        "f1": "",
                        "queries": "",
                        "tools_called": "",
                        "wall_s": "",
                        "server_s": "",
                        "notes": q.get("error") or "skipped",
                    }
                )
                continue
            for a in attempts:
                metrics = a.get("metrics", {})
                calls = metrics.get("tool_calls", {})
                blocked = bool(a.get("blocked"))
                note = a.get("diagnosis") or a.get("error") or ""
                if blocked:
                    note = a.get("blocked_reason") or "never reached the tools"
                rows.append(
                    {
                        "question": q.get("id"),
                        "tier": q.get("tier"),
                        "condition": condition,
                        "server": meta.get("server"),
                        "tools": _tools_column(meta),
                        "kg_hint": meta.get("kg_hint"),
                        "attempt": a.get("index"),
                        "attempts_total": q.get("runs", len(attempts)),
                        "blocked": blocked,
                        "exact": a.get("exact"),
                        "ordered": a.get("ordered_exact"),
                        "f1": a.get("f1"),
                        "queries": metrics.get("queries_run", 0),
                        "tools_called": " ".join(
                            f"{k}x{v}"
                            for k, v in sorted(calls.items(), key=lambda kv: -kv[1])
                        ),
                        "wall_s": a.get("timing", {}).get("wall_s"),
                        "server_s": a.get("timing", {}).get("server_s"),
                        "notes": note,
                    }
                )
    return rows


def write_summaries(root: Path) -> bool:
    """Write the scannable CSV tables: one per question, and one overall.

    CSV rather than only JSON because these are for reading and for pasting
    into a spreadsheet — the same reason ground truth is written as CSV.

    Returns whether anything was written. A frozen root is left alone: this is
    the single check that makes ``report`` read-only on published results, since
    every command regenerates these tables on the way past. Callers say so,
    rather than letting a reader assume the files match the tables just printed.
    """
    if P.frozen_reason(root) is not None:
        return False

    rows = _summary_rows(root)
    if not rows:
        return False

    write_csv(rows, SUMMARY_COLUMNS, P.run_summary_csv(root))
    by_question: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_question.setdefault(str(row["question"]), []).append(row)
    for qid, qrows in by_question.items():
        write_csv(qrows, SUMMARY_COLUMNS, P.question_summary_csv(root, qid))
    return True
