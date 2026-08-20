"""Build ground truth by running the answer keys.

Every ``.rq`` file carries a hand-written query. Running those against the
federation endpoint gives the rows an agent's answer is scored against. One
canonical reference set is used for every server, so their numbers are directly
comparable.

Runs are **serial**. Timings are part of the result — the answer key's own
elapsed time is the floor an agent's query is judged against — and they mean
nothing if several queries are contending for the endpoint at once.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

from . import paths
from .corpus import Corpus
from .endpoint import ENGINE, FEDERATION_ENDPOINT, SparqlError, run_sparql
from .results import write_csv
from .rqfile import RqRecord

#: Where cached reference sets live. Under the user cache rather than the
#: working directory: a relative path silently produced a different cache
#: depending on where the command was run from.
CACHE_ROOT = Path.home() / ".cache" / "okn-benchmark" / "reference"


@dataclass
class ReferenceResult:
    """The outcome of running one answer key."""

    id: str
    ok: bool
    row_count: int = 0
    elapsed_s: float = 0.0
    error: str | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)
    #: Column names in the answer key's SELECT order, so a CSV rendering lines
    #: up with what an agent submits. Empty for a set cached before this existed.
    vars: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        """Everything except the rows themselves."""
        d = asdict(self)
        d.pop("rows")
        return d


def answer_key_digest(record: RqRecord) -> str:
    """Fingerprint of one answer key.

    Ground truth is only valid for the query that produced it. Keying the cache
    on the corpus *path* alone means editing a query silently reuses the old
    rows and scores answers against the wrong target — a failure that looks
    like a model regression.

    Per **question**, not per corpus: a run may select a tier or a ``--limit``,
    so a whole-corpus fingerprint would never match a subset and every
    subsetted run would wrongly report as stale.
    """
    return hashlib.sha256(record.sparql.encode("utf-8")).hexdigest()[:16]


@dataclass
class ReferenceSet:
    """Ground truth for a corpus, plus how it was produced."""

    endpoint: str
    engine: str
    results: dict[str, ReferenceResult]
    #: Per-question answer-key fingerprints. Empty for a set cached before
    #: fingerprinting existed, which is treated as unverifiable rather than wrong.
    answer_keys: dict[str, str] = field(default_factory=dict)

    def stale_for(self, records: list[RqRecord]) -> list[str]:
        """Which of ``records`` have an answer key that has since changed.

        Questions present only in ``records`` are simply missing ground truth,
        which is already handled as a skip.
        """
        if not self.answer_keys:
            return []
        return [
            r.id
            for r in records
            if r.id in self.answer_keys
            and self.answer_keys[r.id] != answer_key_digest(r)
        ]

    @property
    def passed(self) -> list[ReferenceResult]:
        """Answer keys that ran and returned at least one row."""
        return [r for r in self.results.values() if r.ok]

    @property
    def failed(self) -> list[ReferenceResult]:
        """Answer keys that errored or returned nothing."""
        return [r for r in self.results.values() if not r.ok]

    def rows_for(self, record_id: str) -> list[dict[str, Any]] | None:
        """Ground-truth rows for a record, or ``None`` if it has no usable key."""
        r = self.results.get(record_id)
        return r.rows if r and r.ok else None


async def run_one(
    record: RqRecord, *, timeout: float, client: httpx.AsyncClient
) -> ReferenceResult:
    """Run one answer key, timing it."""
    start = time.perf_counter()
    try:
        out = await run_sparql(record.sparql, timeout=timeout, client=client)
    except SparqlError as exc:
        return ReferenceResult(
            id=record.id,
            ok=False,
            elapsed_s=round(time.perf_counter() - start, 2),
            error=str(exc).splitlines()[0][:300],
        )
    elapsed = round(time.perf_counter() - start, 2)

    rows = out["rows"]
    return ReferenceResult(
        id=record.id,
        # A key that returns nothing cannot serve as ground truth: an agent
        # returning nothing would score a perfect match for the wrong reason.
        ok=len(rows) > 0,
        row_count=len(rows),
        elapsed_s=elapsed,
        error=None if rows else "answer key returned 0 rows",
        rows=rows,
        vars=list(out.get("vars") or []),
    )


async def build(records: list[RqRecord], *, timeout: float = 120.0) -> ReferenceSet:
    """Run every answer key, one at a time, and collect the results."""
    results: dict[str, ReferenceResult] = {}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        for record in records:
            results[record.id] = await run_one(record, timeout=timeout, client=client)
    return ReferenceSet(
        endpoint=FEDERATION_ENDPOINT,
        engine=ENGINE,
        results=results,
        answer_keys={r.id: answer_key_digest(r) for r in records},
    )


# --- caching ---------------------------------------------------------------


def cache_path(corpus: Corpus, root: Path = CACHE_ROOT) -> Path:
    """Where a corpus's reference set is cached."""
    key = hashlib.sha256(str(corpus.root).encode("utf-8")).hexdigest()[:16]
    return root / f"{corpus.root.name}-{key}.json"


def save(refs: ReferenceSet, path: Path) -> Path:
    """Write a reference set to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "endpoint": refs.endpoint,
        "engine": refs.engine,
        "answer_keys": refs.answer_keys,
        "results": {k: asdict(v) for k, v in refs.results.items()},
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def load(path: Path) -> ReferenceSet | None:
    """Read a cached reference set, or ``None`` if it isn't there."""
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return ReferenceSet(
        endpoint=payload["endpoint"],
        engine=payload["engine"],
        answer_keys=payload.get("answer_keys") or {},
        results={
            k: ReferenceResult(**v) for k, v in payload.get("results", {}).items()
        },
    )


def save_for(refs: ReferenceSet, records: list[RqRecord], root: Path) -> None:
    """Write the ground truth for ``records`` into a runs tree.

    A results folder that cannot be read without an external, gitignored cache
    is not a record of anything. Each question folder gets both forms:

    - ``ground_truth.csv`` — the expected rows in the same shape the agent
      submits, at the top of the folder so it can be diffed against any
      attempt's ``answer.csv``.
    - ``ground_truth.json`` — provenance a CSV cannot carry: endpoint, engine,
      the answer-key fingerprint and the query itself, and its runtime.

    ``root`` is the **runs root**, not a file. An earlier signature returned a
    path and was handed one, which produced a *directory* named
    ``ground-truth.json``; taking a root and owning both filenames removes the
    opportunity.
    """
    for r in records:
        result = refs.results.get(r.id)
        if result is not None and result.ok:
            write_csv(result.rows, result.vars, paths.ground_truth_csv(root, r.id))

        payload: dict[str, Any] = {
            "endpoint": refs.endpoint,
            "engine": refs.engine,
            "answer_key": r.sparql,
            "answer_key_digest": refs.answer_keys.get(r.id, ""),
            "tags": r.tags,
        }
        payload |= (
            result.summary() | {"rows": result.rows}
            if result is not None
            else {"error": "not in this reference set"}
        )
        out = paths.ground_truth_json(root, r.id)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
