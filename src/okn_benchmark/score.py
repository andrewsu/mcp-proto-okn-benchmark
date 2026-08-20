"""Compare SPARQL result sets — the benchmark's notion of "right answer".

Text-to-SPARQL evaluation can't rely on column names matching: a correct answer
may name its variables differently or reorder columns. So we score on
*denotation* — the values returned — not on the SELECT clause. Each row becomes
the sorted tuple of its cell values, and a result set is the multiset of those
tuples.

Two adjustments keep that fair when the same correct answer reaches us through
different servers.

**IRI normalization.** Servers serialize IRIs differently:
``MONDO_0000745``, ``obo/MONDO_0000745`` and
``http://purl.obolibrary.org/obo/MONDO_0000745`` all occur for the same term.
Compared as strings those are three distinct rows, so a fully correct answer
scores zero — and because the difference tracks the server, it would show up as
a capability gap in exactly the comparison being run. IRI-ish cells are reduced
to their local name, guarded by :func:`_is_injective`: if two *distinct*
reference values would collapse together, normalization is disabled for that
question rather than scoring generously.

**Numeric tolerance.** Computed decimals (``AVG``, division) print differently
across engines — ``27.4`` / ``27.400000000000002`` / ``27.4000000000000000`` —
so non-integral numbers are rounded to :data:`DEFAULT_PRECISION` significant
figures rather than compared as text.

Rounding alone is not enough, because it converges only when the target
precision is coarser than *both* sides. An agent that prints ``0.45356`` for a
reference ``0.453562`` has the right number, but rounding the agent's
already-5-figure value to 6 figures is a no-op and the two never meet — no
choice of precision removes that cliff, it only moves it to a different digit
count. So candidate decimals are additionally *snapped* onto the reference
value they are printing, when one lies within :data:`NUMERIC_REL_TOL`
(see :func:`_snap`). Snapping is withdrawn entirely if the reference's own
decimals are closer together than the tolerance, on the same principle as the
IRI injectivity guard: where the reference cannot tell two values apart, the
scorer must not pretend it can.

Both a ``strict`` and a ``normalized`` score are reported. The gap between them
measures how far the servers' serializations diverge, which is worth seeing.
Order is reported separately again: the summaries state a total ``ORDER BY``
with named tie-breakers, so getting it wrong is a real miss — but it shouldn't
collapse an otherwise-correct answer to zero.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

#: Significant figures used when comparing non-integral numbers. Recorded in
#: ``conditions/<name>.json`` — it is a scoring parameter, and a result is only reproducible
#: if it is stated.
DEFAULT_PRECISION = 6

#: Relative tolerance for deciding that a candidate decimal is *printing* a
#: reference decimal. Recorded alongside the precision, for the same reason.
#:
#: Sized to accept a value rendered to 4 significant figures. Rounding to *n*
#: significant figures moves a number by at most half a unit in the last one,
#: which is a **relative** error of ``5·10⁻ⁿ / mantissa`` — worst at a mantissa
#: near 1, so 4 figures needs 5e-4 and not, as an earlier version of this
#: assumed, 1e-4. That mistake was invisible at mantissa 9 and bit at mantissa
#: 4: ``0.4216`` for ``0.421647`` is off by 1.11e-4 and was rejected.
#:
#: It still rejects 3 significant figures (``0.454`` for ``0.453562``, 9.7e-4),
#: which has genuinely lost information, and stays clear of the differences that
#: separate real data — 20.296 and 20.31 are 6.9e-4 apart and remain distinct.
#: The margin above is thin, which is why :func:`_snappable` withdraws the whole
#: mechanism whenever the reference's own values fall inside it.
NUMERIC_REL_TOL = 5e-4

Row = dict[str, Any]
RowKey = tuple[str, ...]

# --- cell normalization ----------------------------------------------------

#: A full IRI.
_IRI_RE = re.compile(r"^(?:https?://|urn:)\S+$", re.IGNORECASE)
#: A CURIE — ``obo:MONDO_0000745``, ``rdfs:label``.
_CURIE_RE = re.compile(r"^[A-Za-z][\w.-]*:[\w.\-]+$")
#: A slash path ending in an id-ish segment — ``obo/MONDO_0000745``.
_PATH_RE = re.compile(r"^(?:[\w.-]+/)+[\w.\-]+$")
#: A bare ontology id — ``MONDO_0000745``, ``UBERON_0001264``.
_BARE_ID_RE = re.compile(r"^[A-Za-z]+[_:]\d+$")


def _is_iri_like(value: str) -> bool:
    """Is this cell an identifier whose serialization may vary by server?

    Deliberately conservative. Anything containing whitespace is prose — a label
    such as ``"chronic obstructive pulmonary disease"`` must never be touched —
    and so is a single word with no identifier structure (``"pancreas"``).
    """
    if not value or any(c.isspace() for c in value):
        return False
    return bool(
        _IRI_RE.match(value)
        or _CURIE_RE.match(value)
        or _PATH_RE.match(value)
        or _BARE_ID_RE.match(value)
    )


def _local_name(value: str) -> str:
    """Reduce an IRI-ish value to its local name.

    ``http://purl.obolibrary.org/obo/MONDO_0000745`` → ``MONDO_0000745``
    """
    for sep in ("#", "/", ":"):
        _, found, tail = value.rpartition(sep)
        if found and tail:
            value = tail
    return value


def _as_number(value: str) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(n) or math.isinf(n) else n


def _round_sig(n: float, precision: int) -> str:
    """Round to ``precision`` significant figures and render canonically."""
    if n == 0:
        return "0"
    digits = precision - math.floor(math.log10(abs(n))) - 1
    r = round(n, digits)
    if r.is_integer():
        return str(int(r))
    return repr(r)


def norm_cell(
    value: Any, *, normalize_iris: bool = False, precision: int = DEFAULT_PRECISION
) -> str:
    """Render one cell for comparison.

    ``normalize_iris`` is decided per question by :func:`compare`, not per cell.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value).strip()

    n = _as_number(text)
    if n is not None:
        # Integers compare exactly; only computed decimals need tolerance.
        return str(int(n)) if n.is_integer() else _round_sig(n, precision)

    if normalize_iris and _is_iri_like(text):
        return _local_name(text)
    return text


