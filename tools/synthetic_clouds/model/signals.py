"""Signals: threshold crossings of the estate's own hourly metric series (Phase 3, Block 3).

A :class:`Signal` is one *run* of consecutive hourly points of one series that stay above a threshold.
It is a fact about the data the estate already holds, not a new entity: the alarms, alerts and
activity-log entries the emulators serve are projections of these runs, so the alarm screen and the
metric chart cannot disagree. The coherence test recomputes every signal from the series.

**The rule is fixed and the numbers are synthetic.** Nothing in the canonical model represents an
operator's alerting configuration, so the threshold is declared once here, as *configuration*, the same
way ``azure_sim.projections.alerts.THRESHOLD`` declares its own (and it is the same number on the same
0..100 scale). It is not a provider default and no provider document publishes it:

* :data:`THRESHOLD_PERCENT` -- a point crosses when its value is strictly greater than this;
* :data:`MIN_CONSECUTIVE_POINTS` -- a run needs this many consecutive hourly points; it is also the
  ``EvaluationPeriods`` / ``DatapointsToAlarm`` the CloudWatch alarm projection reports, so the alarm
  and the signal agree on what "breaching" means.

Only series whose unit is a percentage can be compared with a percentage threshold; the closed table
:data:`KIND_BY_METRIC` names them. A series outside the table (counts, bytes) yields no signal rather than
a guessed limit.

The module is pure: it reads :class:`MetricSeries` and returns :class:`Signal`; there is no random draw and
no clock, every timestamp is one of the series' own point timestamps.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from tools.synthetic_clouds.model.metrics import MetricSeries

#: Synthetic alerting configuration (see the module docstring): percent, strictly greater than.
THRESHOLD_PERCENT = 80.0
#: Consecutive hourly points a run needs to be a signal.
MIN_CONSECUTIVE_POINTS = 1
#: The grain of the estate's series (``estate_builder._METRIC_HOURS_PER_DAY`` = 24 points a day).
POINT_STEP = timedelta(hours=1)

#: The instant the estate observes itself at: ``sim_now`` at 12:00 UTC, the ``captured_at`` of every IaC
#: snapshot (``estate_builder._MIDDAY``). Alarms, alerts and events are read *as of* this instant: a run is open when
#: it covers it, and what starts later has not happened yet.
OBSERVATION_TIME = time(12, 0, 0)

KIND_CPU_HIGH = "cpu_high"
KIND_MEMORY_HIGH = "memory_high"
KIND_STORAGE_HIGH = "storage_high"

#: ``metric_name`` of a percentage series -> the kind of signal its crossing is. The names are the estate's
#: own: ``cpu_utilization`` / ``memory_utilization`` (every provider) and the CloudWatch ``MetricName`` the
#: ElastiCache / Amazon MQ series carry verbatim (``generate/aws_extension.py``), restricted to the ones the
#: CloudWatch pages define with the unit ``Percent``.
KIND_BY_METRIC: dict[str, str] = {
    "cpu_utilization": KIND_CPU_HIGH,
    "memory_utilization": KIND_MEMORY_HIGH,
    "CPUUtilization": KIND_CPU_HIGH,
    "EngineCPUUtilization": KIND_CPU_HIGH,
    "CpuUtilization": KIND_CPU_HIGH,
    "SystemCpuUtilization": KIND_CPU_HIGH,
    "DatabaseMemoryUsagePercentage": KIND_MEMORY_HIGH,
    "HeapUsage": KIND_MEMORY_HIGH,
    "StorePercentUsage": KIND_STORAGE_HIGH,
}

SIGNAL_KINDS: frozenset[str] = frozenset(KIND_BY_METRIC.values())


@dataclass(slots=True, frozen=True)
class Signal:
    """One run of a series above :data:`THRESHOLD_PERCENT`, bound to a resource (FK -> ``Resource`` uuid)."""

    resource_uuid: str
    metric_name: str  # the series' own ``metric_name``
    node_id: str | None  # the series' own ``node_id`` (ElastiCache nodes), else ``None``
    kind: str  # one of :data:`SIGNAL_KINDS`
    threshold: float
    first_crossing: datetime  # timestamp of the first point above the threshold
    last_crossing: datetime  # timestamp of the last point of the run above the threshold
    resolved_at: datetime | None  # timestamp of the first healthy point after the run; ``None`` while open

    @property
    def is_open(self) -> bool:
        """The run reaches the series' last point, so nothing has resolved it."""
        return self.resolved_at is None


def derive_signals(series: Iterable[MetricSeries]) -> tuple[Signal, ...]:
    """Every run of every percentage series, ordered by resource, metric, node and start."""
    found: list[Signal] = []
    for item in series:
        kind = KIND_BY_METRIC.get(item.metric_name)
        if kind is None:
            continue
        found.extend(_runs(item, kind))
    found.sort(key=lambda s: (s.resource_uuid, s.metric_name, s.node_id or "", s.first_crossing))
    return tuple(found)


def _runs(item: MetricSeries, kind: str) -> list[Signal]:
    points = sorted(item.points, key=lambda p: p.ts)
    runs: list[Signal] = []
    start = 0
    while start < len(points):
        if points[start].value <= THRESHOLD_PERCENT:
            start += 1
            continue
        end = start
        while (
            end + 1 < len(points)
            and points[end + 1].value > THRESHOLD_PERCENT
            and points[end + 1].ts - points[end].ts == POINT_STEP
        ):
            end += 1
        if end - start + 1 >= MIN_CONSECUTIVE_POINTS:
            after = points[end + 1].ts if end + 1 < len(points) else None
            runs.append(
                Signal(
                    resource_uuid=item.resource_uuid,
                    metric_name=item.metric_name,
                    node_id=item.node_id,
                    kind=kind,
                    threshold=THRESHOLD_PERCENT,
                    first_crossing=points[start].ts,
                    last_crossing=points[end].ts,
                    resolved_at=after,
                )
            )
        start = end + 1
    return runs


def observation_instant(sim_now: date) -> datetime:
    """The estate's own `now`: ``sim_now`` at :data:`OBSERVATION_TIME`, UTC."""
    return datetime.combine(sim_now, OBSERVATION_TIME, tzinfo=UTC)


def is_open_at(signal: Signal, now: datetime) -> bool:
    """The run has started by ``now`` and nothing healthy has been observed by ``now``."""
    return signal.first_crossing <= now and (signal.resolved_at is None or signal.resolved_at > now)


def started_by(signal: Signal, now: datetime) -> bool:
    """The run's first crossing is not after ``now`` (it is part of the history as of ``now``)."""
    return signal.first_crossing <= now