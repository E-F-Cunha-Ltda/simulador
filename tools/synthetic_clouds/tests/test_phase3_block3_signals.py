"""Phase 3, Block 3: signals are threshold crossings of the estate's own metric series.

A signal exists only where a series really stays above the threshold; the coherence test below recomputes every run
from the raw points with its own loop (not ``derive_signals``) and demands equality with ``estate.signals``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from tools.synthetic_clouds.generate import estate_builder
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model import signals as sig
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.validate import integrity
from tools.synthetic_clouds.validate.integrity import IntegrityError


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(seed=123, profile="small", currency="USD")


def _independent_runs(estate: CanonicalEstate) -> set[tuple[str, str, str | None, datetime, datetime, datetime | None]]:
    """Every run of every percentage series, found by a plain scan of the points."""
    found = set()
    for series in estate.metrics:
        if series.metric_name not in sig.KIND_BY_METRIC:
            continue
        points = list(series.points)
        i = 0
        while i < len(points):
            if not points[i].value > 80.0:
                i += 1
                continue
            j = i
            while j + 1 < len(points) and points[j + 1].value > 80.0:
                j += 1
            after = points[j + 1].ts if j + 1 < len(points) else None
            found.add((series.resource_uuid, series.metric_name, series.node_id, points[i].ts, points[j].ts, after))
            i = j + 1
    return found


def test_signals_are_exactly_the_runs_found_by_an_independent_scan(estate: CanonicalEstate) -> None:
    stored = {(s.resource_uuid, s.metric_name, s.node_id, s.first_crossing, s.last_crossing, s.resolved_at) for s in estate.signals}
    assert stored == _independent_runs(estate)
    assert len(stored) == len(estate.signals) > 0


def test_every_signal_names_a_resource_and_a_real_crossing(estate: CanonicalEstate) -> None:
    ids = estate.resource_uuids()
    series = {(m.resource_uuid, m.metric_name, m.node_id): {p.ts: p.value for p in m.points} for m in estate.metrics}
    hour = timedelta(hours=1)
    for s in estate.signals:
        assert s.resource_uuid in ids
        values = series[(s.resource_uuid, s.metric_name, s.node_id)]
        assert s.threshold == 80.0 == sig.THRESHOLD_PERCENT and s.kind in sig.SIGNAL_KINDS
        at = s.first_crossing
        while at <= s.last_crossing:
            assert values[at] > s.threshold
            at += hour
        assert values.get(s.first_crossing - hour, 0.0) <= s.threshold
        if s.resolved_at is None:
            assert s.last_crossing == max(values)
        else:
            assert s.resolved_at == s.last_crossing + hour and values[s.resolved_at] <= s.threshold


def test_only_percentage_series_yield_signals(estate: CanonicalEstate) -> None:
    metered = {m.metric_name for m in estate.metrics}
    assert any(name not in sig.KIND_BY_METRIC for name in metered)  # counts/bytes exist and are ignored
    assert {s.metric_name for s in estate.signals} <= set(sig.KIND_BY_METRIC)


def test_two_builds_are_identical() -> None:
    first = build_estate(seed=42, profile="small", currency="USD")
    second = build_estate(seed=42, profile="small", currency="USD")
    assert first.signals == second.signals and len(first.signals) > 0


def test_signals_do_not_change_what_the_estate_already_held(estate: CanonicalEstate) -> None:
    """The field is additive: the estate without it is the estate of Block 2 (same resources, lines and series)."""
    bare = replace(estate, signals=())
    assert bare.resources == estate.resources and bare.billing_lines == estate.billing_lines and bare.metrics == estate.metrics


def test_the_observation_instant_is_the_iac_snapshot_capture_instant(estate: CanonicalEstate) -> None:
    now = sig.observation_instant(estate.sim_now)
    assert now == datetime.combine(estate.sim_now, estate_builder._MIDDAY, tzinfo=UTC)
    assert {snapshot.captured_at for snapshot in estate.iac_snapshots} == {now}


def test_runs_are_open_or_resolved_as_of_the_observation_instant(estate: CanonicalEstate) -> None:
    now = sig.observation_instant(estate.sim_now)
    opened = [s for s in estate.signals if sig.is_open_at(s, now)]
    assert opened, "seed 123 holds runs that cover the observation instant"
    for s in estate.signals:
        if sig.is_open_at(s, now):
            assert s.first_crossing <= now and (s.resolved_at is None or s.resolved_at > now)
        elif sig.started_by(s, now):
            assert s.resolved_at is not None and s.resolved_at <= now


def test_a_signal_without_a_crossing_is_refused(estate: CanonicalEstate) -> None:
    integrity._check_signal_integrity(estate)
    bogus = replace(estate.signals[0], first_crossing=estate.signals[0].first_crossing - timedelta(hours=1))
    with pytest.raises(IntegrityError):
        integrity._check_signal_integrity(replace(estate, signals=(bogus, *estate.signals[1:])))
    with pytest.raises(IntegrityError):
        integrity._check_signal_integrity(replace(estate, signals=estate.signals[1:]))


def test_an_orphan_signal_is_refused(estate: CanonicalEstate) -> None:
    orphan = replace(estate.signals[0], resource_uuid="not-a-resource")
    with pytest.raises(IntegrityError, match="orphan signal"):
        integrity._check_signal_integrity(replace(estate, signals=(orphan, *estate.signals)))