def _row_key(
    row: Row, *, normalize_iris: bool, precision: int, columns: tuple[str, ...] | None
) -> RowKey:
    """A row reduced to a comparable key.

    With ``columns`` — the shared column names, in a fixed order — each value is
    read from its own column. Without them the row collapses to the *sorted*
    tuple of its values, so column names and order stop mattering.

    Sorting is what lets a correct answer name its variables freely, but it also
    makes same-typed columns interchangeable: a row reversing `source` and
    `target` sorts identically to the original and scored a perfect match. Three
    corpus questions pair columns that way. So sorting is now the fallback, used
    only when the candidate did not use the reference's column names.
    """
    if columns is not None:
        return tuple(
            norm_cell(row.get(c), normalize_iris=normalize_iris, precision=precision)
            for c in columns
        )
    return tuple(
        sorted(
            norm_cell(v, normalize_iris=normalize_iris, precision=precision)
            for v in row.values()
        )
    )


def _shared_columns(
    reference: list[Row], candidate: list[Row]
) -> tuple[str, ...] | None:
    """The column names both sides use, or ``None`` if they disagree.

    Equality of the *sets* is the test: order is irrelevant because the key is
    built in one fixed order for both sides. Any difference at all — a rename, a
    missing column, an extra one — falls back to comparison by denotation, which
    is the behaviour a differently-worded answer relies on.
    """
    ref_cols = {c for r in reference for c in r}
    cand_cols = {c for r in candidate for c in r}
    if not ref_cols or ref_cols != cand_cols:
        return None
    return tuple(sorted(ref_cols))


def _multiset(
    rows: Iterable[Row],
    *,
    normalize_iris: bool,
    precision: int,
    columns: tuple[str, ...] | None = None,
) -> Counter[RowKey]:
    return Counter(
        _row_key(r, normalize_iris=normalize_iris, precision=precision, columns=columns)
        for r in rows
    )


def _sequence(
    rows: Iterable[Row],
    *,
    normalize_iris: bool,
    precision: int,
    columns: tuple[str, ...] | None = None,
) -> list[RowKey]:
    return [
        _row_key(r, normalize_iris=normalize_iris, precision=precision, columns=columns)
        for r in rows
    ]


def _is_injective(reference: list[Row], *, precision: int) -> bool:
    """Would IRI normalization merge two *distinct* reference values?

    Local names can collide across namespaces, which would make scoring silently
    generous. Checking injectivity over the reference's own distinct cell values
    is self-guarding and needs no prefix table.
    """
    mapping: dict[str, str] = {}
    for row in reference:
        for value in row.values():
            strict = norm_cell(value, normalize_iris=False, precision=precision)
            loose = norm_cell(value, normalize_iris=True, precision=precision)
            if mapping.setdefault(loose, strict) != strict:
                return False
    return True


# --- numeric snapping ------------------------------------------------------


