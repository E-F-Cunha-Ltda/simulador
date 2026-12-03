"""Extend the azure-sim estate window to today (UTC), idempotently.

The estate is built in memory at start and ends at the profile window; the CloudPilot
ingestion needs it to reach the current day. This is ``Ensure-Estate`` from
``deploy/synthetic-clouds/integration/ensure-cloudpilot.ps1`` in stdlib Python, so it runs
inside the generator image against the in-network name.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import UTC, date, datetime

EPOCH = date(2026, 1, 1)  # the canonical epoch of the estate (see ensure-cloudpilot.ps1)
BASE = os.environ.get("AZURE_SIM_URL", "http://azure-sim:8080").rstrip("/")
QUERY_PATH = (
    "/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.CostManagement/query"
    "?api-version=2025-03-01"
)
QUERY_BODY = {
    "type": "ActualCost",
    "timeframe": "Custom",
    "dataset": {
        "granularity": "Daily",
        "aggregation": {"CostInBillingCurrency": {"name": "Cost", "function": "Sum"}},
        "grouping": [{"type": "Dimension", "name": "BillingPeriodStartDate"}],
    },
}


def _post(path: str, body: dict[str, object] | None, timeout: int) -> dict[str, object]:
    data = json.dumps(body).encode() if body is not None else b""
    request = urllib.request.Request(  # noqa: S310 - fixed http base from the container env
        BASE + path, data=data, method="POST", headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        payload: dict[str, object] = json.loads(response.read() or b"{}")
        return payload


def estate_max_day() -> date | None:
    payload = _post(QUERY_PATH, QUERY_BODY, timeout=180)
    properties = payload.get("properties")
    rows = properties.get("rows", []) if isinstance(properties, dict) else []
    days = [date.fromisoformat(str(row[1])[:10]) for row in rows]
    return max(days) if days else None


def main() -> int:
    today = datetime.now(UTC).date()
    days = (today - EPOCH).days + 1
    current = estate_max_day()
    if current is None:
        print("estate returned no rows", file=sys.stderr)
        return 1
    if current >= today:
        print(f"estate window covers today (max {current}, {days} days)")
        return 0
    print(f"estate ends {current}; refreshing to {days} days")
    _post(f"/admin/estate/refresh?days={days}", None, timeout=900)
    after = estate_max_day()
    if after is None or after < today:
        print(f"estate refresh did not reach today (max {after})", file=sys.stderr)
        return 1
    print(f"estate refreshed (max {after})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
