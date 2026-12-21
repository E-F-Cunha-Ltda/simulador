"""Web resource plane: ``sites`` (Phase 6).

The read ``service_discovery.py (modulo do consumidor):374`` makes through
``WebSiteManagementClient.web_apps.list()``; what the estate backs is documented on
``projections/web.py``.

**The api-version strings are read off the installed client, not guessed**: the backend
declares ``azure-mgmt-web`` as a runtime dependency, and the client it installs sends
``api-version=2026-08-01`` (measured on the product's own runtime image, on the request
the SDK builds). The stable versions the service shipped before stay in the gate as
tolerance, so an older client is not answered with a 400 that reads as "this simulator
does not serve the sites".
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from azure_sim.api.common import get_estate, require_api_version, value_page
from azure_sim.projections.web import project_sites

router = APIRouter()

#: The api-version the installed client sends: ``azure-mgmt-web`` 11.1.0's
#: ``_configuration.py:51`` (``api_version: str = kwargs.pop("api_version", "2026-08-01")``).
#: Measured on the product's own runtime image: the request the SDK builds carries
#: ``api-version=2026-08-01``. A gate that refuses it answers the Azure 400 envelope and
#: the product logs ``azure_app_service_discovery_failed`` -- the App Services of the
#: account are never discovered.
_CLIENT_API_VERSIONS: frozenset[str] = frozenset({"2026-08-01"})

#: The stable versions of the sites list the service shipped before, kept as tolerance so
#: an older client is not answered with a 400 that reads as "this simulator does not serve
#: the sites".
_SITE_VERSIONS: frozenset[str] = (
    frozenset({"2023-12-01", "2024-04-01"}) | _CLIENT_API_VERSIONS
)


@router.get("/{scope:path}/providers/Microsoft.Web/sites")
async def web_apps(request: Request, scope: str = "") -> dict[str, Any]:
    """Return ``web_apps.list`` rows for the scope (``{value:[...]}``)."""
    require_api_version(request, _SITE_VERSIONS)
    return value_page(request, project_sites(get_estate(request)))