def _decimals(rows: Iterable[Row]) -> list[float]:
    """Distinct non-integral numbers appearing anywhere in ``rows``, sorted.

    Integers are excluded: they are printed exactly by every engine, so they
    need no tolerance and would only widen the chance of a wrong snap.
    """
    seen: set[float] = set()
    for row in rows:
        for value in row.values():
            if isinstance(value, bool):
                continue
            n = _as_number(str(value).strip())
            if n is not None and not n.is_integer():
                seen.add(n)
    return sorted(seen)


def _snappable(decimals: list[float], *, rel_tol: float) -> bool:
    """Are the reference's own decimals further apart than the tolerance?

    If two *distinct* reference values sit within ``rel_tol`` of each other, a
    candidate could be snapped onto the wrong one and score generously. In that
    case the tolerance is withdrawn rather than applied blind — the same
    self-guarding move as :func:`_is_injective` makes for IRIs.

    Checking adjacent pairs suffices: for sorted values the relative difference
    is smallest between neighbours.
    """
    return all(not math.isclose(a, b, rel_tol=rel_tol) for a, b in pairwise(decimals))


def _nearest(decimals: list[float], n: float) -> float | None:
    """The reference decimal closest to ``n``, or ``None`` if there are none."""
    if not decimals:
        return None
    i = bisect.bisect_left(decimals, n)
    best: float | None = None
    for j in (i - 1, i):
        if 0 <= j < len(decimals):
            v = decimals[j]
            if best is None or abs(v - n) < abs(best - n):
                best = v
    return best


def _snap(
    rows: list[Row], decimals: list[float], *, rel_tol: float
) -> tuple[list[Row], int]:
    """Move each candidate decimal onto the reference value it is printing.

    Returns the rewritten rows and how many cells moved. Rewriting the candidate
    — rather than loosening the comparison — keeps every downstream step
    (multiset, order, :func:`diagnose`) working on plain equality.

    Only the candidate is rewritten. The reference is ground truth and defines
    the values; the direction is deliberately asymmetric.
    """
    if not decimals:
        return rows, 0

    out: list[Row] = []
    moved = 0
    for row in rows:
        new: Row = dict(row)
        for key, value in row.items():
            if isinstance(value, bool):
                continue
            n = _as_number(str(value).strip())
            if n is None or n.is_integer():
                continue
            near = _nearest(decimals, n)
            if (
                near is not None
                and near != n
                and math.isclose(near, n, rel_tol=rel_tol)
            ):
                new[key] = near
                moved += 1
        out.append(new)
    return (out, moved) if moved else (rows, 0)


# --- comparison ------------------------------------------------------------


