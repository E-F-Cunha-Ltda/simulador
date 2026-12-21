"""SQL resource plane: ``servers`` and ``servers/{server}/databases`` (Phase 6).

The two reads ``service_discovery.py (modulo do consumidor):412`` and
``resources.py (modulo do consumidor):91`` make, and they are one conversation:
that caller takes the resource group out of a served server id (``server.id.split("/")[4]``)
and passes it, plus the server name, straight back into ``databases.list_by_server``. The
derivation behind the servers the estate never modelled is documented on
``projections/sql.py``; what belongs here is the routing and the two gates.

The databases path is served under ``{scope:path}`` like the rest, so ONE route answers both
the resource-group-scoped call the SDK builds and a subscription-scoped one. The server name
is read out of the path and the subscription out of the scope, because a server name is not
unique across the estate's subscriptions.

**The api-version strings are read off the installed client, not guessed**: the backend
declares ``azure-mgmt-sql`` as a runtime dependency, and the client it installs
(``azure-mgmt-sql`` 5.0.0b2) sends ``api-version=2026-08-01-preview`` on BOTH operations
this router serves — the servers list and the databases list by server (measured on the
product's own runtime image, on the request the SDK builds). The versions of the previous
client (``4.0.0b24``) stay in the gate as tolerance, so an older client is not answered
with a 400 that reads as "this simulator does not serve the SQL servers".
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from azure_sim.api.common import get_estate, require_api_version, value_page
from azure_sim.projections.arm import subscription_in_scope
from azure_sim.projections.sql import project_databases, project_servers

router = APIRouter()

#: The api-version the installed client sends: ``azure-mgmt-sql`` 5.0.0b2's
#: ``_configuration.py:52`` (``api_version: str = kwargs.pop("api_version", "2026-08-01-preview")``).
#: Measured on the product's own runtime image: BOTH operations the discovery makes (the
#: servers list and the databases list by server) carry ``api-version=2026-08-01-preview``.
_CLIENT_API_VERSIONS: frozenset[str] = frozenset({"2026-08-01-preview"})

#: The api-versions read off the installed ``azure-mgmt-sql`` 4.0.0b24 operation builders,
#: kept as tolerance so an older client is not answered with a 400 that reads as "this
#: simulator does not serve the SQL servers".
_SERVER_VERSIONS: frozenset[str] = (
    frozenset({"2024-11-01-preview"}) | _CLIENT_API_VERSIONS
)
_DATABASE_VERSIONS: frozenset[str] = (
    frozenset({"2023-02-01-preview"}) | _CLIENT_API_VERSIONS
)


@router.get("/{scope:path}/providers/Microsoft.Sql/servers")
async def servers(request: Request, scope: str = "") -> dict[str, Any]:
    """Return ``servers.list`` rows for the scope (``{value:[...]}``)."""
    require_api_version(request, _SERVER_VERSIONS)
    return value_page(request, project_servers(get_estate(request)))


@router.get("/{scope:path}/providers/Microsoft.Sql/servers/{server_name}/databases")
async def databases(request: Request, server_name: str, scope: str = "") -> dict[str, Any]:
    """Return the databases of ``server_name`` under ``scope`` (``{value:[...]}``)."""
    require_api_version(request, _DATABASE_VERSIONS)
    return value_page(
        request,
        project_databases(
            get_estate(request),
            server_name,
            subscription_id=subscription_in_scope(scope),
        ),
    )
