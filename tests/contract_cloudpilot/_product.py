"""The CloudPilot side of the harness: process environment, database, seed rows and product entry points.

Only CloudPilot's own code is called. What this module provides is what the deployed product gets from its
environment: settings (environment variables), a database with the rows the HML seeding writes
(``deploy/vps02/bin/seed_hml_accounts.py``: one account per cloud, the K8s config with ``clusters`` and
``cluster_account_map``, the cluster integrations), and credentials encrypted the way the product decrypts them.

Credentials: the product decrypts with ``app.core.security.decrypt_credential``; a ciphertext without the
``infisical:``/``vault:`` prefix is the legacy Fernet form, keyed by ``ENCRYPTION_KEY``. The key is generated per
run and never written anywhere.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

from . import _stack

CLOUDPILOT_BACKEND = Path(os.environ.get("K8S_CONTRACT_CLOUDPILOT", r"D:\Projetos\cloudpilot-deploy\backend"))
_FERNET_KEY = Fernet.generate_key()


def prepare_process() -> Path:
    """Environment the CloudPilot settings read at import, the CA bundle, and the backend on ``sys.path``.

    Must run before the first ``import app``.
    """
    sys.dont_write_bytecode = True
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    os.environ["ENCRYPTION_KEY"] = _FERNET_KEY.decode()
    # The flags the HML env sets (deploy/vps02/bin/init-env.sh, FEAT-005).
    for flag in (
        "K8S_FINOPS_ADDONS_ENABLED", "K8S_FINOPS_MANAGEMENT_ACTIONS_ENABLED", "K8S_FINOPS_RIGHTSIZING_ACTIONS_ENABLED",
        "K8S_FINOPS_DECISION_ACTIONS_ENABLED", "K8S_FINOPS_CHARGEBACK_EXPORT_ENABLED", "K8S_POWER_SCHEDULES_ENABLED",
        "CUR_RESOURCE_LEVEL_ENABLED",
    ):
        os.environ[flag] = "true"
    # The shared SSM document of the private-cluster path (addons/ops/ssm_document.py), served by aws-sim.
    os.environ["K8S_OPS_SSM_DOCUMENT_NAME"] = "cloudpilot-k8s-read"
    os.environ["K8S_OPS_SSM_DOCUMENT_OWNER_ACCOUNT"] = AWS_ACCOUNT_ID
    bundle = _ca_bundle()
    # Every HTTP stack the product uses: requests/azure-core/google-auth (REQUESTS_CA_BUNDLE), httpx and the ssl
    # default context (SSL_CERT_FILE), httplib2 under googleapiclient (HTTPLIB2_CA_CERTS).
    for name in ("REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "HTTPLIB2_CA_CERTS", "CURL_CA_BUNDLE"):
        os.environ[name] = str(bundle)
    backend = str(CLOUDPILOT_BACKEND)
    if backend not in sys.path:
        sys.path.insert(0, backend)
    return bundle


def _ca_bundle() -> Path:
    import certifi

    _stack.WORK.mkdir(parents=True, exist_ok=True)
    bundle = _stack.WORK / "ca-bundle.pem"
    bundle.write_text(
        Path(certifi.where()).read_text(encoding="utf-8") + "\n" + (_stack.TLS / "ca.crt").read_text(encoding="utf-8"),
        encoding="utf-8",
        newline="\n",
    )
    return bundle


def encrypt(plaintext: str) -> str:
    return Fernet(_FERNET_KEY).encrypt(plaintext.encode()).decode()


# ── HML identities (deploy/vps02/bin/seed_hml_accounts.py) ─────────────────────────────────────────────────────
AWS_ACCOUNT_ID = "911368690069"
AZURE_SUBSCRIPTION = "61a34ffc-2128-56dd-b7ac-46c52a64fb77"
# CloudPilot lists the GKE clusters of the service account's OWN project (providers/gcp.py::_list_gke_clusters,
# parent projects/<sa project>/locations/-). The seeded cluster lives in the estate project contoso-prod-01, so the SA
# belongs to it; the billing export stays in the project synthetic (fully-qualified table). HML's seed uses
# project synthetic for the SA, which lists no cluster: see the FEAT-006 findings.
GCP_PROJECT = "contoso-prod-01"
GCP_BILLING_TABLE = "synthetic.all_billing_data.gcp_billing_export_resource_v1_ba_gcp_1"
AWS_WRITE_ROLE = f"arn:aws:iam::{AWS_ACCOUNT_ID}:role/cloudpilot-hml-write"


@dataclass(frozen=True)
class Seed:
    workspace_id: uuid.UUID
    accounts: dict[str, uuid.UUID]  # cloud -> CloudAccount.id
    clusters: dict[str, str]  # cloud -> canonical cluster id (bundle identity)
    names: dict[str, str]  # cloud -> cluster display name


def _gcp_service_account() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return json.dumps(
        {
            "type": "service_account",
            "project_id": GCP_PROJECT,
            "private_key_id": uuid.uuid4().hex,
            "private_key": pem.decode(),
            "client_email": f"hml-reader@{GCP_PROJECT}.iam.gserviceaccount.com",
            "client_id": "1" * 21,
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


FOCUS_DDL = """
CREATE TABLE IF NOT EXISTS focus_cost_records (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    cloud_account_id uuid,
    source varchar(32) NOT NULL,
    service_name varchar(255) NOT NULL,
    charge_category varchar(20) NOT NULL,
    charge_period_start timestamptz NOT NULL,
    charge_period_end timestamptz NOT NULL,
    billing_period_start timestamptz NOT NULL,
    billed_cost numeric(18,6) NOT NULL,
    effective_cost numeric(18,6) NOT NULL,
    resource_id varchar(512),
    sub_account_id varchar(255),
    provider_name varchar(64) NOT NULL DEFAULT 'AWS',
    tags jsonb
)
"""
#: Only the columns ``cur_cluster_cost`` reads (the table is created by migrations 048+ in the product; the subset
#: keeps the names and types of migration 048_v48_focus_cost_records and the ``source`` column added later).


def tables() -> list[Any]:
    """The ORM tables the K8s FinOps code reads, plus everything they reference (foreign-key closure)."""
    import importlib
    import pkgutil

    import app.models as models
    from app.database import Base

    for module in pkgutil.iter_modules(models.__path__):
        importlib.import_module(f"app.models.{module.name}")
    metadata = Base.metadata
    wanted = ["cloud_accounts", "audit_logs"] + [name for name in metadata.tables if name.startswith("k8s_")]
    out: set[str] = set()
    todo = [name for name in wanted if name in metadata.tables]
    while todo:
        name = todo.pop()
        if name in out:
            continue
        out.add(name)
        todo.extend(fk.column.table.name for fk in metadata.tables[name].foreign_keys)
    return [table for table in metadata.sorted_tables if table.name in out]


async def create_database(engine: Any) -> None:
    from sqlalchemy import text

    from app.database import Base

    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.drop_all(sync, tables=tables()))
        await conn.execute(text("DROP TABLE IF EXISTS focus_cost_records"))
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables()))
        await conn.execute(text(FOCUS_DDL))


def _ts(value: str) -> Any:
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def seed(session: Any, bundles: dict[str, dict[str, Any]], eks_focus_rows: list[dict[str, Any]]) -> Seed:
    """The rows ``seed_hml_accounts.py`` writes through the API, written straight to the tables here."""
    from sqlalchemy import text

    from app.models.cloud_account import CloudAccount
    from app.models.k8s_cluster_management import K8sClusterIntegration
    from app.models.k8s_finops import K8sFinOpsConfig
    from app.models.workspace import Workspace

    workspace = Workspace(id=uuid.uuid4(), name="CloudPilot HML (contract)", slug=f"contract-{uuid.uuid4().hex[:8]}", plan="enterprise")
    session.add(workspace)
    await session.flush()
    aws = CloudAccount(
        workspace_id=workspace.id, name="aws-hml", provider="aws", auth_type="static_keys", default_region="us-east-1",
        external_account_id=AWS_ACCOUNT_ID, expected_account_id=AWS_ACCOUNT_ID,
        encrypted_access_key=encrypt("AKIA" + "SIMULATOR0CONTRACT"[:16]), encrypted_secret_key=encrypt("s" * 40),
        # The contract points the account at aws-sim (EKS, EC2, SSM, Pricing, STS). HML points endpoint_url at
        # s3mock for the CUR bucket; see the FEAT-006 findings.
        cur_config={"endpoint_url": f"http://127.0.0.1:{_stack.PORTS['aws']}"},
        write_role_arn=AWS_WRITE_ROLE, encrypted_write_external_id=encrypt(uuid.uuid4().hex),
    )
    azure = CloudAccount(
        workspace_id=workspace.id, name="azure-hml", provider="azure", default_region="eastus",
        subscription_id=AZURE_SUBSCRIPTION, external_account_id=AZURE_SUBSCRIPTION,
        encrypted_credentials_json=encrypt(json.dumps({
            "tenant_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "hml.synthetic.tenant")),
            "client_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "hml.synthetic.client")),
            "client_secret": uuid.uuid4().hex,
        })),
    )
    gcp = CloudAccount(
        workspace_id=workspace.id, name="gcp-hml", provider="gcp", default_region="us-central1",
        encrypted_credentials_json=encrypt(_gcp_service_account()), billing_table=GCP_BILLING_TABLE,
    )
    session.add_all([aws, azure, gcp])
    await session.flush()
    accounts = {"aws": aws.id, "azure": azure.id, "gcp": gcp.id}
    clusters = {cloud: str(bundles[cloud]["content"]["identity"]["cluster_id"]) for cloud in accounts}
    names = {cloud: str(bundles[cloud]["content"]["identity"]["name"]) for cloud in accounts}
    session.add(
        K8sFinOpsConfig(
            workspace_id=workspace.id, provider_type="opencost", provider_endpoint="https://opencost.synthetic-clouds.test",
            sync_interval_hours=24, clusters=sorted(clusters.values()),
            cluster_account_map={clusters[c]: str(accounts[c]) for c in accounts}, is_active=True,
        )
    )
    for cloud in accounts:
        proxied = cloud in ("aws", "gcp")
        session.add(
            K8sClusterIntegration(
                workspace_id=workspace.id, cluster_id=clusters[cloud],
                metrics_source="service_proxy" if proxied else "disabled",
                karpenter_service_ref=("kube-system/karpenter" if cloud == "aws" else "karpenter-system/karpenter") if proxied else None,
                management_enabled=True,
            )
        )
    for row in eks_focus_rows:
        await session.execute(
            text(
                "INSERT INTO focus_cost_records (workspace_id, cloud_account_id, source, service_name, charge_category,"
                " charge_period_start, charge_period_end, billing_period_start, billed_cost, effective_cost, resource_id,"
                " sub_account_id, tags) VALUES (:ws, :acct, 'cur', :svc, :cat, :start, :end, :bps, :billed, :eff, :rid,"
                " :sub, CAST(:tags AS jsonb))"
            ),
            {
                "ws": workspace.id, "acct": aws.id, "svc": row["ServiceName"], "cat": row["ChargeCategory"],
                "start": _ts(row["ChargePeriodStart"]), "end": _ts(row["ChargePeriodEnd"]),
                "bps": _ts(row["BillingPeriodStart"]),
                "billed": row["BilledCost"], "eff": row["EffectiveCost"], "rid": row["ResourceId"],
                "sub": row["SubAccountId"],
                # FOCUS ``Tags`` is a list of pairs in the render; the CUR ingestion stores the tag map.
                "tags": json.dumps(dict(json.loads(row["Tags"]))),
            },
        )
    await session.commit()
    return Seed(workspace_id=workspace.id, accounts=accounts, clusters=clusters, names=names)
