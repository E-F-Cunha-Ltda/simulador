"""A read-only client for the seeded cluster's apiserver, used by the SSM Run Command.

The real Run Command runs a script ON a node that GETs the cluster's API; the simulator has no node, so it
performs the same GETs itself, with the CA and the static bearer token mounted as files (never embedded,
never logged, never returned). Stdlib only: ``urllib`` + ``ssl``.
"""

from __future__ import annotations

import json
import ssl
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from aws_sim import k8s_bundle

PAGE_LIMIT = 500  # the page size CloudPilot's own read program uses
READ_TIMEOUT_SECONDS = 30


class ReadError(Exception):
    """The apiserver could not be read (not configured, unreachable, or a non-JSON answer)."""


def ssl_context(cluster: k8s_bundle.SeededCluster) -> ssl.SSLContext:
    if not cluster.apiserver_url or not cluster.token_file:
        raise ReadError("the apiserver is not configured")
    return ssl.create_default_context(cafile=cluster.apiserver_ca_file or None)


def get_list(path: str, cluster: k8s_bundle.SeededCluster | None = None) -> dict[str, Any]:
    """``GET <apiserver><path>`` following ``metadata.continue``: one list document with every item."""
    cluster = cluster or k8s_bundle.active()
    if cluster is None:
        raise ReadError("no cluster is seeded")
    context = ssl_context(cluster)
    token = Path(cluster.token_file).read_text(encoding="utf-8").strip()
    document: dict[str, Any] | None = None
    items: list[Any] = []
    cursor = ""
    while True:
        url = f"{cluster.apiserver_url}{path}?limit={PAGE_LIMIT}"
        if cursor:
            url += "&continue=" + urllib.parse.quote(cursor, safe="")
        request = urllib.request.Request(url, method="GET")  # noqa: S310 - https URL from the operator's env
        request.add_header("Authorization", f"Bearer {token}")
        request.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=READ_TIMEOUT_SECONDS, context=context) as response:  # noqa: S310
                page = json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - any transport/JSON failure is a failed read
            raise ReadError(type(exc).__name__) from exc
        if not isinstance(page, dict):
            raise ReadError("not a JSON object")
        document = document or page
        items.extend(page.get("items") or [])
        cursor = str((page.get("metadata") or {}).get("continue") or "")
        if not cursor:
            break
    if document is None:
        raise ReadError("empty answer")
    result = dict(document)
    result["items"] = items
    metadata = dict(result.get("metadata") or {})
    metadata.pop("continue", None)
    metadata.pop("remainingItemCount", None)
    result["metadata"] = metadata
    return result
