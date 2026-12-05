"""Idempotent seed of the HML CloudPilot *configuration* the cost screens need.

Budgets and cost-dimension rules, created through CloudPilot's own API, sized by the estate's
measured monthly cost. Runs INSIDE ``hml-backend`` (``deploy/vps02/scripts/seed-hml-config.ps1``
pipes it to ``python -`` over ssh), so it reaches the API on localhost and reads the admin login
from the container's own ``ADMIN_BOOTSTRAP_*`` env; no secret crosses the wire or is printed.

Nothing is written to the database directly. A budget or rule whose name already exists is left
alone, so a re-run creates only what is missing (and never rewrites a hand-tuned limit).

Budget sizing: the limit is ``ceil(monthly_cost / 500) * 500`` of the provider's own last 30
complete days, computed from ``POST /costs/analyze`` - the same reader the cost screens use. No
number is invented; a provider with no data is skipped with a printed reason.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
import urllib.error
import urllib.request

API = os.environ.get("HML_API", "http://127.0.0.1:8000/api/v1").rstrip("/")
OWNER = "admin@cloudpilot.io"
BUDGET_ROUND = 500  # round a provider's monthly cost up to this step
ALERT_THRESHOLDS = (80, 100)

# One rule per provider (account matcher) plus two tag rules, using the values the estate really
# carries (measured 2026-12-04: AWS tags env/cost_center/app are "env-<account>"/"cost_center-<account>"/"app-<account>").
TAG_RULES = (
    ("HML environment: env-911368690069", "environment", "env-911368690069", "env", "env-911368690069"),
    ("HML cost center: cost_center-911368690069", "cost_center", "cost_center-911368690069", "cost_center", "cost_center-911368690069"),
)
DRY_RUN = False


def call(method: str, path: str, body: object | None = None, token: str | None = None) -> tuple[int, object]:
    # Dry run keeps every read (login, account list, measured cost) REAL and fakes only the writes,
    # so the printed plan is the plan the real run would execute.
    writes = method != "GET" and not path.startswith(("/costs/analyze", "/auth/login"))
    if DRY_RUN and writes:
        keys = sorted(body) if isinstance(body, dict) else None
        print(f"DRY-RUN {method} {path}" + (f" body_keys={keys}" if keys else ""))
        return 201, {"id": "dry-run"}
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(API + path, data=data, method=method, headers=headers)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"detail": raw[:300].decode(errors="replace")}


def unwrap(result: object, key: str = "data") -> list:
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        for candidate in (key, "items", "data", "findings"):
            value = result.get(candidate)
            if isinstance(value, list):
                return value
    return []


def monthly_cost(token: str, provider: str) -> float | None:
    end = dt.date.today() - dt.timedelta(days=1)
    start = end - dt.timedelta(days=29)
    body = {"start_date": start.isoformat(), "end_date": end.isoformat(), "provider": provider}
    status, result = call("POST", "/costs/analyze", body, token)
    if status != 200 or not isinstance(result, dict):
        print(f"{provider}: analyze HTTP {status} - skipped")
        return None
    total = result.get("total_cost")
    if not result.get("data_available") or total is None or float(total) <= 0:
        print(f"{provider}: no data available ({result.get('reason')}) - skipped")
        return None
    return float(total)


def seed_budgets(token: str, accounts: list[dict]) -> int:
    status, listing = call("GET", "/finops/budgets?page_size=100", token=token)
    existing = {str(item.get("name")) for item in unwrap(listing, "items")} if status == 200 else set()
    print(f"budgets: HTTP {status}, {len(existing)} already present")
    failures = 0
    for account in accounts:
        provider = str(account.get("provider", "")).lower()
        account_id = str(account.get("id", ""))
        name = f"HML {provider} account monthly (synthetic)"
        total = monthly_cost(token, provider)
        if total is None:
            continue
        limit = math.ceil(total / BUDGET_ROUND) * BUDGET_ROUND
        if name in existing:
            print(f"budget {name!r}: exists (limit stays as it is; measured monthly {total:.2f})")
            continue
        body = {
            "name": name,
            "type": "cost",
            "limitUsd": limit,
            "period": "monthly",
            "autoReset": True,
            "scope": {
                "kind": "account",
                "value": account_id,
                "provider": provider,
                "displayLabel": account.get("name", account_id),
            },
            "alertTiers": [
                {"thresholdPercent": 80, "trigger": "actual", "channel": "email", "recipients": [OWNER], "severity": "warning"},
                {"thresholdPercent": 100, "trigger": "forecast", "channel": "email", "recipients": [OWNER], "severity": "critical"},
            ],
            "owner": OWNER,
        }
        print(f"budget {name!r}: measured monthly {total:.2f} -> limit {limit} USD")
        status, result = call("POST", "/finops/budgets", body, token)
        print(f"budget {name!r}: HTTP {status}")
        failures += status not in (200, 201)
    return failures


def seed_rules(token: str, accounts: list[dict]) -> int:
    status, listing = call("GET", "/cost-dimensions/rules", token=token)
    existing = {str(item.get("name")) for item in unwrap(listing)} if status == 200 else set()
    print(f"cost dimension rules: HTTP {status}, {len(existing)} already present")
    failures = 0
    rules = []
    for priority, account in enumerate(accounts, start=10):
        provider = str(account.get("provider", "")).lower()
        rules.append(
            (
                f"HML provider split: {provider}",
                "provider",
                provider,
                [{"field": "account", "op": "eq", "value": str(account.get("id"))}],
                priority,
            )
        )
    for name, dimension_key, dimension_value, tag_key, tag_value in TAG_RULES:
        rules.append((name, dimension_key, dimension_value, [{"field": "tag", "op": "eq", "key": tag_key, "value": tag_value}], 50))
    for name, dimension_key, dimension_value, matchers, priority in rules:
        if name in existing:
            print(f"rule {name!r}: exists")
            continue
        body = {
            "name": name,
            "description": f"Seeded from the estate tags/accounts (deploy/vps02/bin/seed_hml_config.py).",
            "dimension_key": dimension_key,
            "dimension_value": dimension_value,
            "matchers": matchers,
            "priority": priority,
        }
        status, result = call("POST", "/cost-dimensions/rules", body, token)
        print(f"rule {name!r}: HTTP {status}")
        failures += status not in (200, 201)
    return failures


def main() -> int:
    global DRY_RUN
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="print the calls, write nothing")
    parser.add_argument("--budgets-only", action="store_true")
    parser.add_argument("--rules-only", action="store_true")
    args = parser.parse_args()
    DRY_RUN = args.dry_run

    email = os.environ.get("ADMIN_BOOTSTRAP_EMAIL", "")
    password = os.environ.get("ADMIN_BOOTSTRAP_SECRET", "")
    if not email or not password:
        print("ADMIN_BOOTSTRAP_EMAIL / ADMIN_BOOTSTRAP_SECRET missing in the container env", file=sys.stderr)
        return 2
    status, login = call("POST", "/auth/login", {"email": email, "password": password})
    token = login.get("access_token") if isinstance(login, dict) else None
    if status not in (200, 201) or not token:
        print(f"login failed: HTTP {status}", file=sys.stderr)
        return 2

    status, accounts_result = call("GET", "/cloud-accounts/", token=token)
    accounts = [a for a in unwrap(accounts_result) if isinstance(a, dict) and a.get("provider")]
    print(f"cloud accounts: HTTP {status}, {len(accounts)}")
    if len(accounts) != 3:
        print("expected the three synthetic accounts; refusing to size budgets from a partial estate", file=sys.stderr)
        return 3

    failures = 0
    if not args.rules_only:
        failures += seed_budgets(token, accounts)
    if not args.budgets_only:
        failures += seed_rules(token, accounts)
    print(f"done, failures={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
