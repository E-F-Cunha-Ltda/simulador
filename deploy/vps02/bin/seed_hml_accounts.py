"""Idempotent seed of the HML CloudPilot cloud accounts against the simulator.

Runs INSIDE the ``hml-backend`` container (``deploy/vps02/scripts/seed-hml-accounts.ps1`` pipes it
to ``python -`` over ssh), so it reaches the API on localhost and reads the admin login from the
container's own ``ADMIN_BOOTSTRAP_*`` env. Credentials are synthetic and generated here at run
time (random AWS key pair, a fresh RSA key for the GCP service account, a random Azure secret);
nothing is read from or written to the repository and no secret is printed.

An account that already exists (same name) is reused; its credentials are not touched again, so a
re-run never rotates them. Every step reports status and the HTTP code only.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import string
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = os.environ.get("HML_API", "http://127.0.0.1:8000/api/v1").rstrip("/")

# Facts of the simulator estate (seed 123); see AGENTS.md and the vps-02 design, section 8.
AWS_ACCOUNT_ID = "911368690069"
AWS_BUCKET = "synthetic-focus12-daily-full"
# The BCM Data Export (FOCUS 1.2) layout, NOT the legacy one. CloudPilot reads the EKS cluster cost from
# ``focus_cost_records.tags->>'aws:eks:cluster-name'`` (cur_cluster_cost.py, tier RESOURCE_TAG), and the
# legacy parser only keeps ``resourceTags/user:*`` columns — it drops ``resourceTags/aws:*``, the prefix the
# AWS-generated tag actually uses (documented ACHADO in docs/k8s-kwok-clusters.md §6). The FOCUS dialect
# parses the ``Tags`` map instead, so it is the only dialect that carries the tag end to end. Measured on
# vps-02, 2026-12-05: with cur-legacy the EKS sync ingested 0 records; with FOCUS, 13.
AWS_EXPORT_NAME = "synthetic-focus12-daily-full"
AWS_S3_PREFIX = "focus12-full"
AWS_EXPORT_FORMAT = "focus"
GCP_BILLING_TABLE = "synthetic.all_billing_data.gcp_billing_export_resource_v1_ba_gcp_1"
K8S_GCP_PROJECT = "contoso-prod-01"  # project of the seeded GKE cluster (bundle identity, FEAT-001)
AZURE_SUBSCRIPTION = "61a34ffc-2128-56dd-b7ac-46c52a64fb77"
AWS_NAME = "HML AWS (synthetic)"
GCP_NAME = "HML GCP (synthetic)"
AZURE_NAME = "HML Azure (synthetic)"
# sim-front alias on cloudpilot-hml (same value as K8S_PROMETHEUS_URL in hml-app.env).
K8S_OPENCOST_URL = "https://opencost.synthetic-clouds.test"
# The cluster each cloud seeds into its kwok pod (bundle identity of seed 123: aws medium, azure/gcp small; FEAT-001).
# cluster_id is the native id CloudPilot keys everything by; discovery (below) confirms it before it is used.
AWS_WRITE_ROLE_ARN = f"arn:aws:iam::{AWS_ACCOUNT_ID}:role/cloudpilot-hml-write"
K8S_CLUSTERS = {
    "aws": {"name": "eks_cluster-0171", "cluster_id": f"arn:aws:eks:us-east-1:{AWS_ACCOUNT_ID}:cluster/eks_cluster-0171",
            "metrics_source": "service_proxy", "karpenter_service_ref": "kube-system/karpenter"},
    "azure": {"name": "aks_cluster-0043_FINAL_v2",
              "cluster_id": f"/subscriptions/{AZURE_SUBSCRIPTION}/resourceGroups/sub-01/providers/Microsoft.ContainerService/managedClusters/aks_cluster-0043_FINAL_v2",
              "metrics_source": "disabled", "karpenter_service_ref": None},  # AKS NAP: no karpenter Service/Pod
    "gcp": {"name": "gke_cluster-0077 (do not delete)",
            "cluster_id": "projects/contoso-prod-01/locations/southamerica-east1/clusters/gke_cluster-0077 (do not delete)",
            "metrics_source": "service_proxy", "karpenter_service_ref": "karpenter-system/karpenter"},
}
# Example budgets (one per cluster, cluster scope): the Governance tab needs rows to show.
K8S_BUDGET_USD = 500
DRY_RUN = False


def call(method: str, path: str, body: object | None = None, token: str | None = None) -> tuple[int, object]:
    if DRY_RUN:
        # Bodies can carry credentials: only the shape (keys) is printed, never a value.
        keys = sorted(body) if isinstance(body, dict) else None
        print(f"DRY-RUN {method} {path}" + (f" body_keys={keys}" if keys else ""))
        if method == "GET":
            return 200, {"access_token": "dry-run", "data": [], "accounts": []} if "discover" in path else ([] if path.rstrip("/").endswith(("accounts", "cloud-accounts", "budgets")) else {"data": []})
        created = method == "POST" and path.rstrip("/").endswith(("cloud-accounts", "budgets"))
        return (201 if created else 200), {"id": "dry-run", "access_token": "dry-run", "status": "ok", "data": {"success": True}}
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(API + path, data=data, method=method, headers=headers)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=180) as response:  # noqa: S310
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"detail": raw[:200].decode(errors="replace")}


def rand(length: int, alphabet: str = string.ascii_letters + string.digits) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(length))


def gcp_service_account_json() -> str:
    """A service-account JSON with a throwaway RSA key (the simulator does not verify it)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    # The project of the cluster CloudPilot discovers: it lists the GKE clusters of the SA's OWN project
    # (providers/gcp.py::_list_gke_clusters, parent projects/<sa project>/locations/-), and the seeded cluster lives
    # in the estate project contoso-prod-01 (FEAT-006: with "synthetic" the discovery listed 0 clusters). The billing
    # export stays in the project synthetic: GCP_BILLING_TABLE is fully qualified, and sim-bq serves both projects.
    project = K8S_GCP_PROJECT
    return json.dumps(
        {
            "type": "service_account",
            "project_id": project,
            "private_key_id": rand(40, "0123456789abcdef"),
            "private_key": pem,
            "client_email": f"hml-reader@{project}.iam.gserviceaccount.com",
            "client_id": str(secrets.randbelow(10**21)).zfill(21),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


def ensure_account(token: str, name: str, payload: dict[str, object]) -> str | None:
    status, listing = call("GET", "/cloud-accounts/", token=token)
    if status == 200 and isinstance(listing, list):
        for item in listing:
            if isinstance(item, dict) and item.get("name") == name:
                print(f"account {name!r}: exists")
                return str(item["id"])
    status, created = call("POST", "/cloud-accounts/", payload, token)
    if status != 201 or not isinstance(created, dict):
        # Only a string `detail` is shown: a 422 body echoes the input (credentials), a 4xx detail does not.
        detail = created.get("detail") if isinstance(created, dict) else None
        reason = detail[:200] if isinstance(detail, str) else "(no text detail)"
        print(f"account {name!r}: create failed HTTP {status}: {reason}", file=sys.stderr)
        return None
    print(f"account {name!r}: created (connection_status={created.get('connection_status')})")
    return str(created["id"])


def _data(result: object) -> object:
    return result.get("data", result) if isinstance(result, dict) else result
def discovered_cluster_ids(token: str) -> dict[str, tuple[str, str]]:
    """``name -> (cluster_id, account_id)`` as CloudPilot's own discovery reports them (through the simulators)."""
    status, result = call("GET", "/finops/kubernetes/config/discover-clusters", token=token)
    found: dict[str, tuple[str, str]] = {}
    body = _data(result)
    accounts = body.get("accounts", []) if isinstance(body, dict) else []
    if status == 200:
        for account in accounts:
            for cluster in account.get("clusters", []):
                name = cluster.get("name")
                if name:
                    found[str(name)] = (str(cluster.get("cluster_id") or name), str(account.get("account_id")))
    print(f"k8s discovery: HTTP {status}, {len(found)} clusters")
    return found
def seed_kubernetes(token: str, account_ids: dict[str, str | None]) -> int:
    """Clusters, account map, integrations, AWS write role and budgets. Idempotent (PUT upserts, lookups by name)."""
    failures = 0
    found = discovered_cluster_ids(token)
    mapping: dict[str, str] = {}
    cluster_ids: dict[str, str] = {}
    for provider, spec in K8S_CLUSTERS.items():
        account_id = account_ids.get(provider)
        if not account_id:
            print(f"k8s {provider}: no cloud account, skipped", file=sys.stderr)
            failures += 1
            continue
        discovered = found.get(str(spec["name"]))
        cluster_id = discovered[0] if discovered else str(spec["cluster_id"])
        if discovered and discovered[0] != spec["cluster_id"]:
            print(f"k8s {provider}: discovery id differs from the bundle id; using the discovered one")
        cluster_ids[provider] = cluster_id
        mapping[cluster_id] = account_id
    if mapping:
        # The native providers answer for a cluster mapped to an account; the workspace provider stays opencost as the fallback.
        config = {"provider_type": "opencost", "provider_endpoint": K8S_OPENCOST_URL, "sync_interval_hours": 24,
                  "clusters": sorted(mapping), "cluster_account_map": mapping}
        status, _ = call("PUT", "/finops/kubernetes/config", config, token)
        print(f"k8s config with {len(mapping)} clusters + cluster_account_map: HTTP {status}")
        failures += status != 200
    for provider, cluster_id in cluster_ids.items():
        spec = K8S_CLUSTERS[provider]
        body = {"metrics_source": spec["metrics_source"], "management_enabled": True}
        if spec["karpenter_service_ref"]:
            body["karpenter_service_ref"] = spec["karpenter_service_ref"]
        path = "/finops/kubernetes/clusters/" + urllib.parse.quote(cluster_id, safe="/:") + "/integration"
        status, _ = call("PUT", path, body, token)
        print(f"k8s {provider} integration (metrics_source={spec['metrics_source']}): HTTP {status}")
        failures += status != 200
    aws_id = account_ids.get("aws")
    if aws_id:
        status, account = call("GET", f"/cloud-accounts/{aws_id}", token=token)
        if status == 200 and isinstance(account, dict) and account.get("write_role_configured"):
            print("aws write role: configured")
        else:
            status, _ = call("PATCH", f"/cloud-accounts/{aws_id}", {"write_role_arn": AWS_WRITE_ROLE_ARN}, token)
            print(f"aws write role registered: HTTP {status}")
            failures += status != 200
            # The external id is minted ON the server and encrypted there; the one-shot plaintext is never read here.
            status, _ = call("POST", f"/cloud-accounts/{aws_id}/write-role/rotate-external-id", None, token)
            print(f"aws write role external id: HTTP {status}")
            failures += status != 200
    status, listing = call("GET", "/finops/kubernetes/governance/budgets?page_size=100", token=token)
    existing = {str(item.get("name")) for item in (_data(listing) if isinstance(_data(listing), list) else [])}
    for provider, cluster_id in cluster_ids.items():
        name = f"HML cluster budget ({provider})"
        if name in existing:
            print(f"k8s budget {name!r}: exists")
            continue
        budget = {"name": name, "scope": "cluster", "scope_identifier": cluster_id, "limit_amount_usd": K8S_BUDGET_USD,
                  "period": "monthly", "alert_thresholds": [50, 80, 100]}
        status, _ = call("POST", "/finops/kubernetes/governance/budgets", budget, token)
        print(f"k8s budget {name!r}: HTTP {status}")
        failures += status != 201
    return failures
def main() -> int:
    email = os.environ.get("ADMIN_BOOTSTRAP_EMAIL", "")
    password = os.environ.get("ADMIN_BOOTSTRAP_SECRET", "")
    if not email or not password:
        print("ADMIN_BOOTSTRAP_EMAIL / ADMIN_BOOTSTRAP_SECRET missing in the container env", file=sys.stderr)
        return 2
    status, login = call("POST", "/auth/login", {"email": email, "password": password})
    if status != 200 or not isinstance(login, dict) or "access_token" not in login:
        print(f"login failed HTTP {status}", file=sys.stderr)
        return 1
    token = str(login["access_token"])
    failures = 0

    aws_id = ensure_account(
        token,
        AWS_NAME,
        {
            "name": AWS_NAME,
            "provider": "aws",
            "auth_type": "static_keys",
            "default_region": "us-east-1",
            "access_key": "AKIA" + rand(16, string.ascii_uppercase + string.digits),
            "secret_key": rand(40),
            "expected_account_id": AWS_ACCOUNT_ID,
        },
    )
    if aws_id:
        config = {
            "enabled": True,
            "s3_bucket": AWS_BUCKET,
            "s3_prefix": AWS_S3_PREFIX,
            "export_name": AWS_EXPORT_NAME,
            "export_format": AWS_EXPORT_FORMAT,
            "region": "us-east-1",
            # aws-sim, not s3mock (FEAT-006): AWSClient applies endpoint_url to EVERY service of the account (EKS, EC2,
            # SSM, Pricing, STS, S3), and the daily delivery publishes the CUR into aws-sim's S3 store.
            "endpoint_url": "http://aws-sim:8086",
            "s3_force_path_style": True,
            "endpoint_overrides": {"sts": "http://aws-sim:8086"},
        }
        status, _ = call("PUT", f"/cur-ingestion/accounts/{aws_id}/config", config, token)
        print(f"aws cur-ingestion config: HTTP {status}")
        failures += status != 200
    else:
        failures += 1

    gcp_id = ensure_account(
        token,
        GCP_NAME,
        {
            "name": GCP_NAME,
            "provider": "gcp",
            "default_region": "us-central1",
            "credentials_json": gcp_service_account_json(),
            "billing_table": GCP_BILLING_TABLE,
        },
    )
    azure_id = ensure_account(
        token,
        AZURE_NAME,
        {
            "name": AZURE_NAME,
            "provider": "azure",
            "default_region": "eastus",
            "tenant_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "hml.synthetic.tenant")),
            "client_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "hml.synthetic.client")),
            "client_secret": base64.urlsafe_b64encode(secrets.token_bytes(24)).decode(),
            "subscription_id": AZURE_SUBSCRIPTION,
        },
    )
    failures += (gcp_id is None) + (azure_id is None)

    for label, account_id in (("aws", aws_id), ("gcp", gcp_id), ("azure", azure_id)):
        if not account_id:
            continue
        status, result = call("POST", f"/cloud-accounts/{account_id}/check-connection", None, token)
        outcome = result.get("status") if isinstance(result, dict) else None
        print(f"{label} check-connection: HTTP {status} status={outcome}")
        failures += status != 200 or outcome not in ("connected", "success", "ok")
    # Kubernetes: the workspace-level OpenCost provider (k8s-sim behind sim-front on cloudpilot-hml).
    # PUT is an upsert, so re-running the seed is idempotent. No token: the OpenCost plane has none.
    k8s_config = {"provider_type": "opencost", "provider_endpoint": K8S_OPENCOST_URL, "sync_interval_hours": 24}
    status, _ = call("PUT", "/finops/kubernetes/config", k8s_config, token)
    print(f"k8s opencost config: HTTP {status}")
    failures += status != 200
    if status == 200:
        status, result = call("POST", "/finops/kubernetes/config/test-connection", None, token)
        data = result.get("data") if isinstance(result, dict) else None
        success = data.get("success") if isinstance(data, dict) else None
        print(f"k8s test-connection: HTTP {status} success={success}")
        failures += status != 200 or success is not True
    failures += seed_kubernetes(token, {"aws": aws_id, "gcp": gcp_id, "azure": azure_id})
    print(f"seed finished, failures={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="print the API calls (method, path, body keys) without contacting any API")
    DRY_RUN = parser.parse_args().dry_run
    raise SystemExit(main())
