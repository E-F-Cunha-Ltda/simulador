"""BigQuery REST in front of the BigQuery emulator: a WORKAROUND of a limit of the third-party emulator.

**What is worked around, and what is not.** BigQuery binds ``FROM t, UNNEST(labels) AS labels WHERE labels.key ...``:
the alias of the unnested array shadows the column, which is the form the GKE cost allocation page itself publishes
(https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cost-allocations, "Get cluster costs before credits",
read 2026-12-04) and the one CloudPilot sends (``k8s_finops/providers/gcp.py``). The emulator the stack runs
(``ghcr.io/jjviscomi/bqemulator``, DuckDB underneath) does not: it answers ``Binder Error: Ambiguous reference to column
name "labels"`` (or reads the column instead of the alias), measured by the FEAT-006 contract on 2026-12-04. This is
NOT a property of the BigQuery contract, and nothing here changes what a query means.

**The rewrite is the narrowest that removes the collision**: only ``UNNEST(<col>) [AS] <alias>`` where the alias
equals the column (case-insensitive), the alias is renamed ``<alias>__unnest``, and only the dotted references
``<alias>.<field>`` that are not themselves a member of something else (``t.labels.key``, ``project.labels``) follow
it. A query without the collision is forwarded byte for byte. Every other request (job polling, results, datasets,
tables, insertAll) is forwarded unchanged.

Enabled by ``GCP_SIM_BIGQUERY_UPSTREAM`` (``http://bigquery-emulator:9050``); unset, the router is not mounted and the
front keeps its old routing. Stdlib transport (``urllib``), no new dependency.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import urllib.error
import urllib.request

from fastapi import APIRouter, Request, Response

UPSTREAM_VARIABLE = "GCP_SIM_BIGQUERY_UPSTREAM"
ALIAS_SUFFIX = "__unnest"
_UNNEST = re.compile(r"UNNEST\s*\(\s*(?P<q>`?)(?P<col>\w+)(?P=q)\s*\)(?P<as>\s+(?:AS\s+)?)(?P<alias>\w+)", re.IGNORECASE)
_HOP_HEADERS = {"host", "content-length", "connection", "accept-encoding", "transfer-encoding"}

router = APIRouter(tags=["bigquery-proxy"])


def upstream() -> str:
    return os.environ.get(UPSTREAM_VARIABLE, "").strip().rstrip("/")


def rewrite_colliding_unnest_alias(sql: str) -> str:
    """Rename the alias of an ``UNNEST(col) AS col`` and its dotted references; anything else is left as it is."""
    renamed: set[str] = set()

    def rename(match: re.Match[str]) -> str:
        col, alias = match.group("col"), match.group("alias")
        if col.lower() != alias.lower():
            return match.group(0)
        renamed.add(alias)
        return f"UNNEST({match.group('q')}{col}{match.group('q')}){match.group('as')}{alias}{ALIAS_SUFFIX}"

    out = _UNNEST.sub(rename, sql)
    for alias in renamed:
        out = re.sub(rf"(?<![\w.`]){re.escape(alias)}\.(?=\w)", f"{alias}{ALIAS_SUFFIX}.", out, flags=re.IGNORECASE)
    return out


def _rewrite_body(path: str, raw: bytes) -> bytes:
    """``jobs.insert`` (``configuration.query.query``) and ``jobs.query`` (``query``) carry the SQL."""
    try:
        body = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(body, dict):
        return raw
    holder = ((body.get("configuration") or {}).get("query") or {}) if path.endswith("/jobs") else body if path.endswith("/queries") else {}
    sql = holder.get("query") if isinstance(holder, dict) else None
    if not isinstance(sql, str):
        return raw
    new = rewrite_colliding_unnest_alias(sql)
    if new == sql:
        return raw
    holder["query"] = new
    return json.dumps(body).encode()


def _forward(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes, dict[str, str]]:
    request = urllib.request.Request(url, data=body, method=method, headers=headers)  # noqa: S310 - operator env URL
    try:
        with urllib.request.urlopen(request, timeout=300) as answer:  # noqa: S310
            return answer.status, answer.read(), dict(answer.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


@router.api_route("/bigquery/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
@router.api_route("/upload/bigquery/{path:path}", methods=["POST", "PUT"])
async def bigquery(request: Request, path: str) -> Response:  # noqa: ARG001 - the full path is read from the URL
    base = upstream()
    raw = await request.body()
    full_path = request.url.path
    body = _rewrite_body(full_path, raw) if request.method == "POST" and raw else (raw or None)
    url = base + full_path + (f"?{request.url.query}" if request.url.query else "")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_HEADERS}
    status, content, answer_headers = await asyncio.to_thread(_forward, request.method, url, headers, body)
    keep = {k: v for k, v in answer_headers.items() if k.lower() not in _HOP_HEADERS | {"content-encoding"}}
    return Response(content=content, status_code=status, headers=keep)
