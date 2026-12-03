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

import base64
import json
import os
import secrets
import string
import sys
import urllib.error
import urllib.request
import uuid

API = os.environ.get("HML_API", "http://127.0.0.1:8000/api/v1").rstrip("/")

# Facts of the simulator estate (seed 123); see AGENTS.md and the vps-02 design, section 8.
AWS_ACCOUNT_ID = "911368690069"
AWS_BUCKET = "synthetic-focus12-daily-full"
AWS_EXPORT_NAME = "synthetic-cur-legacy-daily"
GCP_BILLING_TABLE = "synthetic.all_billing_data.gcp_billing_export_resource_v1_ba_gcp_1"
AZURE_SUBSCRIPTION = "61a34ffc-2128-56dd-b7ac-46c52a64fb77"
AWS_NAME = "HML AWS (synthetic)"
GCP_NAME = "HML GCP (synthetic)"
AZURE_NAME = "HML Azure (synthetic)"
# sim-front alias on cloudpilot-hml (same value as K8S_PROMETHEUS_URL in hml-app.env).
K8S_OPENCOST_URL = "https://opencost.synthetic-clouds.test"


def call(method: str, path: str, body: object | None = None, token: str | None = None) -> tuple[int, object]:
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
    project = "synthetic"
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
            "s3_prefix": "cur-legacy",
            "export_name": AWS_EXPORT_NAME,
            "export_format": "cur-legacy",
            "region": "us-east-1",
            "endpoint_url": "http://s3mock:9090",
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
    print(f"seed finished, failures={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
