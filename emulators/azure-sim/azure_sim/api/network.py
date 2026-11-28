"""Network resource plane: ``networkSecurityGroups`` (Phase 6).

The read ``security.py (modulo do consumidor):107`` makes, and the one
endpoint in this package whose correct answer is an empty list: the estate models no
network security group at all, so the projector returns no rows. The reasons both
directions of invention are worse than an empty answer are on
``projections/network.py``, next to the projector that makes the choice.

The api-version is read off the installed ``azure-mgmt-network``
``build_network_security_groups_list_all_request`` default, and the URL template of that
same builder is the one served below — neither is a guess. The installed client is
``33.1.0``, whose default is ``2026-03-01``; ``2025-05-01`` stays published because it is
the default of the previous builder and a client may still ask for it.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from azure_sim.api.common import get_estate, require_api_version, value_page
from azure_sim.projections.network import project_network_security_groups

router = APIRouter()

#: Read off the installed ``azure-mgmt-network`` operation builder.
#:
#: Two versions are published here, and both are read off the installed client
#: rather than guessed: ``2026-03-01`` is the default of the ``33.1.0``
#: ``build_network_security_groups_list_all_request`` (the version the CloudPilot
#: Azure SDK sends) and ``2025-05-01`` is the one the service published before,
#: still the default of the older builder.
_NETWORK_SECURITY_GROUP_VERSIONS: frozenset[str] = frozenset({"2026-03-01", "2025-05-01"})


@router.get("/{scope:path}/providers/Microsoft.Network/networkSecurityGroups")
async def network_security_groups(request: Request, scope: str = "") -> dict[str, Any]:
    """Return ``network_security_groups.list_all`` rows — empty, as the estate has none."""
    require_api_version(request, _NETWORK_SECURITY_GROUP_VERSIONS)
    return value_page(request, project_network_security_groups(get_estate(request)))


#: ``publicIPAddresses`` list (api-version 2026-03-01, the default of the installed
#: ``azure-mgmt-network`` 33.1.0 ``build_public_ip_addresses_list_all_request``; the
#: 2025-05-01 view of the same page is published too).
#: Official page consulted 2026-11-28:
#: https://learn.microsoft.com/en-us/rest/api/virtualnetwork/public-ip-addresses/list-all?view=rest-virtualnetwork-2025-05-01
_PUBLIC_IP_VERSIONS: frozenset[str] = frozenset({"2026-03-01", "2025-05-01"})


@router.get("/{scope:path}/providers/Microsoft.Network/publicIPAddresses")
async def public_ip_addresses(request: Request, scope: str = "") -> dict[str, Any]:
    """``public_ip_addresses.list_all`` -- the envelope, with no rows (partial, blocked).

    The estate bills ``public_ip`` resources but records neither the address nor what each is
    bound to. The consumer (``providers/azure/resources.py``) reads ``ip_address`` and treats an
    absent ``ipConfiguration`` as "allocated and unattached", so a row without those members
    would be reported as idle waste: a claim about attachment the estate never makes.

    The binding cannot be derived either (measured 2026-11-28, seed 123 / small): the estate
    puts every ``public_ip`` in ``brazilsouth`` and every ``virtual_machine`` in ``eastus``, and
    a public IP is bound to the NIC of a VM in its own region, so there is no VM a row could
    name. The correct answer stays the published ``PublicIPAddressListResult`` with an empty
    ``value``; the model needs the two types co-located before a binding can be stated.
    """
    require_api_version(request, _PUBLIC_IP_VERSIONS)
    return value_page(request, [])