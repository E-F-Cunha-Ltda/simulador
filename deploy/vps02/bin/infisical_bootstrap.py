"""Bootstrap the HML Infisical (KMS for CloudPilot cloud credentials). Runs ON vps-02.

Run in a one-shot container of the CloudPilot backend image (it has httpx and infisical_sdk) on
the ``cloudpilot-hml`` network, with ``~/.config/cloudpilot-hml/env`` mounted read-write at
``/env`` (deploy.ps1 -Action Infisical). Prints step names and ok/fail only, never a value.

Steps (Infisical programmatic provisioning, infisical.com/docs/self-hosting/guides/automated-bootstrapping):
  1. POST /api/v1/admin/bootstrap  -> instance admin user + org + instance-admin identity token.
     The admin password is generated here and written to /env/infisical-admin.env (600) BEFORE the
     call; the response (token, ids) goes to /env/infisical-bootstrap.json (600) so a failed run
     resumes instead of re-bootstrapping (an instance can be bootstrapped only once).
  2. machine identity ``cloudpilot-backend-hml`` with Universal Auth and one client secret;
  3. KMS project ``cloudpilot-hml`` and the identity as its member;
  4. KMS key ``INFISICAL_KEY_NAME`` (aes-256-gcm, encrypt-decrypt);
  5. login with the new client id/secret, ``get_key_by_id``, encrypt/decrypt round trip;
  6. write INFISICAL_CLIENT_ID/SECRET/PROJECT_ID/KEY_ID into /env/hml-app.env (backup first).
Idempotent: when hml-app.env already carries INFISICAL_CLIENT_ID, only step 5 runs.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import sys
import time
from pathlib import Path

import httpx

ENV_DIR = Path("/env")
APP_ENV = ENV_DIR / "hml-app.env"
ADMIN_ENV = ENV_DIR / "infisical-admin.env"
STATE = ENV_DIR / "infisical-bootstrap.json"
URL = os.environ.get("INFISICAL_URL", "http://infisical:8230")
ADMIN_EMAIL = "admin@cloudpilot.io"
IDENTITY_NAME = "cloudpilot-backend-hml"
PROJECT_NAME = "cloudpilot-hml"


def _write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value
    return values


def _load_state() -> dict[str, str]:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def _save_state(state: dict[str, str]) -> None:
    _write_private(STATE, json.dumps(state))


def _call(client: httpx.Client, method: str, path: str, step: str, **kwargs: object) -> dict:
    resp = client.request(method, path, **kwargs)  # type: ignore[arg-type]
    if resp.status_code >= 300:
        # The error body carries a message and a request id, never a credential.
        try:
            detail = resp.json().get("message")
        except ValueError:
            detail = resp.text[:200]
        raise RuntimeError(f"{step}: HTTP {resp.status_code} {method} {path}: {detail}")
    return resp.json()


def _first_ok(client: httpx.Client, step: str, attempts: list[tuple[str, str, dict]]) -> dict:
    """Try equivalent endpoints (the API moved from /v2/workspace to /v1/projects across releases)."""
    errors = []
    for method, path, body in attempts:
        try:
            return _call(client, method, path, step, json=body)
        except RuntimeError as exc:
            errors.append(str(exc))
    raise RuntimeError(" | ".join(errors))


def _wait_ready(client: httpx.Client) -> None:
    for _ in range(60):
        try:
            if client.get("/api/status").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(5)
    raise RuntimeError("infisical /api/status not ready after 300 s")


def provision(client: httpx.Client, key_name: str) -> dict[str, str]:
    state = _load_state()
    if "token" not in state:
        if not ADMIN_ENV.exists():
            _write_private(
                ADMIN_ENV,
                f"INFISICAL_ADMIN_EMAIL={ADMIN_EMAIL}\nINFISICAL_ADMIN_PASSWORD={secrets.token_urlsafe(24)}\n",
            )
        admin = _read_env(ADMIN_ENV)
        body = {
            "email": admin["INFISICAL_ADMIN_EMAIL"],
            "password": admin["INFISICAL_ADMIN_PASSWORD"],
            "organization": "CloudPilot HML",
        }
        data = _call(client, "POST", "/api/v1/admin/bootstrap", "bootstrap", json=body)
        state = {"token": data["identity"]["credentials"]["token"], "org_id": data["organization"]["id"]}
        _save_state(state)
        print("ok   bootstrap (instance admin, org, admin identity)")
    else:
        print("keep bootstrap (state file present)")
    client.headers["Authorization"] = f"Bearer {state['token']}"

    if "identity_id" not in state:
        data = _call(
            client,
            "POST",
            "/api/v1/identities",
            "identity",
            json={"name": IDENTITY_NAME, "organizationId": state["org_id"], "role": "no-access"},
        )
        state["identity_id"] = data["identity"]["id"]
        _save_state(state)
        print("ok   machine identity")
    if "client_id" not in state:
        data = _call(client, "POST", f"/api/v1/auth/universal-auth/identities/{state['identity_id']}", "universal-auth", json={})
        state["client_id"] = data["identityUniversalAuth"]["clientId"]
        _save_state(state)
        print("ok   universal auth")
    if "client_secret" not in state:
        data = _call(
            client,
            "POST",
            f"/api/v1/auth/universal-auth/identities/{state['identity_id']}/client-secrets",
            "client-secret",
            json={"description": "cloudpilot hml backend"},
        )
        state["client_secret"] = data["clientSecret"]
        _save_state(state)
        print("ok   client secret")
    if "project_id" not in state:
        data = _first_ok(
            client,
            "project",
            [
                ("POST", "/api/v1/projects", {"projectName": PROJECT_NAME, "type": "kms"}),
                ("POST", "/api/v2/workspace", {"projectName": PROJECT_NAME, "type": "kms"}),
            ],
        )
        project = data.get("project") or data.get("workspace") or {}
        state["project_id"] = project["id"]
        _save_state(state)
        print("ok   kms project")
    if "membership" not in state:
        pid, iid = state["project_id"], state["identity_id"]
        _first_ok(
            client,
            "membership",
            [
                ("POST", f"/api/v1/projects/{pid}/memberships/identities/{iid}", {"roles": [{"role": "admin", "isTemporary": False}]}),
                ("POST", f"/api/v2/workspace/{pid}/identity-memberships/{iid}", {"role": "admin"}),
            ],
        )
        state["membership"] = "admin"
        _save_state(state)
        print("ok   identity membership (project admin, HML only)")
    if "key_id" not in state:
        data = _call(
            client,
            "POST",
            "/api/v1/kms/keys",
            "kms-key",
            json={
                "projectId": state["project_id"],
                "name": key_name,
                "encryptionAlgorithm": "aes-256-gcm",
                "keyUsage": "encrypt-decrypt",
            },
        )
        state["key_id"] = data["key"]["id"]
        _save_state(state)
        print("ok   kms key")
    return state


def verify(client_id: str, client_secret: str, key_id: str) -> None:
    from infisical_sdk import InfisicalSDKClient

    sdk = InfisicalSDKClient(host=URL)
    sdk.auth.universal_auth.login(client_id, client_secret)
    sdk.kms.get_key_by_id(key_id=key_id)
    probe = secrets.token_hex(8)
    # Same call shape as backend/app/core/security_infisical.py.
    ciphertext = sdk.kms.encrypt_data(key_id=key_id, base64EncodedPlaintext=base64.b64encode(probe.encode()).decode())
    plaintext = sdk.kms.decrypt_data(key_id=key_id, ciphertext=ciphertext)
    if base64.b64decode(plaintext).decode() != probe:
        raise RuntimeError("kms round trip returned a different plaintext")
    print("ok   verify (universal auth login, get_key_by_id, encrypt/decrypt round trip)")


def write_app_env(state: dict[str, str]) -> None:
    wanted = {
        "INFISICAL_CLIENT_ID": state["client_id"],
        "INFISICAL_CLIENT_SECRET": state["client_secret"],
        "INFISICAL_PROJECT_ID": state["project_id"],
        "INFISICAL_KEY_ID": state["key_id"],
    }
    backup = APP_ENV.with_name(f"hml-app.env.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(APP_ENV, backup)
    os.chmod(backup, 0o600)
    lines, seen = [], set()
    for line in APP_ENV.read_text(encoding="utf-8").splitlines():
        key = line.partition("=")[0].strip()
        if key in wanted:
            line = f"{key}={wanted[key]}"
            seen.add(key)
        lines.append(line)
    lines += [f"{k}={v}" for k, v in wanted.items() if k not in seen]
    _write_private(APP_ENV, "\n".join(lines) + "\n")
    print(f"ok   hml-app.env updated (backup {backup.name})")


def main() -> int:
    app = _read_env(APP_ENV)
    key_name = app.get("INFISICAL_KEY_NAME") or "cloudpilot-credential-key"
    with httpx.Client(base_url=URL, timeout=60.0) as client:
        _wait_ready(client)
        if app.get("INFISICAL_CLIENT_ID"):
            print("keep hml-app.env already carries the Infisical values")
            verify(app["INFISICAL_CLIENT_ID"], app["INFISICAL_CLIENT_SECRET"], app["INFISICAL_KEY_ID"])
            return 0
        state = provision(client, key_name)
    verify(state["client_id"], state["client_secret"], state["key_id"])
    write_app_env(state)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 -- one line, no traceback (no value can leak through locals)
        print(f"FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
