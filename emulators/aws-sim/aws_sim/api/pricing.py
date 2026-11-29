"""The AWS Price List Query API over the JSON-1.1 protocol (Phase 3, Block 5).

Target prefix ``AWSPriceListService`` (read from the botocore model by :class:`json_wire.JsonWire`), served on the endpoint root.
Operations: ``GetProducts``, ``DescribeServices`` and ``GetAttributeValues`` (the three the Price List Query API pages
define for finding products; ``ListPriceLists`` and ``GetPriceListFileUrl`` are bulk-file operations and are not served).
The service is global and answers the same for every account and region, so it is not scoped by the SigV4 credential.

Errors are the ones the pages list: ``InvalidParameterException``, ``NotFoundException`` and ``InvalidNextTokenException``
(HTTP 400); ``ExpiredNextTokenException``, ``AccessDeniedException``, ``ThrottlingException`` and ``InternalErrorException``
have no trigger in this emulator.
"""
from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import json_wire
from aws_sim.json_wire import JsonApiError
from aws_sim.projections import pricing

WIRE = json_wire.JsonWire("pricing")

_ACTIONS: frozenset[str] = frozenset({"GetProducts", "DescribeServices", "GetAttributeValues"})


def supported_actions() -> tuple[str, ...]:
    return tuple(sorted(_ACTIONS))


def dispatch(estate: CanonicalEstate, operation: str, body: dict[str, Any]) -> dict[str, Any]:
    """Answer one Price List request, returning the result dict."""
    try:
        if operation == "GetProducts":
            return pricing.get_products(estate, body)
        if operation == "DescribeServices":
            return pricing.describe_services(estate, body)
        if operation == "GetAttributeValues":
            return pricing.get_attribute_values(estate, body)
    except pricing.InvalidParameter as exc:
        raise JsonApiError("InvalidParameterException", str(exc)) from exc
    except pricing.NotFound as exc:
        raise JsonApiError("NotFoundException", str(exc)) from exc
    except pricing.InvalidNextToken as exc:
        raise JsonApiError("InvalidNextTokenException", str(exc)) from exc
    raise JsonApiError(
        "UnknownOperationException",
        f"Operation {operation} is not served by the Price List simulator. Supported: {', '.join(supported_actions())}.",
    )


def render(estate: CanonicalEstate, target: str | None, body: dict[str, Any]) -> str:
    """Render the JSON body for an ``X-Amz-Target`` request."""
    operation = WIRE.operation_for_target(target)
    if operation is None:
        raise JsonApiError("UnknownOperationException", f"Target {target!r} is not served.")
    return WIRE.render_result(dispatch(estate, operation, body))
