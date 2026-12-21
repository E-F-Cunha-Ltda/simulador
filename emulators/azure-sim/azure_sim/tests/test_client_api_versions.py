"""The api-version gates answer the client the product actually ships.

The CloudPilot backend installs the three Azure SDKs of the service-discovery path
(``azure-mgmt-web``, ``azure-mgmt-containerservice``, ``azure-mgmt-sql``) and each SDK
sends **its own** api-version. A gate that refuses it answers the Azure 400 envelope,
the product's per-provider ``except`` logs ``azure_*_discovery_failed``, and the App
Services, the AKS clusters and the SQL databases of the account are never discovered --
the warning is the only trace of it.

Each gate below accepts the api-version of the installed client AND still refuses an
api-version nobody publishes: the gate is a fidelity feature, not a switch.
"""

from __future__ import annotations

from azure_sim.api import containerservice, sql, web

_SCOPE = "/subscriptions/sub-01"

_WEB_PATH = f"{_SCOPE}/providers/Microsoft.Web/sites"
_AKS_PATH = f"{_SCOPE}/providers/Microsoft.ContainerService/managedClusters"
_SQL_PATH = f"{_SCOPE}/providers/Microsoft.Sql/servers"

#: The api-version of the installed client, and the path that client reaches.
_CLIENT_CASES = (
    (web, "2026-08-01", _WEB_PATH),
    (containerservice, "2026-09-01", _AKS_PATH),
    (sql, "2026-08-01-preview", _SQL_PATH),
)


def test_every_gate_declares_the_api_version_of_its_installed_client() -> None:
    """The version is read off the wheel, so the module has to carry it."""
    for module, expected, _path in _CLIENT_CASES:
        assert expected in module._CLIENT_API_VERSIONS, module.__name__


def test_the_gates_accept_the_api_version_of_the_installed_client(api_client) -> None:
    """The read the product makes must not be refused by the gate."""
    client, _app = api_client
    for module, expected, path in _CLIENT_CASES:
        resp = client.get(f"{path}?api-version={expected}")
        assert resp.status_code == 200, (module.__name__, resp.text)
        assert "value" in resp.json(), module.__name__


def test_the_gates_still_refuse_an_api_version_nobody_publishes(api_client) -> None:
    """The gate stays a gate: an unknown version is the Azure 400 envelope."""
    client, _app = api_client
    for module, _expected, path in _CLIENT_CASES:
        resp = client.get(f"{path}?api-version=1999-01-01")
        assert resp.status_code == 400, (module.__name__, resp.text)
        assert resp.json()["error"]["code"] == "InvalidApiVersion", module.__name__
