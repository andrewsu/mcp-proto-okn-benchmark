"""Resolve a benchmark corpus and load its records.

A corpus is a directory of ``.rq`` files, named either as a local path or as a
git repository. Anything else in the directory — ``PROMPT*.md``, ``README*.md``,
result dumps, helper scripts — is ignored.

Tiers are **discovered**, never enumerated: see :func:`okn_benchmark.rqfile.tier_of`.
Nothing in this package names a specific tier, so a corpus that introduces one
works with no code change.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

from . import graphs
from .rqfile import RqRecord, read_rq

#: Where remote corpora are cloned to.
CACHE_DIR = Path.home() / ".cache" / "okn-benchmark" / "corpora"

#: Prefix marking a source as a git repository rather than a local path.
GIT_PREFIX = "git+"


class CorpusError(RuntimeError):
    """A corpus could not be resolved, or is not valid."""


def dropped_by(
    records: Iterable[RqRecord], patterns: Iterable[str]
) -> list[tuple[str, str]]:
    """``(id, pattern)`` for every record matched by any of ``patterns``.

    Patterns are globs over the record **id**, so a single ``ubergraph_*`` covers
    that question in every tier. Ids are the only stable handle: tiers are
    discovered from filenames and are never named in this package, so a flag
    matching on tier would be the one place that contradicts it.
    """
    hits: list[tuple[str, str]] = []
    for record in records:
        for pattern in patterns:
            if fnmatch(record.id, pattern):
                hits.append((record.id, pattern))
                break
    return hits


@dataclass(frozen=True)
class Corpus:
    """A resolved corpus: where it came from, and what is in it."""

    #: The source string as given, for the record in ``conditions/<name>.json``.
    source: str
    #: The directory the ``.rq`` files were read from.
    root: Path
    #: Every record, sorted by id.
    records: list[RqRecord]
    #: Commit sha when the source was a git repo, else ``None``.
    ref: str | None = None

    def tiers(self) -> dict[str | None, int]:
        """Tier → record count, in sorted order (``None`` last)."""
        counts: dict[str | None, int] = {}
        for r in self.records:
            counts[r.tier] = counts.get(r.tier, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (kv[0] is None, kv[0] or "")))

    def select(
        self,
        tier: str | None = None,
        limit: int | None = None,
        exclude: Iterable[str] | None = None,
    ) -> list[RqRecord]:
        """Records for a tier (all tiers when ``tier`` is ``None``), capped by ``limit``.

        A record with no tier is always included — it belongs to every selection.

        ``exclude`` drops records whose id matches any of the globs given, before
        ``limit`` applies, so a cap counts what will actually run.
        """
        chosen = self.records
        if tier is not None:
            chosen = [r for r in chosen if r.tier in (tier, None)]
            if not chosen:
                available = ", ".join(str(t) for t in self.tiers()) or "none"
                raise CorpusError(
                    f"no records in tier {tier!r}; this corpus has: {available}"
                )

        patterns = list(exclude or [])
        if patterns:
            # A pattern matching nothing is an error rather than a no-op. Its
            # entire purpose is to keep a question out of a run; a typo would
            # keep nothing out while looking exactly like success, and the
            # question would be discovered in the results afterwards.
            unmatched = [p for p in patterns if not dropped_by(self.records, [p])]
            if unmatched:
                raise CorpusError(
                    "--exclude matched no record in this corpus: "
                    + ", ".join(repr(p) for p in unmatched)
                )
            dropped = {qid for qid, _ in dropped_by(chosen, patterns)}
            chosen = [r for r in chosen if r.id not in dropped]
            if not chosen:
                raise CorpusError("--exclude left nothing to run")

        if limit is not None:
            chosen = chosen[:limit]
        return chosen


def load(source: str, *, validate_tags: bool = True) -> Corpus:
    """Resolve ``source`` and load every ``.rq`` file under it.

    ``source`` is either a local directory path, or ``git+<url>[@<ref>][#<subdir>]``
    for a repository — cloned (shallow) into :data:`CACHE_DIR` and reused.
    """
    if source.startswith(GIT_PREFIX):
        root, ref = _resolve_git(source)
    else:
        root, ref = _resolve_path(source), None

    paths = sorted(root.glob("*.rq"))
    if not paths:
        raise CorpusError(f"no .rq files in {root}")

    records = [read_rq(p) for p in paths]
    _check(records, validate_tags=validate_tags)
    return Corpus(source=source, root=root, records=records, ref=ref)


def _resolve_path(source: str) -> Path:
    root = Path(source).expanduser().resolve()
    if not root.is_dir():
        raise CorpusError(f"corpus directory not found: {root}")
    return root


def _resolve_git(source: str) -> tuple[Path, str]:
    """Clone (or reuse) a git corpus and return ``(directory, commit sha)``."""
    spec = source[len(GIT_PREFIX) :]
    spec, _, subdir = spec.partition("#")
    url, _, ref = spec.partition("@")
    ref = ref or "HEAD"
    if not url:
        raise CorpusError(f"malformed git corpus source: {source!r}")

    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    clone = CACHE_DIR / key
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    try:
        if clone.is_dir():
            _git(["fetch", "--quiet", "origin"], cwd=clone)
        else:
            _git(["clone", "--quiet", url, str(clone)], cwd=CACHE_DIR)
        if ref != "HEAD":
            _git(["checkout", "--quiet", ref], cwd=clone)
        sha = _git(["rev-parse", "HEAD"], cwd=clone).strip()
    except subprocess.CalledProcessError as exc:  # pragma: no cover - network
        raise CorpusError(f"could not fetch corpus {url!r}: {exc}") from exc

    root = clone / subdir if subdir else clone
    if not root.is_dir():
        raise CorpusError(f"subdirectory {subdir!r} not found in {url}")
    return root.resolve(), sha


def _git(args: list[str], *, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _check(records: Iterable[RqRecord], *, validate_tags: bool) -> None:
    """Reject a corpus that would silently misbehave downstream."""
    problems: list[str] = []
    for r in records:
        if not r.summary:
            problems.append(f"{r.id}: no `#+ summary:` — there is no prompt to ask")
        if not r.sparql:
            problems.append(f"{r.id}: no query body — there is no answer key")
        if not r.tags:
            problems.append(f"{r.id}: no `#+ tags:` — the target KG is unknown")
        elif validate_tags and (bad := graphs.unknown(r.tags)):
            # A bad shortname reaches the endpoint as an empty result rather
            # than an error, so it would look like a benchmark failure.
            problems.append(
                f"{r.id}: unknown KG shortname(s) {', '.join(bad)} — "
                "not served by the federation"
            )
    if problems:
        raise CorpusError("invalid corpus:\n  " + "\n  ".join(problems))