@dataclass(frozen=True)
class Tier:
    """One scoring tier: exact/partial credit under a given normalization."""

    exact: bool
    ordered_exact: bool
    jaccard: float
    precision_: float
    recall: float
    f1: float

    def as_dict(self) -> dict[str, Any]:
        """Render for JSON output."""
        return {
            "exact": self.exact,
            "ordered_exact": self.ordered_exact,
            "jaccard": round(self.jaccard, 4),
            "precision": round(self.precision_, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
        }


# --- diagnosing a near-miss ------------------------------------------------
#
# Rows are compared as whole tuples, so one systematically wrong column zeroes
# every row: an answer with the right entities and 4 of 5 columns correct scores
# identically to complete nonsense. That is the correct *score* — the denotation
# really does differ — but it is a useless *report*, because it cannot be told
# apart from a failed query.
#
# Observed on `spoke-okn_simple`: an answer returned the right 10 places in the
# right order with matching states, prevalences and populations, and differed
# only in using `rdfs:label` ("Zuni Pueblo CDP") where the answer key used
# `so:location_name` ("Zuni Pueblo"). It scored f1=0.00.
#
# So the headline metric is left alone and a diagnostic is added beside it.

#: Value-multiset overlap above which two columns are considered the same column.
_COLUMN_MATCH = 0.9


@dataclass(frozen=True)
class ColumnDiagnostic:
    """Why a near-miss missed, in terms of columns rather than rows."""

    reference_columns: int
    candidate_columns: int
    #: Reference columns that found a counterpart in the candidate.
    aligned: int
    #: Reference column names with no counterpart — the likely culprits.
    unaligned: list[str]
    #: Do the rows match exactly once the unaligned columns are dropped? When
    #: true, the answer found the right rows and disagreed only about a field.
    exact_on_aligned: bool
    #: The subset of ``unaligned`` the candidate does carry under the same name.
    #: Matching is by content, so a column whose rows changed loses its pairing
    #: even when the name is identical. Without this distinction such a column
    #: reported as having "no counterpart", which reads as *the answer is
    #: missing this column* — the opposite of the truth, and it sends a reader
    #: hunting through the SELECT clause when the rows are what went wrong.
    named_in_candidate: list[str] = field(default_factory=list)

    @property
    def one_field_off(self) -> bool:
        """Right rows, exactly one field wrong.

        Requires **one** unaligned column, not merely that the survivors agree.
        Every disagreeing column drops out of the alignment, so without this a
        badly wrong answer discards its way down to two matching columns and
        reports as a near-miss.
        """
        return len(self.unaligned) == 1 and self.exact_on_aligned

    def summary(self) -> str:
        """One line a human can act on.

        A column the candidate carries under the same name is reported as
        differing in content, never as missing. Those are different failures
        with different fixes — one is a wrong SELECT clause, the other a wrong
        WHERE — and the message is the first thing anyone reads when triaging.
        """
        if not self.unaligned:
            return f"all {self.reference_columns} columns align"

        named = set(self.named_in_candidate)
        present = [c for c in self.unaligned if c in named]
        absent = [c for c in self.unaligned if c not in named]

        # Lead with the fact that settles where to look. Every disagreeing
        # column being present by name means the SELECT clause is right and the
        # rows are wrong — the opposite conclusion from a missing column.
        parts = [
            f"all {self.reference_columns} column names match"
            if present and not absent
            else f"{self.aligned}/{self.reference_columns} columns align"
        ]
        if absent:
            parts.append(f"no counterpart for {', '.join(absent)}")
        if present:
            parts.append(f"values differ in {', '.join(present)}")
        parts.append(
            f"rows match on the remaining {self.aligned}"
            if self.exact_on_aligned
            else f"rows still differ on the remaining {self.aligned}"
        )
        return "; ".join(parts)

    def as_dict(self) -> dict[str, Any]:
        """Render for JSON output."""
        return {
            "reference_columns": self.reference_columns,
            "candidate_columns": self.candidate_columns,
            "aligned": self.aligned,
            "unaligned": self.unaligned,
            "named_in_candidate": self.named_in_candidate,
            "exact_on_aligned": self.exact_on_aligned,
            "summary": self.summary(),
        }


def _columns(rows: list[Row]) -> list[str]:
    """Column names in first-seen order, across all rows."""
    seen: dict[str, None] = {}
    for row in rows:
        for key in row:
            seen.setdefault(key, None)
    return list(seen)


def _values(rows: list[Row], column: str, *, precision: int) -> Counter[str]:
    return Counter(
        norm_cell(row[column], normalize_iris=True, precision=precision)
        for row in rows
        if column in row
    )


def _overlap(a: Counter[str], b: Counter[str]) -> float:
    union = sum((a | b).values())
    return sum((a & b).values()) / union if union else 1.0


def diagnose(
    reference: list[Row], candidate: list[Row], *, precision: int = DEFAULT_PRECISION
) -> ColumnDiagnostic | None:
    """Pair up reference and candidate columns by content, and report the gaps.

    Columns cannot be matched by name — a correct answer is free to name its
    variables differently, which is the whole reason scoring is by denotation —
    so they are matched by how far their value multisets agree.
    """
    if not reference or not candidate:
        return None

    ref_cols, cand_cols = _columns(reference), _columns(candidate)
    ref_vals = {c: _values(reference, c, precision=precision) for c in ref_cols}
    cand_vals = {c: _values(candidate, c, precision=precision) for c in cand_cols}

    scored = sorted(
        (
            (_overlap(ref_vals[r], cand_vals[c]), r, c)
            for r in ref_cols
            for c in cand_cols
        ),
        key=lambda t: (-t[0], t[1], t[2]),
    )

    pairs: dict[str, str] = {}
    taken: set[str] = set()
    for score, r, c in scored:
        if score < _COLUMN_MATCH or r in pairs or c in taken:
            continue
        pairs[r] = c
        taken.add(c)

    unaligned = [c for c in ref_cols if c not in pairs]

    # Would the rows match if the disagreeing columns were set aside? This is
    # what separates "one field wrong" from "wrong answer".
    exact_on_aligned = False
    if pairs:
        ref_proj = [{r: row.get(r) for r in pairs} for row in reference]
        cand_proj = [{r: row.get(c) for r, c in pairs.items()} for row in candidate]
        exact_on_aligned = _multiset(
            ref_proj, normalize_iris=True, precision=precision
        ) == _multiset(cand_proj, normalize_iris=True, precision=precision)

    return ColumnDiagnostic(
        reference_columns=len(ref_cols),
        candidate_columns=len(cand_cols),
        aligned=len(pairs),
        unaligned=unaligned,
        named_in_candidate=[c for c in unaligned if c in set(cand_cols)],
        exact_on_aligned=exact_on_aligned,
    )


@dataclass(frozen=True)
class Comparison:
    """A candidate result set scored against the reference."""

    #: Compared as printed. The honest floor.
    strict: Tier
    #: Compared with IRI local names, when that is safe for this question.
    normalized: Tier
    #: False when :func:`_is_injective` rejected normalization, in which case
    #: ``normalized`` is a copy of ``strict``.
    iri_normalized: bool
    reference_rows: int
    candidate_rows: int
    precision_digits: int
    #: Tolerance used to snap candidate decimals onto reference values.
    numeric_rel_tol: float = NUMERIC_REL_TOL
    #: False when :func:`_snappable` rejected snapping, in which case decimals
    #: were compared by rounding alone.
    numeric_snapped: bool = True
    #: How many candidate cells moved onto a reference value. Zero is the usual
    #: case; a large number against a low score means the answer is close but
    #: the tolerance is not reaching it.
    cells_snapped: int = 0
    #: Only computed for a miss — an exact match needs no explanation.
    columns: ColumnDiagnostic | None = None

    def as_dict(self) -> dict[str, Any]:
        """Render for JSON output."""
        return {
            "strict": self.strict.as_dict(),
            "normalized": self.normalized.as_dict(),
            "iri_normalized": self.iri_normalized,
            "reference_rows": self.reference_rows,
            "candidate_rows": self.candidate_rows,
            "precision_digits": self.precision_digits,
            "numeric_rel_tol": self.numeric_rel_tol,
            "numeric_snapped": self.numeric_snapped,
            "cells_snapped": self.cells_snapped,
            "columns": self.columns.as_dict() if self.columns else None,
        }


def _score(
    reference: list[Row],
    candidate: list[Row],
    *,
    normalize_iris: bool,
    precision: int,
) -> Tier:
    columns = _shared_columns(reference, candidate)
    ref = _multiset(
        reference, normalize_iris=normalize_iris, precision=precision, columns=columns
    )
    cand = _multiset(
        candidate, normalize_iris=normalize_iris, precision=precision, columns=columns
    )

    inter = sum((ref & cand).values())
    union = sum((ref | cand).values())
    ref_n = sum(ref.values())
    cand_n = sum(cand.values())

    jaccard = inter / union if union else 1.0
    prec = inter / cand_n if cand_n else (1.0 if ref_n == 0 else 0.0)
    rec = inter / ref_n if ref_n else (1.0 if cand_n == 0 else 0.0)
    f1 = (
        2 * prec * rec / (prec + rec)
        if (prec + rec)
        else (1.0 if ref_n == 0 and cand_n == 0 else 0.0)
    )

    ordered = _sequence(
        reference, normalize_iris=normalize_iris, precision=precision, columns=columns
    ) == _sequence(
        candidate, normalize_iris=normalize_iris, precision=precision, columns=columns
    )

    return Tier(
        exact=ref == cand,
        ordered_exact=ordered,
        jaccard=jaccard,
        precision_=prec,
        recall=rec,
        f1=f1,
    )


def compare(
    reference: list[Row],
    candidate: list[Row],
    *,
    precision: int = DEFAULT_PRECISION,
    numeric_rel_tol: float = NUMERIC_REL_TOL,
) -> Comparison:
    """Score ``candidate`` against ``reference`` at both tiers."""
    # Snap first, so both tiers and the column diagnostic see the same numbers.
    # This is orthogonal to IRI normalization, which only the second tier gets.
    decimals = _decimals(reference)
    snappable = _snappable(decimals, rel_tol=numeric_rel_tol)
    moved = 0
    if snappable:
        candidate, moved = _snap(candidate, decimals, rel_tol=numeric_rel_tol)

    strict = _score(reference, candidate, normalize_iris=False, precision=precision)

    safe = _is_injective(reference, precision=precision)
    normalized = (
        _score(reference, candidate, normalize_iris=True, precision=precision)
        if safe
        else strict
    )

    return Comparison(
        strict=strict,
        normalized=normalized,
        iri_normalized=safe,
        reference_rows=len(reference),
        candidate_rows=len(candidate),
        precision_digits=precision,
        numeric_rel_tol=numeric_rel_tol,
        numeric_snapped=snappable,
        cells_snapped=moved,
        # An exact match needs no explanation; a miss does.
        columns=(
            None
            if normalized.exact
            else diagnose(reference, candidate, precision=precision)
        ),
    )
