"""Contract A11: the REAL CloudPilot Kubernetes code against the three kwok clusters and the simulators.

Runs with the CloudPilot interpreter, never with the generator venv, and only when asked for:

    $env:K8S_CONTRACT='1'; $env:PYTHONDONTWRITEBYTECODE='1'
    D:\\Projetos\\cloudpilot-deploy\\backend\\.venv\\Scripts\\python.exe -m pytest tests\\contract_cloudpilot -p no:cacheprovider -q

Preconditions (otherwise every test is skipped, with the reason):
``deploy/k8s-kwok/cluster.ps1 -Action up|seed|karpenter -Cloud all`` and the bundles in ``deploy/k8s-kwok/.state``;
the billing export ``tests/contract_cloudpilot/export_billing.py`` (generator venv). The simulators, the apiserver
front, PostgreSQL and the BigQuery emulator are started here when they are not running (``_stack.py``).

The CloudPilot repository is read-only: it goes on ``sys.path`` and nothing is written there (no bytecode, no
pytest cache: ``-p no:cacheprovider``).
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable, Coroutine, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import pytest

from . import _net, _stack

ENABLED = os.environ.get("K8S_CONTRACT") == "1"
CLOUDS = ("aws", "azure", "gcp")
T = TypeVar("T")

if ENABLED:
    from . import _product

    _product.prepare_process()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    here = Path(__file__).parent
    reason = None
    if not ENABLED:
        reason = "contract A11 runs only with K8S_CONTRACT=1 (CloudPilot interpreter)"
    elif not _stack.docker_available():
        reason = "docker is required (front, postgres, bigquery emulator)"
    else:
        down = [c for c in CLOUDS if not _stack.cluster_answers(c)]
        if down:
            reason = f"kwok clusters not answering: {down} (deploy/k8s-kwok/cluster.ps1 -Action up -Cloud all)"
        elif not (_stack.WORK / "billing" / "aws.json").is_file():
            reason = "run tests/contract_cloudpilot/export_billing.py with the generator venv first"
    if reason:
        for item in items:
            if here in Path(str(item.fspath)).parents:
                item.add_marker(pytest.mark.skip(reason=reason))


def bundle(cloud: str) -> dict[str, Any]:
    path = _stack.STATE / _stack.CLUSTER_DIR[cloud] / "bundle" / "bundle.json"
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class Contract:
    loop: asyncio.AbstractEventLoop
    sessionmaker: Any
    seed: Any
    bundles: dict[str, dict[str, Any]]

    def run(self, factory: Callable[[Any], Coroutine[Any, Any, T]]) -> T:
        """Run ``factory(db)`` on the session loop with a fresh AsyncSession (the product's unit of work)."""

        async def wrapped() -> T:
            async with self.sessionmaker() as db:
                return await factory(db)

        return self.loop.run_until_complete(wrapped())

    def run_plain(self, coroutine: Coroutine[Any, Any, T]) -> T:
        return self.loop.run_until_complete(coroutine)

    def read(self, cloud: str, fn: Callable[[Any], Coroutine[Any, Any, T]]) -> T:
        """Run `fn(api)` with the product's READ client of the seeded cluster of `cloud`."""

        async def go(db: Any) -> T:
            async with self.api_client(db, cloud) as api:
                return await fn(api)

        return self.run(go)

    def api_client(self, db: Any, cloud: str, *, write: bool = False) -> Any:
        """``cluster_api.cluster_api_client`` for the seeded cluster (the product's own entry point)."""
        from app.services.k8s_finops.cluster_api import ClusterAccessMode, cluster_api_client

        mode = ClusterAccessMode.WRITE if write else ClusterAccessMode.READ
        return cluster_api_client(db, self.seed.workspace_id, self.seed.clusters[cloud], mode)


#: The window the sync runs over: 7 consecutive days ending at the bundle's as_of day (rightsizing eligibility:
#: rightsizing_telemetry.py needs a run of consecutive ``k8s_metrics_api`` days).
SYNC_DAYS = tuple(f"2026-02-{day:02d}" for day in range(4, 11))


@dataclass
class Synced:
    snapshots: dict[str, list[Any]]  # cloud -> persisted K8sCostSnapshotEnterprise rows
    errors: dict[str, str]  # cloud -> why its sync raised (a cloud's failure never hides the others)


@pytest.fixture(scope="session")
def synced(contract: Contract) -> Synced:
    """Run the product's daily sync (``tasks/k8s_finops_sync._sync_cluster``) for every cloud and day, and return
    the persisted ``K8sCostSnapshotEnterprise`` rows per cloud. The sync is the real one: provider, label
    enrichment, governance autotag, telemetry, node pool, upsert."""
    from datetime import date

    from sqlalchemy import select

    from app.models.k8s_finops import K8sCostSnapshotEnterprise, K8sFinOpsConfig
    from app.tasks.k8s_finops_sync import _sync_cluster

    errors: dict[str, str] = {}

    async def go(db: Any) -> dict[str, list[Any]]:
        config = (await db.execute(select(K8sFinOpsConfig))).scalar_one()
        for cloud in CLOUDS:
            try:
                for day in SYNC_DAYS:
                    await _sync_cluster(db, config, contract.seed.clusters[cloud], date.fromisoformat(day), contract.seed.workspace_id)
                    await db.commit()
            except Exception as exc:  # noqa: BLE001 - recorded per cloud and asserted by the tests
                await db.rollback()
                errors[cloud] = f"{type(exc).__name__}: {exc}"
        rows = (await db.execute(select(K8sCostSnapshotEnterprise))).scalars().all()
        return {c: [r for r in rows if r.cluster_id == contract.seed.clusters[c]] for c in CLOUDS}

    return Synced(snapshots=contract.run(go), errors=errors)

@pytest.fixture(scope="session")
def contract() -> Iterator[Contract]:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    stack = _stack.Stack()
    loop = asyncio.new_event_loop()
    try:
        stack.ensure_sims()
        stack.ensure_front()
        stack.ensure_pg()
        stack.ensure_bq()
        billing = _stack.WORK / "billing"
        gcp = json.loads((billing / "gcp.json").read_text(encoding="utf-8"))
        _stack.load_bigquery(gcp["statements"])
        _stack.deliver_cur()

        aws_names = ["eks.us-east-1.amazonaws.com", "sts.amazonaws.com", "sts.us-east-1.amazonaws.com"]
        aws_leaf = _stack.mint_leaf("aws-front", aws_names)
        bq_leaf = (str(_stack.TLS / "server-clouds.crt"), str(_stack.TLS / "server-clouds.key"))
        front = _stack.PORTS["front"]
        _net.add_route(r"[0-9a-f]+\.gr7\.[a-z0-9-]+\.eks\.amazonaws\.com", 443, front)
        _net.add_route(r"[a-z0-9-]+\.[a-z0-9-]+\.azmk8s\.io", 443, front)
        _net.add_route(r"[0-9a-f-]{36}\.container\.googleapis\.com", 443, front)
        for host in ("management.azure.com", "login.microsoftonline.com"):
            _net.add_route(host.replace(".", r"\."), 443, _stack.PORTS["azure_tls"])
        for host in ("container.googleapis.com", "oauth2.googleapis.com"):
            _net.add_route(host.replace(".", r"\."), 443, _stack.PORTS["gcp"])
        _net.add_route(r"bigquery\.googleapis\.com", 443, _stack.PORTS["bq"], tls=bq_leaf)
        for host in aws_names:
            _net.add_route(host.replace(".", r"\."), 443, _stack.PORTS["aws"], tls=aws_leaf)

        with _net.installed():
            engine = create_async_engine(_stack.PG_URL)
            loop.run_until_complete(_product.create_database(engine))
            sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
            bundles = {cloud: bundle(cloud) for cloud in CLOUDS}
            eks_rows = json.loads((billing / "aws.json").read_text(encoding="utf-8"))

            async def seeding() -> Any:
                async with sessionmaker() as db:
                    return await _product.seed(db, bundles, eks_rows)

            seed = loop.run_until_complete(seeding())
            yield Contract(loop=loop, sessionmaker=sessionmaker, seed=seed, bundles=bundles)
            loop.run_until_complete(engine.dispose())
    finally:
        loop.close()
        stack.down()
