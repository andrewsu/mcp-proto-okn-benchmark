"""A SPARQL-over-HTTP client for the OKN federation endpoint.

Deliberately small and dependency-free beyond ``httpx``. Two callers need it and
neither may depend on a server under test:

- :mod:`okn_benchmark.reference` builds ground truth by running the answer keys.
  Ground truth must come from one canonical place, or the two servers are not
  being scored against the same answers.
- :mod:`okn_benchmark.proxy` backs the neutral ``run_sparql`` tool that forms the
  level-A floor, which is server-independent by definition.

Importing a server's own client here would make both of those depend on the
thing being measured.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
from typing import Any

import httpx

#: The federation endpoint. One canonical source of ground truth.
FEDERATION_ENDPOINT = "https://apps.okn.us/federation/sparql"

#: The engine behind that endpoint, recorded in run metadata: an answer key
#: encodes its engine as much as it encodes the data.
ENGINE = "QLever"

_ACCEPT = {
    "json": "application/sparql-results+json",
    "csv": "text/csv",
    "tsv": "text/tab-separated-values",
}

#: Statuses worth retrying — transient gateway/overload, not query errors.
_TRANSIENT = {429, 500, 502, 503, 504}


class SparqlError(RuntimeError):
    """The endpoint rejected a query, or the request timed out."""


def _flatten(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn SPARQL JSON bindings into compact ``{var: value}`` rows.

    Numeric and boolean datatypes are cast, so a value compares by magnitude
    rather than by lexical form. :mod:`okn_benchmark.score` handles the rest.
    """
    rows: list[dict[str, Any]] = []
    for binding in payload.get("results", {}).get("bindings", []):
        row: dict[str, Any] = {}
        for var, cell in binding.items():
            value: Any = cell.get("value")
            dtype = cell.get("datatype", "")
            if dtype.endswith(("integer", "int", "long", "decimal", "double", "float")):
                with contextlib.suppress(TypeError, ValueError):
                    value = (
                        float(value)
                        if "." in value or "e" in value.lower()
                        else int(value)
                    )
            elif dtype.endswith("boolean"):
                value = value == "true"
            row[var] = value
        rows.append(row)
    return rows


async def run_sparql(
    query: str,
    *,
    timeout: float = 120.0,
    client: httpx.AsyncClient | None = None,
    max_retries: int = 2,
) -> dict[str, Any]:
    """Run ``query`` and return ``{"vars": [...], "rows": [...], "row_count": N}``.

    An ``ASK`` query yields a single row ``{"boolean": True|False}``.

    Raises:
        SparqlError: on a query error or a timeout. Neither is retried — both are
            deterministic, so a retry only doubles the wait.
    """
    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)

    try:
        attempt = 0
        while True:
            attempt += 1
            try:
                resp = await client.post(
                    FEDERATION_ENDPOINT,
                    data={"query": query},
                    headers={"Accept": _ACCEPT["json"]},
                    timeout=timeout,
                )
            except httpx.TimeoutException as exc:
                raise SparqlError(
                    f"SPARQL request timed out after {timeout}s — the query scanned "
                    "too much; narrow it with a LIMIT."
                ) from exc

            # A 429 is the endpoint's own operation limit: the query was too
            # expensive, and re-running it will be too expensive again. Each
            # attempt burns a full server-side operation timeout (~30s), so cap
            # it at one retry however high `max_retries` is. This is not
            # hypothetical — an exploratory level-A run spent 412 of its 511
            # seconds of server time on 429 backoff alone, which would have
            # been read as "the floor is slow" rather than "the harness waited".
            budget = min(max_retries, 1) if resp.status_code == 429 else max_retries
            if resp.status_code in _TRANSIENT and attempt <= budget:
                delay = (4.0 if resp.status_code == 429 else 1.0) * attempt
                await asyncio.sleep(delay + random.uniform(0, 0.5))
                continue

            if resp.status_code >= 400:
                raise SparqlError(
                    f"SPARQL endpoint returned {resp.status_code}: "
                    f"{resp.text.strip()[:600]}"
                )

            try:
                payload = resp.json()
            except ValueError as exc:
                raise SparqlError(
                    f"endpoint returned non-JSON: {resp.text.strip()[:300]}"
                ) from exc

            if "boolean" in payload:  # ASK
                return {
                    "vars": ["boolean"],
                    "rows": [{"boolean": payload["boolean"]}],
                    "row_count": 1,
                }

            rows = _flatten(payload)
            return {
                "vars": payload.get("head", {}).get("vars", []),
                "rows": rows,
                "row_count": len(rows),
            }
    finally:
        if owns_client:
            await client.aclose()
