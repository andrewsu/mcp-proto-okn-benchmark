"""The set of named-graph shortnames served by the OKN federation.

Kept as a harness asset rather than read from the server under test, because the
level-A floor must be byte-identical whichever server is being measured — a
preamble derived from a server's own ``list_kgs`` would make the control differ
per server, which is exactly what a control must not do.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).resolve().parent / "data" / "graphs.txt"

#: Every triple pattern on the federation endpoint must be scoped to one of
#: these named graphs. Mirrors ``mcp_okn.sparql.GRAPH_URI``.
GRAPH_URI = "https://purl.org/okn/frink/kg/{shortname}"


@lru_cache(maxsize=1)
def shortnames() -> tuple[str, ...]:
    """Return the served shortnames, sorted, comments stripped."""
    lines = _DATA.read_text(encoding="utf-8").splitlines()
    return tuple(
        sorted(
            line.strip()
            for line in lines
            if line.strip() and not line.lstrip().startswith("#")
        )
    )


@lru_cache(maxsize=1)
def digest() -> str:
    """A short hash of the shortname list.

    Recorded in ``conditions/<name>.json``: the list is part of the level-A preamble, so two
    level-A runs are only comparable if it matches.
    """
    joined = "\n".join(shortnames()).encode("utf-8")
    return hashlib.sha256(joined).hexdigest()[:12]


def named_graph(shortname: str) -> str:
    """Return the federation named-graph IRI for ``shortname``."""
    return GRAPH_URI.format(shortname=shortname)


def unknown(tags: list[str]) -> list[str]:
    """Return the subset of ``tags`` that are not served shortnames."""
    served = set(shortnames())
    return [t for t in tags if t not in served]
