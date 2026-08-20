"""``okn-benchmark`` — the command line.

Subcommands, in the order you would use them:

``corpus list``   what is in a corpus, and which tiers it has
``reference``     run the answer keys to build ground truth (no server, no model)
``probe``         what the agent sees at each level (no model)
``selfcheck``     submit the answer keys through the harness; must score 1.0
``run``           one cell of the matrix
``report``        scored tables and the ablation deltas
``rescore``       re-judge recorded answers after a scorer change (no model)
``freeze``        close a runs root to further writes once it is published

The first four cost no model tokens and catch nearly everything that can go
wrong, which is why they come first.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from . import (
    graphs,
    leaks,
    paths,
    profiles,
    reference,
    report,
    rescore,
    runner,
)
from .corpus import Corpus, CorpusError, dropped_by
from .corpus import load as load_corpus
from .endpoint import ENGINE, FEDERATION_ENDPOINT
from .profiles import ProfileError
from .proxy import (
    LEVEL_NAMES,
    LEVELS,
    SUBMIT_TOOL,
    Level,
    instructions_for,
    preamble,
    tools_for,
)
from .results import Attempt, CellResult, QuestionResult, parse_csv
from .rqfile import RqRecord
from .runner import RunnerError
from .score import DEFAULT_PRECISION, NUMERIC_REL_TOL, compare
from .upstream import UpstreamError, connect


def _corpus(args: argparse.Namespace) -> Corpus:
    return load_corpus(args.corpus)


def _refuse_if_frozen(root: Path, what: str) -> None:
    """Stop a command that would write into a published runs root.

    Results are generated as well as recorded — ``README.md``, ``summary.csv``
    and, under ``rescore``, every ``result.json``. A published root is therefore
    one mistyped ``--out`` away from being rewritten, and the damage is silent.
    """
    reason = paths.frozen_reason(root)
    if reason is None:
        return
    raise SystemExit(
        f"{root} is frozen, so {what} would not be safe:\n"
        f"  {reason}\n\n"
        f"Write to a new --out root, or delete {paths.frozen_marker(root)} "
        "to unfreeze it."
    )


def _refs(
    corpus: Corpus,
    args: argparse.Namespace,
    records: list[RqRecord] | None = None,
) -> reference.ReferenceSet:
    """Load the cached ground truth, refusing it if the answer keys have moved."""
    path = reference.cache_path(corpus)
    refs = reference.load(path)
    if refs is None:
        raise SystemExit(
            f"No ground truth for this corpus yet ({path}).\n"
            f"Run:  okn-benchmark reference --corpus {args.corpus}"
        )
    # Ground truth is only valid for the queries that produced it. Scoring
    # against rows from an older answer key looks like a model regression, so
    # refuse rather than warn.
    stale: list[str] = refs.stale_for(records) if records is not None else []
    if stale:
        raise SystemExit(
            "The answer key has changed since this ground truth was built for: "
            + ", ".join(stale)
            + "\nScoring against the old rows would look like a model regression.\n"
            f"Rebuild:  okn-benchmark reference --corpus {args.corpus}"
        )
    return refs


# --- corpus ----------------------------------------------------------------


def cmd_corpus_list(args: argparse.Namespace) -> int:
    """Print the records and the tiers found.

    Shows the same selection ``run`` would take, so ``--exclude`` can be checked
    against a corpus before it is spent on a sweep.
    """
    c = _corpus(args)
    records = c.select(tier=args.tier, limit=args.limit, exclude=args.exclude)
    shown = (
        f"{len(records)} of {len(c.records)}"
        if len(records) != len(c.records)
        else str(len(c.records))
    )
    print(f"{shown} records in {c.root}")
    if c.ref:
        print(f"  git ref: {c.ref}")
    tiers = ", ".join(f"{t or '(none)'} ({n})" for t, n in c.tiers().items())
    print(f"  tiers: {tiers}   (whole corpus)")
    print()
    for r in records:
        summary = r.summary if len(r.summary) <= 68 else r.summary[:65] + "..."
        print(f"  {r.id:<34} {r.tier or '-'!s:<8} {','.join(r.tags):<18} {summary}")
    return 0


# --- reference -------------------------------------------------------------


def cmd_reference(args: argparse.Namespace) -> int:
    """Run the answer keys and cache the rows."""
    c = _corpus(args)
    records = c.select(tier=args.tier, limit=args.limit, exclude=args.exclude)
    print(f"Running {len(records)} answer keys against {FEDERATION_ENDPOINT}")
    print(f"  engine: {ENGINE}   (serial; timings are part of the result)\n")

    refs = asyncio.run(reference.build(records, timeout=args.timeout))
    for r in sorted(refs.results.values(), key=lambda r: r.id):
        mark = "ok  " if r.ok else "FAIL"
        detail = f"{r.row_count:>6} rows  {r.elapsed_s:>6.2f}s"
        print(f"  {mark} {r.id:<34} {detail}  {r.error or ''}")

    path = reference.save(refs, reference.cache_path(c))
    print(f"\n  {len(refs.passed)}/{len(refs.results)} usable — cached to {path}")
    return 0 if not refs.failed else 1


# --- probe -----------------------------------------------------------------

#: Words short enough to be shared by any two English sentences. The audit
#: compares vocabularies, and without a floor every tool looks like every other.
_MIN_TOKEN = 4

#: Above this share, withholding a tool does not withhold what it does, and the
#: ablation will read as "the tool was worthless" when it means "the leak won".
_LEAK_ALARM = 0.25

_TOKEN = re.compile(rf"\b\w{{{_MIN_TOKEN},}}\b")


def _sample_args(tool: Any, graph: str) -> dict[str, Any]:
    """Plausible arguments for calling ``tool`` once, from its own schema.

    The audit has to actually invoke a tool to see what it returns. Required
    string parameters are filled with a graph name, or the parameter's own name
    as a last resort — enough to get a representative reply out of the tools
    that take a graph, and to get a usable error out of the ones that do not.
    """
    schema = tool.inputSchema or {}
    props = schema.get("properties") or {}
    out: dict[str, Any] = {}
    for name in schema.get("required") or []:
        spec = props.get(name) or {}
        if spec.get("type") == "string":
            out[name] = graph if "graph" in name.lower() else name
        elif spec.get("type") in ("integer", "number"):
            out[name] = 1
        elif spec.get("type") == "boolean":
            out[name] = False
        elif spec.get("type") == "array":
            out[name] = [graph]
        else:
            out[name] = graph
    return out


async def _audit(up: Any, withheld: tuple[str, ...], graph: str) -> int:
    """Report how much of the withheld tools' content survives elsewhere.

    Withholding a tool only withholds what it *does* if no surviving tool
    returns the same material. Measured rather than assumed: ``route_query`` and
    ``list_graphs`` each hand back more than half of ``get_schema``'s vocabulary
    in a 145KB reply, so ablating ``get_schema`` alone measures almost nothing.

    Vocabulary overlap is a blunt instrument — it counts shared words, not
    shared meaning — but it is directional and it is free, which is what a
    pre-flight check has to be.
    """
    by_name = {t.name: t for t in up.tools}

    async def vocab(name: str) -> set[str] | None:
        tool = by_name.get(name)
        if tool is None:
            return None
        try:
            reply = await up.call(name, _sample_args(tool, graph))
        except Exception:
            return None
        text = "\n".join(getattr(b, "text", "") or "" for b in (reply.content or []))
        return set(_TOKEN.findall(text.lower()))

    print(f"\nleak audit (sample graph: {graph})")
    worst = 0.0
    for name in withheld:
        target = await vocab(name)
        if not target:
            print(f"  {name}: could not be called for a sample; not audited")
            continue
        rows: list[tuple[float, str, int]] = []
        for other in sorted(by_name):
            if other in withheld:
                continue
            got = await vocab(other)
            if not got:
                continue
            share = len(target & got) / len(target)
            if share:
                rows.append((share, other, len(got)))
        print(f"  {name} ({len(target)} tokens) is still reachable from:")
        if not rows:
            print("    nothing — this ablation actually removes it")
        for share, other, size in sorted(rows, reverse=True)[:5]:
            mark = "  <-- LEAK" if share >= _LEAK_ALARM else ""
            print(f"    {other:<22} {share:>5.0%}  ({size} tokens){mark}")
            worst = max(worst, share)

    if worst >= _LEAK_ALARM:
        print(
            f"\n  WARNING: up to {worst:.0%} of a withheld tool's content survives.\n"
            "  Withhold the tools above too, or the arm scores like the full\n"
            "  toolkit and reads as though the tool were worthless."
        )
        return 1
    print("\n  no surviving tool substantially reproduces a withheld one")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    """Show what the agent sees at each level. No model involved."""
    withheld = _withheld(args)

    async def go() -> int:
        code = 0
        profile = profiles.load(args.profile)
        print(f"profile: {profile.name}  ({profile.describe()})")
        async with connect(profile) as up:
            print(
                f"upstream: {len(up.tools)} tools, "
                f"{len(up.instructions)} chars of instructions, "
                f"serverInfo={up.server_info}"
            )
            print("  (serverInfo.version is the MCP SDK's, never the server's build)\n")
            if withheld:
                served = {t.name for t in up.tools}
                unknown = [n for n in withheld if n not in served]
                print(f"  withholding: {', '.join(withheld)}")
                if unknown:
                    print(f"  NOT SERVED:  {', '.join(unknown)}  <- `run` refuses this")
                    # Non-zero as well as loud. This is the check that runs
                    # before a sweep is paid for, so a name that withholds
                    # nothing has to fail, not merely print.
                    code = 1
                # What the surviving toolkit gives away on its own, before the
                # agent asks anything. Free to check, and it decided a whole
                # question in one recorded run.
                bare = tools_for("C", up, disabled=frozenset(withheld))
                exposed: set[str] = set()
                for t in bare:
                    exposed |= leaks.find(
                        (t.description or "") + json.dumps(t.inputSchema)
                    )
                if exposed:
                    print(
                        f"  descriptions name {len(exposed)} graph(s): "
                        f"{', '.join(sorted(exposed))}"
                    )
                    print("  leak guard: on -> redacted before the agent sees them")
                else:
                    print("  descriptions name no graphs")

                # The footgun in the guard's default: it is on whenever anything
                # is withheld, so a discovery tool you deliberately KEPT would
                # have its graph names cut. Predicted here rather than found in
                # the results, because the results would just look bad.
                kept_discovery = sorted(
                    t.name
                    for t in bare
                    if t.name not in withheld
                    and leaks.find((t.description or "") + json.dumps(t.inputSchema))
                )
                if kept_discovery:
                    named = " ".join(f"--leak-exempt {n}" for n in kept_discovery)
                    print(
                        f"  NOTE: the guard will also cut graph names from replies by "
                        f"{', '.join(kept_discovery)}."
                    )
                    print(f"        If you meant to keep those, add: {named}")
                print()
            for lvl, name in LEVEL_NAMES.items():
                tools = tools_for(
                    lvl, up, disabled=frozenset(withheld), guard=bool(withheld)
                )
                instr = instructions_for(lvl, up)
                names = [t.name for t in tools]
                shown = (
                    ", ".join(names)
                    if len(names) <= 6
                    else ", ".join(names[:5]) + f", ... +{len(names) - 5} more"
                )
                print(f"  {name:>11}: {len(tools):>2} tools   {shown}")
                print(
                    f"               instructions: "
                    f"{len(instr)} chars" + ("" if instr else "   (stripped)")
                )
            print(
                f"\n  sparql-only preamble: {len(preamble())} chars, "
                f"{len(graphs.shortnames())} shortnames, digest {graphs.digest()}"
            )
            print(
                "  sparql-only must be byte-identical across every profile — "
                "that is what makes it a control."
            )
            if withheld and getattr(args, "leak_audit", False):
                code = max(code, await _audit(up, withheld, args.audit_graph))
        return code

    return asyncio.run(go())


# --- selfcheck -------------------------------------------------------------


def cmd_selfcheck(args: argparse.Namespace) -> int:
    """Score the answer keys against themselves through the real scoring path.

    Proves the scoring adjustments are wired correctly. It must score 1.0 on
    every question — including the ones with computed decimals and IRIs, which
    are exactly the cases the adjustments exist for.
    """
    c = _corpus(args)
    records = c.select(tier=args.tier, limit=args.limit, exclude=args.exclude)
    refs = _refs(c, args, records)

    failures = 0
    for r in records:
        rows = refs.rows_for(r.id)
        if rows is None:
            print(f"  skip {r.id:<34} no usable answer key")
            continue
        cmp_ = compare(rows, list(rows), precision=args.precision)
        ok = cmp_.normalized.exact and cmp_.normalized.ordered_exact
        failures += not ok
        note = "" if cmp_.iri_normalized else "  (IRI collision → strict only)"
        print(
            f"  {'ok  ' if ok else 'FAIL'} {r.id:<34} "
            f"exact={cmp_.normalized.exact} ordered={cmp_.normalized.ordered_exact}"
            f"{note}"
        )

    print(f"\n  {'PASS' if not failures else 'FAIL'}: {failures} failing")
    return 1 if failures else 0


# --- run -------------------------------------------------------------------

#: Settings that define what a condition measured. Two runs sharing a folder
#: must agree on all of them, or the folder holds a mixture and its aggregate
#: means nothing.
_IDENTITY = (
    "level",
    "kg_hint",
    "server",
    "model",
    "effort",
    "tier",
    "repeat",
    "excluded",
    "disabled_tools",
    "leak_guard",
)


def _withheld(args: argparse.Namespace) -> tuple[str, ...]:
    """The tools this run withholds, sorted and deduplicated.

    Sorted because the value reaches three places that must agree: the folder
    name, the condition record, and the proxy command line that ``--resume``
    compares byte for byte.
    """
    return tuple(sorted(set(getattr(args, "without_tool", None) or ())))


async def _check_withheld(profile: profiles.Profile, withheld: tuple[str, ...]) -> None:
    """Refuse names the server under test does not actually serve.

    A typo here is the worst way this feature can fail: it withholds nothing,
    the arm scores like the full toolkit, and the run reports with confidence
    that the tool was worth zero. Checked against the live server before a
    single token is spent, in the same spirit as ``--exclude``, where a pattern
    matching nothing is an error rather than a warning.
    """
    async with connect(profile) as up:
        served = {t.name for t in up.tools}
    unknown = [name for name in withheld if name not in served]
    if unknown:
        raise SystemExit(
            f"{profile.name} does not serve: " + ", ".join(unknown) + "\n"
            "Withholding a tool the server never had would measure nothing.\n\n"
            "It serves:\n  " + "\n  ".join(sorted(served))
        )


def _identity_value(meta: dict[str, Any], key: str) -> Any:
    """One identity field, in the form two runs are compared on.

    ``excluded`` carries a reason string written for the reader. Two runs that
    withheld the same questions measured the same thing however that reason is
    worded, so only the ids take part.
    """
    value = meta.get(key)
    if key == "excluded":
        return sorted(str(e.get("id")) for e in value or [])
    return value


def _guard_collision(
    root: Path, condition: str, meta: dict[str, Any], *, force: bool
) -> None:
    """Refuse to write into a condition folder that measured something else.

    The folder name is derived from level, server and KG hint, so two runs that
    differ only in ``--effort`` or ``--model`` would land in the same place and
    silently blend. Name the first disagreement rather than merging.
    """
    existing = paths.condition_json(root, condition)
    if force or not existing.is_file():
        return
    try:
        before = json.loads(existing.read_text(encoding="utf-8")).get("meta", {})
    except ValueError:
        return

    differing = [
        f"{k}: {_identity_value(before, k)!r} -> {_identity_value(meta, k)!r}"
        for k in _IDENTITY
        if _identity_value(before, k) != _identity_value(meta, k)
    ]
    if differing:
        raise SystemExit(
            f"{condition!r} already holds a run with different settings:\n  "
            + "\n  ".join(differing)
            + "\n\nUse --label NAME to keep them apart, or --force to replace."
        )


def cmd_run(args: argparse.Namespace) -> int:
    """Run one cell of the matrix: a level and a KG-hint mode over a corpus."""
    # First, before the corpus is fetched or the endpoint is touched. Writing to
    # a published root is not a thing to discover after everything else passed.
    out_root = Path(args.out)
    _refuse_if_frozen(out_root, "recording a run there")

    level: Level = LEVELS[args.tools]
    if level == "C" and not args.profile:
        raise SystemExit(
            "--tools all-tools needs --profile (sparql-only is server-independent)"
        )
    if level == "A" and args.kg_hint == "none":
        # Not part of the design. The sparql-only preamble must list the valid
        # shortnames for any legal query to be formed, and given that list the
        # agent recognises the target rather than selecting it: across 72
        # recorded episodes its first query hit the target 59 times with no
        # exploration at all. The cell measured name recognition.
        raise SystemExit(
            "sparql-only always names the KG: given the shortname list it needs "
            "to address the endpoint at all, the agent recognises the target "
            "graph rather than choosing one.\n"
            "  Measured: the first graph queried was the target in 59/72 "
            "episodes, after 0.0 exploratory calls.\n\n"
            "Run sparql-only with --kg-hint tags. The KG-hint axis applies to "
            "--tools all-tools, where the agent does choose the graph."
        )

    withheld = _withheld(args)
    exempt = tuple(sorted(set(getattr(args, "leak_exempt", None) or ())))
    if exempt and not withheld:
        raise SystemExit(
            "--leak-exempt only means something alongside --without-tool: the "
            "leak guard is what it exempts a tool from, and the guard only runs "
            "when an ablation has something to protect."
        )
    if withheld and level == "A":
        raise SystemExit(
            "--without-tool applies to --tools all-tools. The sparql-only floor "
            "is a fixed control: its one tool is what makes it comparable across "
            "servers, so there is nothing in it to ablate."
        )
    if SUBMIT_TOOL in withheld:
        raise SystemExit(
            f"--without-tool cannot withhold {SUBMIT_TOOL}. It is the answer "
            "channel, not one of the server's tools — an episode with no way to "
            "submit measures nothing."
        )

    c = _corpus(args)
    records = c.select(tier=args.tier, limit=args.limit, exclude=args.exclude)
    refs = _refs(c, args, records)

    profile = profiles.load(args.profile) if args.profile else None
    if withheld and profile is not None:
        asyncio.run(_check_withheld(profile, withheld))

    out_root.mkdir(parents=True, exist_ok=True)

    # The folder name comes from the flags, not from the caller, so the two
    # cannot disagree.
    condition = args.label or paths.condition_name(
        level=level,
        server=profile.name if profile else None,
        kg_hint=args.kg_hint,
        disabled_tools=withheld,
    )

    meta: dict[str, Any] = {
        "condition": condition,
        "corpus": {"source": c.source, "root": str(c.root), "ref": c.ref},
        "tier": args.tier,
        # Named, not merely absent: a corpus of thirteen with one question
        # withheld is a different claim from a corpus of twelve, and every
        # rendered report carries this beside the counts.
        "excluded": [
            {"id": question_id, "reason": f"excluded by --exclude {pattern}"}
            for question_id, pattern in dropped_by(
                c.select(tier=args.tier), args.exclude or []
            )
        ],
        "repeat": args.repeat,
        "level": level,
        # Tools the server serves but this arm was not given. Empty in an
        # un-ablated run, so every condition recorded before this existed reads
        # back the same way.
        "disabled_tools": list(withheld),
        # Whether the harness enforced the ablation against back doors, and what
        # it was told to let through. Part of a condition's identity: a guarded
        # arm and an unguarded one measured different things.
        "leak_guard": {"active": bool(withheld), "exempt": list(exempt)},
        "kg_hint": args.kg_hint,
        "server": profile.name if profile else "-",
        "profile": profile.as_dict() if profile else None,
        "model": args.model,
        "effort": args.effort,
        # Filled from the first episode: `--model opus` is an alias that
        # drifts, so the alias alone does not identify what ran.
        "model_resolved": None,
        "claude_version": runner.claude_version(),
        "reference": {"endpoint": refs.endpoint, "engine": refs.engine},
        "scoring": {
            "precision_digits": args.precision,
            "numeric_rel_tol": NUMERIC_REL_TOL,
        },
        "level_a_preamble": preamble() if level == "A" else None,
        "graphs_digest": graphs.digest(),
        "serial": True,
    }

    _guard_collision(out_root, condition, meta, force=args.force)

    print(
        f"condition: {condition}"
        + (f"   model={args.model}" if args.model else "")
        + (f" effort={args.effort}" if args.effort else "")
    )
    each = f" x{args.repeat}" if args.repeat > 1 else ""
    print(f"  {len(records)} questions{each}, serial, -> {out_root}")
    if meta["excluded"]:
        named = ", ".join(str(e["id"]) for e in meta["excluded"])
        print(f"  excluded: {named}")
    if withheld:
        print(f"  withheld: {', '.join(withheld)}")
        note = f", except {', '.join(exempt)}" if exempt else ""
        print(f"  leak guard: on{note} (graph names the agent has not used are cut)")
    if args.resume:
        print("  resume: attempts already recorded under --out will be reused")
    print()

    questions: list[QuestionResult] = []
    for record in records:
        ref_rows = refs.rows_for(record.id)
        ref_result = refs.results.get(record.id)
        if ref_rows is None:
            print(f"  skip {record.id:<34} no usable answer key")
            questions.append(
                QuestionResult(
                    id=record.id,
                    tier=record.tier,
                    tags=record.tags,
                    skipped=True,
                    error="no ground truth",
                )
            )
            continue

        cell_dir = paths.cell_dir(out_root, record.id, condition)
        attempts: list[Attempt] = []
        reused = 0
        for i in range(1, args.repeat + 1):
            # One directory per attempt, so a flaky question's episodes can be
            # compared side by side rather than overwriting each other.
            a_dir = paths.attempt_dir(out_root, record.id, condition, i)
            run = asyncio.run(
                runner.run_once(
                    record,
                    level=level,
                    profile_path=profile.path if profile else None,
                    out_dir=a_dir,
                    model=args.model,
                    kg_hint=args.kg_hint,
                    effort=args.effort,
                    timeout=args.agent_timeout,
                    max_turns=args.max_turns,
                    resume=args.resume,
                    disabled_tools=withheld,
                    leak_exempt=exempt,
                )
            )
            if meta["model_resolved"] is None and run.model_resolved:
                meta["model_resolved"] = run.model_resolved

            metrics = _read_metrics(a_dir / paths.CALLS_JSON)
            csv_path = a_dir / paths.ANSWER_CSV
            comparison = None
            if csv_path.exists():
                rows = parse_csv(csv_path.read_text(encoding="utf-8"))
                comparison = compare(ref_rows, rows, precision=args.precision)

            server_s = float(metrics.get("server_time_s", 0.0))
            attempt = Attempt(
                index=i,
                comparison=comparison,
                metrics=metrics,
                wall_s=run.wall_s,
                agent_s=round(max(run.wall_s - server_s, 0.0), 2),
                error=run.error or (None if comparison else "no CSV submitted"),
            )
            attempts.append(attempt)
            reused += 1 if run.resumed else 0

            if args.repeat > 1:
                mark = (
                    "ok  " if attempt.exact else ("~   " if attempt.f1 > 0 else "FAIL")
                )
                print(
                    f"    {mark} run {i}/{args.repeat:<3} f1={attempt.f1:.2f} "
                    f"queries={metrics.get('queries_run', 0)} "
                    f"wall={attempt.wall_s:.0f}s"
                    + ("  [resumed]" if run.resumed else "")
                    + (f"  [{attempt.error}]" if attempt.error else "")
                )

        q = QuestionResult(
            id=record.id,
            tier=record.tier,
            tags=record.tags,
            attempts=attempts,
            reference_s=ref_result.elapsed_s if ref_result else 0.0,
        )
        questions.append(q)
        cell_dir.mkdir(parents=True, exist_ok=True)
        (cell_dir / paths.RESULT_JSON).write_text(
            json.dumps(q.as_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        mark = "ok  " if q.always_exact else ("~   " if q.ever_exact else "FAIL")
        tally = f"{q.exact_count}/{q.runs} exact" if q.runs > 1 else f"f1={q.f1:.2f}"
        print(
            f"  {mark} {record.id:<34} {tally} "
            f"tools={len(q.metrics.get('tools_used', []))} "
            f"queries={q.metrics.get('queries_run', 0)} "
            f"wall={q.wall_s:.0f}s (server {q.server_s:.0f}s)"
            + (f"  [{reused}/{len(attempts)} resumed]" if reused else "")
            + ("  [FLAKY]" if q.flaky else "")
            + (
                f"  [{q.attempts[0].error}]"
                if q.attempts and q.attempts[0].error
                else ""
            )
        )
        # A miss says nothing on its own: row-level matching zeroes an answer
        # that found the right rows and one wrong field exactly as hard as a
        # failed query. Say which it was, while the run is in front of you.
        if q.diagnosis:
            print(f"       {q.diagnosis}")
        # A blocked episode is a harness failure, not a model one. Say so while
        # the run is in front of you, or it reads as the server underperforming.
        if q.note:
            print(f"       {q.note}")

    cell = CellResult(meta=meta, questions=questions)
    cell.dump(paths.condition_json(out_root, condition))

    # A results folder that cannot be read without an external, transient cache
    # is not a record of anything. Ship the ground truth with it: the rows
    # scored against, the answer key that produced them, and its timing.
    reference.save_for(refs, records, out_root)
    report.write_summaries(out_root)

    s = cell.summary()
    if s.get("n"):
        line = (
            f"\n  always exact {s['exact']}/{s['n']}"
            f"   mean rate {s['exact_rate']:.0%}"
            f"   mean F1 {s['mean_f1']:.2f}"
        )
        if args.repeat > 1:
            line += f"   ever exact {s['ever_exact']}/{s['n']}   flaky {s['flaky']}"
        if s.get("blocked_episodes"):
            line += (
                f"\n  {s['blocked_episodes']} episode(s) never reached the tools "
                "and are excluded from the rates above"
            )
        print(line)
    print(f"  wrote {paths.condition_json(out_root, condition)}")
    return 0


def _read_metrics(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    metrics = payload.get("metrics", {})
    return metrics if isinstance(metrics, dict) else {}


# --- report ----------------------------------------------------------------


def cmd_report(args: argparse.Namespace) -> int:
    """Render scored tables and the ablation deltas."""
    root = Path(args.root)
    wrote = report.write_summaries(root)
    frozen = paths.frozen_reason(root)
    if args.markdown is None:
        print(report.render(root), end="")
        # Said out loud: the tables above are current, the files on disk are
        # whatever was published. Reading one as the other is the mistake.
        if frozen is not None and not wrote:
            print(
                f"\n  ({root} is frozen — summary.csv and README.md left as published)"
            )
        return 0

    if args.markdown == "-":
        # Stdout has no directory to put an asset beside, so the figure is
        # omitted rather than referenced and left dangling.
        print(report.render_markdown(root), end="")
        return 0

    out = Path(args.markdown)
    if frozen is not None and paths.is_inside(out, root):
        _refuse_if_frozen(root, f"writing {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report.render_markdown(root), encoding="utf-8")
    print(f"wrote {out}")
    return 0


# --- rescore ---------------------------------------------------------------


def cmd_rescore(args: argparse.Namespace) -> int:
    """Re-apply the current scorer to results already on disk."""
    root = Path(args.root)
    # Rewrites every result.json in place, so there is nothing partial about
    # this one — a frozen root refuses outright.
    _refuse_if_frozen(root, "re-scoring in place")
    if not paths.conditions_dir(root).is_dir():
        print(f"no conditions found under {root}")
        return 1

    result = rescore.rescore(root, precision=args.precision)
    report.write_summaries(root)

    print(
        f"re-scored {result.attempts} attempts across {result.questions} questions "
        f"in {result.conditions} conditions"
    )
    for question_id in result.without_truth:
        print(f"  no recorded ground truth, left as-is: {question_id}")

    if not result.changes:
        print("  no scores changed")
    else:
        print(f"  {len(result.changes)} scores changed:")
        for change in result.changes:
            print(f"    {change}")

    # The markdown is generated, so leaving it stale would put the old numbers
    # back in front of the reader the moment they open the folder.
    readme = paths.readme(root)
    if readme.is_file():
        readme.write_text(report.render_markdown(root), encoding="utf-8")
        print(f"  rewrote {readme}")
    return 0


# --- freeze ----------------------------------------------------------------


def cmd_freeze(args: argparse.Namespace) -> int:
    """Mark a runs root published, so the harness will not write to it again."""
    root = Path(args.root)
    if not root.is_dir():
        raise SystemExit(f"not a directory: {root}")

    existing = paths.frozen_reason(root)
    if existing is not None and not args.force:
        print(f"{root} is already frozen:\n  {existing}")
        print("\nUse --force to replace the reason.")
        return 0

    marker = paths.freeze(root, args.reason)
    print(f"froze {root}\n  {args.reason}")
    print("\n  `run` and `rescore` now refuse this root, and `report` reads it")
    print("  without regenerating summary.csv or README.md.")
    print(f"  To unfreeze, delete {marker}.")
    return 0


# --- graphs ----------------------------------------------------------------


def cmd_graphs(args: argparse.Namespace) -> int:
    """Print the served graph list backing tag validation and the level-A floor."""
    names = graphs.shortnames()
    print(f"{len(names)} served shortnames, digest {graphs.digest()}")
    for n in names:
        print(f"  {n}")
    return 0


# --- wiring ----------------------------------------------------------------


def _add_corpus_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--corpus", required=True, help="directory or git+<url>[@ref][#subdir]"
    )
    p.add_argument("--tier", help="restrict to one tier (discovered from filenames)")
    p.add_argument("--limit", type=int, help="cap the number of questions")
    p.add_argument(
        "--exclude",
        action="append",
        metavar="PATTERN",
        help="drop questions whose id matches this glob, e.g. 'ubergraph_*'. "
        "Repeatable. A pattern matching nothing is an error. `run` records what "
        "it dropped, and every report names it beside the counts.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Assemble the CLI."""
    ap = argparse.ArgumentParser(
        prog="okn-benchmark",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="command", required=True)

    corpus_p = sub.add_parser("corpus", help="inspect a corpus")
    corpus_sub = corpus_p.add_subparsers(dest="corpus_command", required=True)
    lst = corpus_sub.add_parser("list", help="list records and tiers")
    _add_corpus_args(lst)
    lst.set_defaults(func=cmd_corpus_list)

    ref = sub.add_parser("reference", help="build ground truth from the answer keys")
    _add_corpus_args(ref)
    ref.add_argument("--timeout", type=float, default=120.0)
    ref.set_defaults(func=cmd_reference)

    probe = sub.add_parser("probe", help="show what the agent sees at each level")
    probe.add_argument("--profile", required=True)
    probe.add_argument(
        "--without-tool",
        action="append",
        metavar="NAME",
        help="preview an ablated arm: check the names against the server and "
        "show the toolkit it would leave. Costs no model tokens, so this is the "
        "check to run before spending a sweep.",
    )
    probe.add_argument(
        "--leak-audit",
        action="store_true",
        help="measure how much of each withheld tool's content is still "
        "reachable from the tools that remain. Costs no model tokens, and it is "
        "the check that says whether an ablation removes anything at all: "
        "route_query and list_graphs each return over half of get_schema's "
        "vocabulary, so withholding get_schema alone measures almost nothing.",
    )
    probe.add_argument(
        "--audit-graph",
        default="spoke-okn",
        metavar="SHORTNAME",
        help="which graph the audit calls tools about (default: spoke-okn)",
    )
    probe.set_defaults(func=cmd_probe)

    self_p = sub.add_parser(
        "selfcheck", help="score the answer keys against themselves"
    )
    _add_corpus_args(self_p)
    self_p.add_argument("--precision", type=int, default=DEFAULT_PRECISION)
    self_p.set_defaults(func=cmd_selfcheck)

    run_p = sub.add_parser("run", help="run one cell of the matrix")
    _add_corpus_args(run_p)
    run_p.add_argument(
        "--tools",
        choices=list(LEVELS),
        required=True,
        help="sparql-only = the neutral SPARQL floor (no server); "
        "all-tools = the server's full toolkit",
    )
    run_p.add_argument("--kg-hint", choices=["none", "tags"], default="none")
    run_p.add_argument(
        "--without-tool",
        action="append",
        metavar="NAME",
        help="withhold this tool from the agent, so the run measures what the "
        "tool was worth. Repeatable. Checked against the server before anything "
        "runs: a name it does not serve is an error, because withholding a tool "
        "that was never there would score like the full toolkit and read as the "
        "tool being worthless. Recorded with the condition and named in every "
        "report.",
    )
    run_p.add_argument(
        "--leak-exempt",
        action="append",
        metavar="NAME",
        help="let this tool keep naming knowledge graphs while others are "
        "withheld. Withholding a tool does not withhold what it does — this "
        "server returns its whole graph catalogue in an ordinary error reply — "
        "so an ablation is guarded by default and every redaction is counted. "
        "Exempt a router you meant to keep; the report names any tool the guard "
        "fired on, so an over-firing guard is visible rather than silent.",
    )
    run_p.add_argument(
        "--profile", help="server profile; required for --tools all-tools"
    )
    run_p.add_argument("--model", default="opus")
    run_p.add_argument(
        "--effort",
        choices=["low", "medium", "high", "xhigh", "max"],
        help="reasoning effort; recorded with the condition. Leave unset to take the "
        "CLI default, but set it explicitly when comparing against another run.",
    )
    run_p.add_argument(
        "--out",
        required=True,
        metavar="RUNS",
        help="the runs root. Results fan out into <question>_results/<condition>/, "
        "so several conditions share one root.",
    )
    run_p.add_argument(
        "--label",
        help="override the derived condition folder name. Needed to keep two "
        "runs of the same condition apart, e.g. at different --effort.",
    )
    run_p.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing condition whose settings differ",
    )
    run_p.add_argument(
        "--resume",
        action="store_true",
        help="reuse attempts already recorded under --out instead of running "
        "them again, so an interrupted condition can be finished without "
        "repeating what it already cost. An attempt is only reused when its "
        "recorded command and prompt match what this invocation would issue.",
    )
    run_p.add_argument(
        "--repeat",
        type=int,
        default=1,
        metavar="N",
        help="attempt each question N times. One episode cannot tell "
        "'cannot do this' from 'does this sometimes'; repeats separate them, "
        "and the report shows how often each question flipped.",
    )
    run_p.add_argument("--precision", type=int, default=DEFAULT_PRECISION)
    run_p.add_argument("--agent-timeout", type=float, default=900.0)
    run_p.add_argument("--max-turns", type=int)
    run_p.set_defaults(func=cmd_run)

    rep = sub.add_parser("report", help="render scored tables and deltas")
    rep.add_argument("root", help="the runs root written by `run --out`")
    rep.add_argument(
        "--markdown",
        metavar="PATH",
        help="write a self-explaining markdown summary to PATH ('-' for stdout) "
        "instead of the terminal tables",
    )
    rep.set_defaults(func=cmd_report)

    rs = sub.add_parser(
        "rescore",
        help="re-apply the current scorer to results already on disk",
        description="Re-score recorded answers against their recorded ground "
        "truth. Needs no model, server or endpoint. Answer keys are not re-run: "
        "if the corpus itself changed, that calls for a new run, not a re-score.",
    )
    rs.add_argument("root", help="the runs root written by `run --out`")
    rs.add_argument("--precision", type=int, default=DEFAULT_PRECISION)
    rs.set_defaults(func=cmd_rescore)

    fz = sub.add_parser(
        "freeze",
        help="mark a runs root published and read-only",
        description="Write a freeze marker into a runs root. `run` and `rescore` "
        "then refuse it, and `report` reads it without regenerating summary.csv "
        "or README.md. Results are generated as well as recorded, so a published "
        "root is otherwise one mistyped --out — or one change to the report "
        "format — away from being silently rewritten. Deliberately "
        "one-directional: unfreezing means deleting the marker by hand.",
    )
    fz.add_argument("root", help="the runs root to freeze")
    fz.add_argument(
        "--reason",
        required=True,
        help="what this root holds and why it is closed, shown in every refusal",
    )
    fz.add_argument(
        "--force",
        action="store_true",
        help="replace the reason on an already-frozen root",
    )
    fz.set_defaults(func=cmd_freeze)

    g = sub.add_parser("graphs", help="print the served graph list")
    g.set_defaults(func=cmd_graphs)

    return ap


def main() -> int:
    """Entry point."""
    args = build_parser().parse_args()
    started = time.perf_counter()
    try:
        code: int = args.func(args)
    except (CorpusError, ProfileError, UpstreamError, RunnerError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    if args.command in {"reference", "run"}:
        print(f"  ({time.perf_counter() - started:.1f}s total)")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
