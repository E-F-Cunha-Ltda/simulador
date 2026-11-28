"""Cost Management Query projection -- the implementation moved to the generator package.

The projection is shared by the ``azure-sim`` Query route and the
``azure/cost-management-query-usage`` renderer, so the emulator's answer and the artifact are
the same function of the estate (the pattern ``render/_aws_read_api.py`` set for the AWS reads).
This module keeps the names the emulator and its tests import.
"""
from __future__ import annotations

from tools.synthetic_clouds.render._azure_cost_query import (
    GROUPING_DIMENSIONS,
    _build_lookups,
    _Lookups,
    build_columns,
    build_rows,
    project_cost_query,
    query_result,
    usage_date_cell,
)

__all__ = [
    "GROUPING_DIMENSIONS",
    "_Lookups",
    "_build_lookups",
    "build_columns",
    "build_rows",
    "project_cost_query",
    "query_result",
    "usage_date_cell",
]
