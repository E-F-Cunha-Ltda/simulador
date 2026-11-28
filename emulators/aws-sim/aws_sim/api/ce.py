"""Cost Explorer over the AWS JSON protocol.

Two operations, matching the audit's call sites: ``GetCostAndUsage`` (seven of the eight
sites) and ``GetDimensionValues``. A request without a ``TimePeriod`` is refused with
``ValidationException`` — the same code CE itself uses — rather than answered with an
empty result that would look like absence.
"""

from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import json_wire
from aws_sim.json_wire import JsonApiError
from aws_sim.projections import ce

WIRE = json_wire.JsonWire("ce")

#: Commitment reads (FEAT-002). The estate cannot back their VALUES (see ``dispatch``), so they
#: answer the documented "no data" outcome instead of a number.
_DATA_UNAVAILABLE: frozenset[str] = frozenset(
    {"GetSavingsPlansCoverage", "GetSavingsPlansUtilization", "GetReservationUtilization"}
)
_PURCHASE_RECOMMENDATIONS: frozenset[str] = frozenset(
    {"GetSavingsPlansPurchaseRecommendation", "GetReservationPurchaseRecommendation"}
)
_ACTIONS: frozenset[str] = frozenset(
    {"GetCostAndUsage", "GetDimensionValues"} | _DATA_UNAVAILABLE | _PURCHASE_RECOMMENDATIONS
)


def supported_actions() -> tuple[str, ...]:
    """The operations this slice answers, sorted."""
    return tuple(sorted(_ACTIONS))


def _time_period(body: dict[str, Any]) -> dict[str, Any]:
    time_period = body.get("TimePeriod")
    if not isinstance(time_period, dict) or "Start" not in time_period or "End" not in time_period:
        raise JsonApiError("ValidationException", "TimePeriod with Start and End is required.")
    return time_period


def dispatch(estate: CanonicalEstate, operation: str, body: dict[str, Any]) -> dict[str, Any]:
    """Answer one Cost Explorer JSON request, returning the result dict."""
    if operation == "GetCostAndUsage":
        return ce.get_cost_and_usage(
            estate,
            time_period=_time_period(body),
            granularity=str(body.get("Granularity") or ce.GRANULARITY_DAILY),
            metrics=body.get("Metrics"),
            group_by=body.get("GroupBy"),
        )
    if operation == "GetDimensionValues":
        return ce.get_dimension_values(
            estate,
            time_period=_time_period(body),
            dimension=str(body.get("Dimension") or ""),
            search_string=str(body.get("SearchString") or ""),
        )
    if operation in _DATA_UNAVAILABLE:
        # The page documents ``DataUnavailableException`` (HTTP 400) for these three. The
        # estate has no reservation, and its only AWS commitments are placeholder-sized Savings
        # Plans with a binary Used/Unused status: no utilization or coverage figure can be
        # DERIVED from that, and inventing a percentage is what this refuses. The consumer
        # already treats the exception as "Cost Explorer has no answer" (commitments.py:242).
        raise JsonApiError("DataUnavailableException", f"{operation}: the requested data is unavailable.")
    if operation == "GetSavingsPlansPurchaseRecommendation":
        # Every member of the response is an object whose values are AWS-computed estimates
        # (``Summary``, ``Metadata.RecommendationId`` ...). The estate has no source for any of
        # them, so none is emitted: an empty document, which the consumer reads as "no
        # recommendation" (commitment_recommendations.py:137-139).
        return {}
    if operation == "GetReservationPurchaseRecommendation":
        # ``Recommendations`` is a documented array; an empty one is the estate saying it has
        # nothing to recommend. (The consumer indexes ``[0]`` and reports "unavailable"; that
        # is recorded as a CloudPilot-side finding, not worked around here.)
        return {"Recommendations": []}
    raise JsonApiError(
        "UnknownOperationException",
        f"Operation {operation} is not served by the Cost Explorer simulator. "
        f"Supported: {', '.join(supported_actions())}.",
    )


def render(estate: CanonicalEstate, target: str | None, body: dict[str, Any]) -> str:
    """Render the JSON body for an ``X-Amz-Target`` request."""
    operation = WIRE.operation_for_target(target)
    if operation is None:
        raise JsonApiError("UnknownOperationException", f"Target {target!r} is not served.")
    return WIRE.render_result(dispatch(estate, operation, body))
