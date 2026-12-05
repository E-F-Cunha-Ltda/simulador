"""The content of the clusters seeded into kwok, as the cost planes see it (FEAT-004).

``scripts/export_cluster_content.py`` distils the ``bundle.json`` of each cloud into
``k8s_sim/fixtures/cluster_content.<cloud>.json`` (the generator is NOT imported: the content reaches the
service as versioned data, like ``clusters.json``). The kwok apiserver of that cluster holds the same
namespaces, workloads and pods, so the allocation, the Prometheus usage and the Kubecost allocation answered
here agree with what CloudPilot's own reads find in the cluster.

**What changes, and for whom.** A request whose cluster term names the seeded cluster of a cloud (its name, its
estate uuid or its native id) is answered from the bundle. Every other cluster of the 309 keeps the answer it
always had: the one-namespace constant of :mod:`allocation`. A cluster is "seeded" only if a fixture exists, so a
checkout without the fixtures behaves exactly as before.

**The cost split is the one CloudPilot's native allocation uses** (``providers/gcp.py:722``, recorded in the
bundle as ``expected.allocation_formula``): the day's cluster cost times ``0.6 x cpu_request_share + 0.4 x
memory_request_share``. ``cpuCost`` carries the CPU part and ``ramCost`` the memory part, so the allocations of a
day sum to the day's billed cost of the cluster. ``pvCost`` and ``networkCost`` are 0: the fixture carries no
volume price and no transfer, and a number there would be invented. A day without a billed cost has no
allocation.

**Usage** is :func:`usage_at`, the same pure function the generator and the seeder use (a copy: this package never
imports the generator; ``test_cluster_content.py`` pins it against the fixture's own ``expected`` table).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CLOUDS = ("aws", "azure", "gcp")

#: ``expected.allocation_formula`` of the bundle (CloudPilot ``providers/gcp.py:722``).
CPU_WEIGHT = Decimal("0.6")
MEMORY_WEIGHT = Decimal("0.4")
_HOURS_PER_DAY = Decimal(24)
_MIB = 1024**2


@dataclass(frozen=True)
class Content:
    """One seeded cluster: identity, workloads, pods and the per-day cost."""

    cloud: str
    name: str
    resource_uuid: str
    native_id: str
    as_of: str
    workloads: dict[tuple[str, str], dict[str, Any]]  # (namespace, name) -> workload
    pods: tuple[dict[str, Any], ...]
    cost_by_day: dict[str, Decimal]

    def terms(self) -> frozenset[str]:
        return frozenset({self.name, self.resource_uuid, self.native_id})


@lru_cache(maxsize=1)
def seeded_clusters() -> tuple[Content, ...]:
    """The seeded cluster of every cloud that has a fixture (none when no fixture is shipped)."""
    found: list[Content] = []
    for cloud in CLOUDS:
        path = FIXTURES / f"cluster_content.{cloud}.json"
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        cluster = data["cluster"]
        found.append(
            Content(
                cloud=cloud,
                name=cluster["name"],
                resource_uuid=cluster["resource_uuid"],
                native_id=cluster["cluster_id"],
                as_of=data["as_of"],
                workloads={(w["namespace"], w["name"]): w for w in data["workloads"]},
                pods=tuple(data["pods"]),
                cost_by_day={d["day"]: Decimal(d["billed_cost"]) for d in data["cost_days"]},
            )
        )
    return tuple(found)


def resolve(term: str | None) -> Content | None:
    """The seeded cluster a filter/selector term names, or ``None`` (any other cluster keeps the old answer)."""
    if term is None:
        return None
    return next((c for c in seeded_clusters() if term in c.terms()), None)


# ---------------------------------------------------------------------------------------------
# usage (a copy of generate/k8s_content.usage_at: the generator is not a dependency of this package)


def _digest(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "big")


def _round(value: float) -> int:
    return int(math.floor(value + 0.5))


def usage_at(workload: dict[str, Any], container: dict[str, Any], t: datetime, pod_uid: str = "") -> tuple[int, int]:
    """CPU (millicores) and memory (MiB) one container uses at ``t`` (UTC). Pure and deterministic."""
    t = t.astimezone(UTC)
    hour = t.hour + t.minute / 60.0
    diurnal = math.sin(2 * math.pi * (hour - 14.0) / 24.0 + math.pi / 2)  # peaks at 14:00
    weekly = 0.75 if t.weekday() >= 5 else 1.0
    stamp = t.strftime("%Y%m%d%H")
    noise = ((_digest(workload["uid"], container["name"], pod_uid, stamp) % 2001) - 1000) / 1000.0
    profile = workload["profile"]
    cpu = container["cpu_request_m"] * profile["cpu_ratio"] * weekly * (1 + 0.25 * diurnal + 0.06 * noise)
    if profile["peak_factor"] > 1.0 and diurnal > 0:
        cpu *= 1 + (profile["peak_factor"] - 1.0) * diurnal
    mem = container["mem_request_mi"] * profile["mem_ratio"] * (1 + 0.04 * diurnal + 0.02 * noise)
    if container.get("mem_limit_mi") is not None:
        mem = min(mem, float(container["mem_limit_mi"]))
    return max(1, _round(cpu)), max(1, _round(mem))


def namespace_usage(content: Content, at: datetime) -> dict[str, tuple[int, int]]:
    """Namespace -> (CPU millicores, memory bytes) summed over the pods' containers at ``at``."""
    totals: dict[str, list[int]] = {}
    for pod in content.pods:
        workload = content.workloads[(pod["namespace"], pod["workload"])]
        row = totals.setdefault(pod["namespace"], [0, 0])
        for container in workload["containers"]:
            cpu, mem = usage_at(workload, container, at, pod["uid"])
            row[0] += cpu
            row[1] += mem * _MIB
    return {ns: (cpu, mem) for ns, (cpu, mem) in sorted(totals.items())}


