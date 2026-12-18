"""The bundle's billing window is a parameter, not the profile's fixed 45/120 days (2026-12-06).

The HML profiles carry 45 (``small``) and 120 (``medium``) days of billing, which is what the AKS
``cost_days`` reflects — and the Azure projection had to wrap that profile to answer a wall-clock month
(docs/k8s-kwok-clusters.md, limite 16). Measured on vps-02 on 2026-12-06: the bundle had 45 cost days and the
product asked for 213. ``--sim-start``/``--window-days`` make the bundle carry the requested window, and the
resource set keeps what the profile implies.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.k8s_content.bundle import build_bundle
from tools.synthetic_clouds.model.azure_arm import arm_resource_id
from tools.synthetic_clouds.render._azure_cost_query import project_cost_query
from tools.synthetic_clouds.scenarios.emit import apply_all

_SEVEN_MONTHS = 213
_AS_OF = "2026-12-06T12:00:00Z"
_SIM_START = date(2026, 5, 8)


def test_a_seven_month_window_carries_one_cost_day_per_day() -> None:
    bundle = build_bundle(
        "azure", _AS_OF, sim_start=_SIM_START, window_days=_SEVEN_MONTHS
    )
    days = bundle["content"]["cost_days"]
    assert len(days) == _SEVEN_MONTHS, len(days)
    assert days[0]["day"] == _SIM_START.isoformat()
    assert days[-1]["day"] == "2026-12-06"
    assert bundle["window_days"] == _SEVEN_MONTHS
    assert bundle["estate"]["sim_now"] == "2026-12-06"


def test_without_the_parameters_the_profile_window_is_unchanged() -> None:
    bundle = build_bundle("azure", "2026-02-10T12:00:00Z")
    # The azure HML profile is "small": the estate's window runs from 2026-01-01 and the as-of cuts it at
    # 2026-02-10, so the bundle carries the 41 billed days — the same behaviour as before the parameters.
    days = bundle["content"]["cost_days"]
    assert days[0]["day"] == "2026-01-01"
    assert days[-1]["day"] == "2026-02-10"
    assert len(days) == 41

def test_the_pin_keeps_the_bundle_on_the_cluster_the_workspace_knows() -> None:
    """The largest-cost rule changes winner with the window; the pin is what keeps the bundle on the same cluster.

    Measured on vps-02 on 2026-12-06: widening the window to 213 days made the bundle describe aks_cluster-0016
    while CloudPilot asked about aks_cluster-0043_FINAL_v2, and every Cost Management query answered zero rows.
    The cluster is published as aks-cluster-0043 since SIM-K8S-F1 removed the off-standard names.
    """
    pinned = build_bundle(
        "azure",
        "2026-12-06T12:00:00Z",
        sim_start=date(2026, 5, 8),
        window_days=213,
        cluster_pin="aks-cluster-0043",
    )
    assert pinned["content"]["identity"]["name"] == "aks-cluster-0043"
    assert len(pinned["content"]["cost_days"]) == 213

    free = build_bundle("azure", "2026-12-06T12:00:00Z", sim_start=date(2026, 5, 8), window_days=213)
    # Without the pin the rule picks whatever bills the most in the window — which is the bug, not the contract.
    assert "identity" in free["content"]


def test_the_bundle_cost_days_equal_the_served_estate_rows_when_the_windows_match() -> None:
    """K8S-FINAL R2: with the served estate's window the bundle ``cost_days`` are exactly its rows.

    The HML azure-sim estate is the canonical epoch through the day of ``K8S_AS_OF`` — on
    2026-12-18, ``window_days=352`` from 2026-01-01. Built with those same window parameters,
    ``_cost_days`` and the subscription-scope Query (``project_cost_query``) read the same estate
    billing lines for the cluster's managedClusters resource; day by day, to the Decimal.

    This is the equality required when the bundle is kept as the namespace-rateio source. After
    K8S-FINAL R2 the node resource group answer itself no longer reads the bundle: it is the
    subscription projection of the served estate (verified in the azure-sim tests).
    """
    bundle = build_bundle(
        "azure",
        "2026-12-18T12:00:00Z",
        seed=123,
        profile="small",
        sim_start=date(2026, 1, 1),
        window_days=352,
        cluster_pin="aks-cluster-0043",
    )
    content = bundle["content"]
    estate = apply_all(build_estate(123, "small", "USD", window_days=352))
    resource = next(
        r for r in estate.resources if r.identity.uuid == content["identity"]["resource_uuid"]
    )
    arm = arm_resource_id(resource, seed=estate.seed)
    assert arm is not None
    rows = project_cost_query(
        estate,
        granularity="daily",
        aggregations={"totalCost": "Cost"},
        dimensions=["ResourceId"],
    )["rows"]
    projected = {str(row[1]): Decimal(str(row[0])) for row in rows if row[2] == arm}
    bundled = {day["day"].replace("-", ""): Decimal(day["billed_cost"]) for day in content["cost_days"]}
    assert len(bundled) == 352 and len(projected) == 352
    assert bundled == projected
