"""Parse a benchmark ``.rq`` file into its prompt, its tags, and its answer key.

A benchmark file is a SPARQL query preceded by a ``#+`` header block::

    #+ summary: Among places in New Mexico with a recorded total population of
    #+          at least 5,000, return the 10 with the highest age-adjusted
    #+          prevalence of chronic obstructive pulmonary disease.
    #+ tags:
    #+   - spoke-okn

    PREFIX ...
    SELECT ...

The ``summary`` is the **prompt** handed to the agent under test; the query body
is the **answer key**. Both matter exactly as written, so parsing is deliberately
literal: no normalisation, no rewriting of the query.

Everything here is pure — no network, no filesystem beyond reading the file — so
it is fully unit-testable offline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

#: ``#+ summary: ...`` — starts the summary block.
_SUMMARY_RE = re.compile(r"^#\+\s*summary:\s*(.*)$", re.IGNORECASE)
#: ``#+ tags:`` — starts the tag block, optionally with an inline ``[a, b]``.
_TAGS_RE = re.compile(r"^#\+\s*tags:\s*(.*)$", re.IGNORECASE)
#: ``#+   - spoke-okn`` — one tag item.
_TAG_ITEM_RE = re.compile(r"^#\+\s*-\s*(.+?)\s*$")
#: ``#+          continued text`` — a wrapped continuation of the current block.
_CONTINUATION_RE = re.compile(r"^#\+\s+(\S.*?)\s*$")
#: Any other ``#+ key: value`` directive we don't model.
_DIRECTIVE_RE = re.compile(r"^#\+\s*[A-Za-z_][A-Za-z0-9_-]*:\s")


@dataclass(frozen=True)
class RqRecord:
    """One benchmark item: a prompt, the KGs it targets, and its answer key."""

    #: Stable identifier — the file stem (e.g. ``spoke-okn_hard``).
    id: str
    #: Absolute path the record was read from.
    path: Path
    #: The ``#+ summary:`` prose. This *is* the prompt shown to the agent.
    summary: str
    #: KG shortnames from ``#+ tags:``, used verbatim.
    tags: list[str]
    #: The SPARQL answer key, header stripped.
    sparql: str
    #: Difficulty tier, discovered from the filename (see :func:`tier_of`).
    tier: str | None


def tier_of(stem: str) -> str | None:
    """Return the tier encoded in a filename stem, or ``None`` if it has none.

    The tier is whatever follows the **last** underscore: ``spoke-okn_hard`` →
    ``"hard"``. Splitting on the last underscore is safe because OKN shortnames
    use hyphens and never underscores (``gene-expression-atlas-okn``,
    ``oard-kg``, ``biobricks-aopwiki``).

    Tiers are deliberately an open set — they are discovered from whatever files
    a corpus happens to contain, never enumerated here. Dropping in a
    ``spoke-okn_medium.rq`` must work with no code change.
    """
    head, sep, tail = stem.rpartition("_")
    if not sep or not head or not tail:
        return None
    return tail


def parse_rq(text: str) -> tuple[str, list[str], str]:
    """Split a ``.rq`` file into ``(summary, tags, sparql-body)``.

    Header lines are stripped from the body. A file with no header yields an
    empty summary, no tags, and the whole text as the body.

    Wrapped header lines are joined with a single space, so a summary split
    across several ``#+`` lines reads as one paragraph. Getting this wrong
    truncates the prompt mid-sentence and silently changes what is being asked,
    so it is covered by tests.
    """
    summary_parts: list[str] = []
    tags: list[str] = []
    body_lines: list[str] = []
    block: str | None = None  # "summary" | "tags" | None
    header_done = False

    for line in text.splitlines():
        if not header_done:
            m = _SUMMARY_RE.match(line)
            if m:
                summary_parts.append(m.group(1).strip())
                block = "summary"
                continue

            m = _TAGS_RE.match(line)
            if m:
                inline = m.group(1).strip()
                if inline:  # rare ``tags: [a, b]`` inline form
                    tags.extend(_split_inline_tags(inline))
                block = "tags"
                continue

            if block == "tags":
                m = _TAG_ITEM_RE.match(line)
                if m:
                    tags.append(m.group(1).strip())
                    continue

            if line.startswith("#+"):
                m = _CONTINUATION_RE.match(line)
                # A wrapped line continues the block it belongs to — but a line
                # that is itself a ``key:`` directive starts something new and
                # must not be swallowed into the summary.
                if m and block == "summary" and not _DIRECTIVE_RE.match(line):
                    summary_parts.append(m.group(1))
                    continue
                # Some other ``#+`` directive we don't model — skip it.
                block = None
                continue

            # First non-header line: the SPARQL body starts here.
            header_done = True
        body_lines.append(line)

    summary = " ".join(p for p in summary_parts if p).strip()
    return summary, tags, "\n".join(body_lines).strip()


def _split_inline_tags(value: str) -> list[str]:
    value = value.strip().lstrip("[").rstrip("]")
    return [t.strip().strip("'\"") for t in value.split(",") if t.strip()]


def read_rq(path: Path) -> RqRecord:
    """Read and parse one ``.rq`` file into an :class:`RqRecord`."""
    summary, tags, sparql = parse_rq(path.read_text(encoding="utf-8"))
    return RqRecord(
        id=path.stem,
        path=path.resolve(),
        summary=summary,
        tags=tags,
        sparql=sparql,
        tier=tier_of(path.stem),
    )
