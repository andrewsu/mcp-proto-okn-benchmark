"""Keep a withheld capability from arriving through some other tool.

Withholding a tool is not the same as withholding what it does. The server
under test returns its whole graph catalogue in an ordinary error reply::

    get_schema({"graph_name": "list"})
      -> {"error": "Unknown graph: 'list'. Available graphs: biobricks-aopwiki,
          biobricks-ice, ... (37 names)"}

which is a complete replacement for ``list_graphs``. In one recorded ablation
that withheld ``list_graphs``, ``route_query`` and ``get_description``, 33 of 36
episodes reached that reply anyway — nine by calling ``get_schema`` with the
literal graph name ``"list"``. The tools were gone and the capability was not,
so the arm measured nothing it claimed to.

The rule this module enforces is deliberately not a threshold on how many names
a reply mentions. Measured over those episodes, legitimate replies name up to 14
shortnames and the catalogue names 37 — a gap wide enough to hide a rule in, and
narrow enough to break on a different server. What actually separates them is
*provenance*:

    A reply may not introduce a shortname the agent has not already used.

The caller folds each call's arguments into the allowed set before examining its
reply, so anything the agent asked about comes back untouched:
``multi_graph_query`` echoing its own graphs passes, and a catalogue of names the
agent never mentioned does not.
"""

from __future__ import annotations

import re
from collections.abc import Container
from functools import lru_cache

from . import graphs

#: What a withheld name is replaced with. Visible on purpose: an agent that can
#: see something was removed cannot mistake the gap for the server having
#: nothing to say, and a human reading the call log can tell redaction from a
#: genuinely short reply.
PLACEHOLDER = "<redacted>"


@lru_cache(maxsize=1)
def _pattern() -> re.Pattern[str]:
    r"""One alternation over every served shortname.

    Longest first, so ``spoke-genelab`` is preferred over a shorter name that
    prefixes it. The boundaries are ``[\w-]`` rather than ``\b`` for two
    reasons: ``\b`` would let ``nde`` match inside "u**nde**rstand" — a real
    false positive while diagnosing this — and hyphens are part of these names,
    so ``spoke-okn`` must not match inside ``spoke-okn-extra``.

    The same boundaries cover the named-graph IRI form
    ``https://purl.org/okn/frink/kg/<shortname>``, because ``/`` is neither a
    word character nor a hyphen. Redacting there matters: the IRI is how a
    shortname reaches a SPARQL query.
    """
    names = sorted(graphs.shortnames(), key=len, reverse=True)
    alternation = "|".join(re.escape(n) for n in names)
    return re.compile(rf"(?<![\w-])({alternation})(?![\w-])")


def find(text: str) -> set[str]:
    """Every served shortname mentioned in ``text``."""
    if not text:
        return set()
    return set(_pattern().findall(text))


def redact(text: str, allow: Container[str] = ()) -> tuple[str, set[str]]:
    """Replace shortnames not in ``allow``, and report which were replaced.

    Returns the text unchanged when nothing was removed, so a caller can test
    the returned set rather than comparing strings.
    """
    if not text:
        return text, set()

    removed: set[str] = set()

    def swap(m: re.Match[str]) -> str:
        name = m.group(0)
        if name in allow:
            return name
        removed.add(name)
        return PLACEHOLDER

    return _pattern().sub(swap, text), removed