# ---------------------------------------------------------------------------------------------
# allocation


def _requests(content: Content) -> dict[tuple[str, str, str], tuple[int, int]]:
    """(namespace, controller, kind) -> (CPU request millicores, memory request MiB) over the pods."""
    rows: dict[tuple[str, str, str], list[int]] = {}
    for pod in content.pods:
        workload = content.workloads[(pod["namespace"], pod["workload"])]
        key = (pod["namespace"], pod["workload"], workload["kind"])
        row = rows.setdefault(key, [0, 0])
        for container in workload["containers"]:
            row[0] += container["cpu_request_m"]
            row[1] += container["mem_request_mi"]
    return {key: (cpu, mem) for key, (cpu, mem) in sorted(rows.items())}


def _window(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return start, start + timedelta(days=1)


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _day_rows(content: Content, day: date, namespace: str | None, controller: str | None) -> list[dict[str, Any]]:
    """The per-(namespace, controller) figures of one billed day; empty when the day has no cost."""
    cost = content.cost_by_day.get(day.isoformat())
    if cost is None:
        return []
    requests = _requests(content)
    total_cpu = sum(cpu for cpu, _ in requests.values()) or 1
    total_mem = sum(mem for _, mem in requests.values()) or 1
    rows: list[dict[str, Any]] = []
    for (ns, name, kind), (cpu_m, mem_mi) in requests.items():
        if (namespace is not None and ns != namespace) or (controller is not None and name != controller):
            continue
        cpu_cost = cost * CPU_WEIGHT * Decimal(cpu_m) / total_cpu
        ram_cost = cost * MEMORY_WEIGHT * Decimal(mem_mi) / total_mem
        rows.append(
            {
                "namespace": ns,
                "controller": name,
                "controllerKind": kind.lower(),
                "cpuCores": cpu_m / 1000,
                "cpuCoreHours": cpu_m / 1000 * 24,
                "ramBytes": float(mem_mi * _MIB),
                "ramByteHours": float(mem_mi * _MIB * 24),
                "cpuCost": float(cpu_cost),
                "ramCost": float(ram_cost),
            }
        )
    return rows


_SUMMED = ("cpuCoreHours", "ramByteHours", "cpuCost", "ramCost")
_AVERAGED = ("cpuCores", "ramBytes")


def _merge(rows: list[dict[str, Any]], key: str, cluster: str, start: datetime, end: datetime, days: int) -> dict[str, Any]:
    """One allocation from the rows that share ``key``: hours and costs add up, the averages are the mean."""
    first = rows[0]
    merged: dict[str, Any] = {
        "name": key,
        "properties": {
            "cluster": cluster,
            "namespace": first["namespace"],
            "controller": first["controller"],
            "controllerKind": first["controllerKind"],
        },
        "window": {"start": _rfc3339(start), "end": _rfc3339(end)},
        "start": _rfc3339(start),
        "end": _rfc3339(end),
        "minutes": float(_HOURS_PER_DAY * 60 * days),
    }
    for field in _SUMMED:
        merged[field] = sum(row[field] for row in rows)
    for field in _AVERAGED:
        # the rows of one key within a day are summed (several controllers), then averaged over the days
        merged[field] = sum(row[field] for row in rows) / max(1, len({row["day"] for row in rows}))
    merged["pvBytes"] = 0.0
    merged["pvByteHours"] = 0.0
    merged["networkTransferBytes"] = 0.0
    merged["pvCost"] = 0.0
    merged["networkCost"] = 0.0
    merged["totalCost"] = merged["cpuCost"] + merged["ramCost"] + merged["pvCost"] + merged["networkCost"]
    return merged


def _key(aggregate: str, row: dict[str, Any], cluster: str) -> str:
    if aggregate == "namespace":
        return str(row["namespace"])
    if aggregate == "namespace,controller":
        return f"{row['namespace']}/{row['controller']}"
    if aggregate == "controller":
        return str(row["controller"])
    return cluster


def allocation_sets(
    content: Content,
    start: date,
    end: date,
    *,
    accumulate_all: bool,
    aggregate: str,
    namespace: str | None,
    controller: str | None,
    kubecost: bool = False,
) -> list[dict[str, Any]]:
    """The allocation sets of the seeded cluster for ``[start, end]`` (one per day, or one for the window)."""
    days: list[tuple[date, list[dict[str, Any]]]] = []
    day = start
    while day <= end:
        rows = _day_rows(content, day, namespace, controller)
        for row in rows:
            row["day"] = day
        days.append((day, rows))
        day += timedelta(days=1)

    def build(selected: list[tuple[date, list[dict[str, Any]]]], span_start: datetime, span_end: datetime, count: int) -> dict[str, Any]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for _, rows in selected:
            for row in rows:
                grouped.setdefault(_key(aggregate, row, content.name), []).append(row)
        out = {key: _merge(rows, key, content.name, span_start, span_end, count) for key, rows in sorted(grouped.items())}
        if kubecost:
            for allocation in out.values():
                allocation.pop("minutes", None)
                allocation["cpuCoreRequestAverage"] = allocation["cpuCores"]
                allocation["ramByteRequestAverage"] = allocation["ramBytes"]
        return out

    if accumulate_all:
        window_start, _ = _window(start)
        _, window_end = _window(end)
        billed = [item for item in days if item[1]]
        if not billed:
            return []
        return [build(billed, window_start, window_end, (end - start).days + 1)]
    sets: list[dict[str, Any]] = []
    for current, rows in days:
        span_start, span_end = _window(current)
        sets.append(build([(current, rows)], span_start, span_end, 1) if rows else {})
    return sets
