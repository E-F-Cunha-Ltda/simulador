<#
.SYNOPSIS
  Create the credential of the outbound agent of each cluster of the HML (SIM-AG-2). Idempotent.
.DESCRIPTION
  Runs on vps-02: the CloudPilot of the HML answers on 127.0.0.1:8020 and the password of the admin
  lives in the env of the hml-backend container (never printed, never copied to the repository).

  One credential per cluster. An ACTIVE credential is never duplicated: the secret is shown only once
  by the API, so the file on the host is what says whether the secret is still there. The secret is
  written in 0600 and is NEVER printed; the id the CloudPilot REGISTERED is written next to it,
  because the agent never rebuilds the id of its cluster.

  An active credential whose secret is NOT on this host is unusable (the secret is shown only once).
  With -RevokeStale it is revoked through the API and a new one is created; without it, the script
  only says which credential is in the way and changes nothing.

  The result: ~/.config/cloudpilot-hml/agent/<cloud>.cred and <cloud>.cluster-id (both 0600).
#>
[CmdletBinding()]
param(
    [string]$AdminEmail = '',
    [string]$AdminPassword = '',
    [int]$ExpiresInDays = 90,
    # Revoke an active credential whose secret is NOT on this host (the secret is shown only once, so
    # such a credential is unusable) and create a new one. Without this switch the script only says so.
    [switch]$RevokeStale
)
. "$PSScriptRoot\_common.ps1"
Assert-HostKey

$code = @'
"""Create the credential of the outbound agent of each cluster of the HML (SIM-AG-2).

Runs on the host of the HML: the CloudPilot of the HML answers on 127.0.0.1:8020 and the password of
the admin comes from the env of the hml-backend container (it never leaves the host). The secret of
the credential is written on the host in 0600 and is NEVER printed: only the status, the slot and the
prefix of the credential are.

Idempotent: an ACTIVE credential is never duplicated. The id the CloudPilot REGISTERED is written
next to the secret, because the agent never rebuilds it.
"""
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get("HML_API", "http://127.0.0.1:8020/api/v1").rstrip("/")
AGENT_DIR = "/home/deploy/.config/cloudpilot-hml/agent"
EXPIRES_IN_DAYS = int(os.environ.get("HML_AGENT_EXPIRES_DAYS", "90"))
REVOKE_STALE = os.environ.get("HML_AGENT_REVOKE_STALE") == "1"


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, {"detail": raw[:200].decode(errors="replace")}


def data(result):
    return result.get("data", result) if isinstance(result, dict) else result


def container_env(name):
    """One value of the env of the hml-backend container (the password of the admin never leaves)."""
    try:
        done = subprocess.run(
            ["podman", "exec", "hml-backend", "printenv", name],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def cloud_of(cluster_id):
    """Which cloud the registered id belongs to: the shape of the native id of each provider."""
    if cluster_id.startswith("arn:aws:eks:"):
        return "eks"
    if "/providers/Microsoft.ContainerService/managedClusters/" in cluster_id:
        return "aks"
    if "/clusters/" in cluster_id or "container.googleapis.com" in cluster_id:
        return "gke"
    return ""


def write_secret(path, value):
    """A file of the host, readable by its owner only."""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(value)
    os.chmod(path, 0o600)


def read_secret(path):
    """The secret on the host, or None when the file is not there."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


def matching_credential(active, secret):
    """The active credential whose secret is the one on the host.

    The API shows the secret only once: the prefix is what says whether the
    file of the host still carries the secret of an ACTIVE credential. The mere
    existence of the file proves NOTHING -- a revoked secret stays on the disk
    and the agent then answers 401 and dies (the crash loop of the EKS, measured
    on 2026-12-20: the file carried the prefix cpat_kZ1, revoked at 21:38:24).

    ``None`` when the host carries no secret, or one that no active credential
    published: the credential on the host is then dead.
    """
    if not secret:
        return None
    for row in active:
        prefix = str(row.get("prefix") or "")
        if prefix and secret.startswith(prefix):
            return row
    return None

def revoke_credential(cloud, quoted, row, token):
    """Revoke one credential through the API. True when the CloudPilot accepted it."""
    status, _ = call("POST", "/k8s/clusters/%s/agent/credentials/%s/revoke" % (quoted, row.get("id")), {}, token=token)
    if status not in (200, 201, 204):
        print("%s: the credential (prefix %s) was not revoked (HTTP %s)"
              % (cloud, row.get("prefix"), status))
        return False
    return True


def main():
    email = os.environ.get("CLOUDPILOT_ADMIN_EMAIL") or container_env("ADMIN_BOOTSTRAP_EMAIL")
    password = os.environ.get("CLOUDPILOT_ADMIN_PASSWORD") or container_env("ADMIN_BOOTSTRAP_SECRET")
    if not email or not password:
        print("the admin of the HML is not reachable (no email and no password)")
        return 2
    status, login = call("POST", "/auth/login", {"email": email, "password": password})
    if status != 200 or not isinstance(login, dict) or "access_token" not in login:
        print("login failed (HTTP %s)" % status)
        return 1
    token = login["access_token"]
    status, config = call("GET", "/finops/kubernetes/config", token=token)
    if status != 200:
        print("the k8s config of the HML is not readable (HTTP %s)" % status)
        return 1
    body = data(config) or {}
    ids = [str(entry) for entry in (body.get("clusters") or [])]
    os.makedirs(AGENT_DIR, exist_ok=True)
    os.chmod(AGENT_DIR, 0o700)
    failures = 0
    for cluster_id in ids:
        cloud = cloud_of(cluster_id)
        if not cloud:
            print("cluster id of an unknown shape: skipped")
            continue
        quoted = urllib.parse.quote(cluster_id, safe="/:")
        status, listing = call("GET", "/k8s/clusters/%s/agent/credentials" % quoted, token=token)
        rows = data(listing) if isinstance(data(listing), list) else []
        active = [row for row in rows if isinstance(row, dict) and row.get("active")]
        secret_path = "%s/%s.cred" % (AGENT_DIR, cloud)
        id_path = "%s/%s.cluster-id" % (AGENT_DIR, cloud)
        # The credential of the host is the one whose prefix the secret of the file starts with:
        # the existence of the file proves nothing (a revoked secret stays on the disk and the agent
        # dies with 401 -- the crash loop of the EKS measured on 2026-12-20).
        secret = read_secret(secret_path)
        keep = matching_credential(active, secret)
        if keep is not None:
            write_secret(id_path, cluster_id)
            duplicates = [row for row in active if str(row.get("id")) != str(keep.get("id"))]
            if not duplicates:
                print("%s: the active credential (prefix %s) is the one on the host: nothing to do"
                      % (cloud, keep.get("prefix")))
                continue
            if not REVOKE_STALE:
                print("%s: %s active credential(s) besides the one on the host (prefix %s): revoke them with -RevokeStale"
                      % (cloud, len(duplicates), keep.get("prefix")))
                failures += 1
                continue
            # A credential whose secret is not on this host cannot be used: the secret is shown only
            # once. It is revoked through the API (the same revocation the criterion #3 of the M7
            # measures) and the one of the host keeps serving the agent.
            revoked_all = True
            for row in duplicates:
                if not revoke_credential(cloud, quoted, row, token):
                    failures += 1
                    revoked_all = False
                    continue
                print("%s: the duplicate credential (prefix %s) was revoked: it is not the one on the host"
                      % (cloud, row.get("prefix")))
            if not revoked_all:
                continue
            continue
        if active:
            # The secret on the host belongs to no active credential: it is stale (revoked) or absent.
            if not REVOKE_STALE:
                print("%s: the secret on the host is NOT an active credential (%s): revoke it and create a new one"
                      % (cloud, ", ".join(str(row.get("prefix")) for row in active)))
                failures += 1
                continue
            # A credential of a phase that did not leave its secret on this host cannot be used: the secret
            # is shown only once. It is revoked through the API (the same revocation the criterion #3 of
            # the M7 measures) and a new one is created below.
            revoked_all = True
            for row in active:
                if not revoke_credential(cloud, quoted, row, token):
                    failures += 1
                    revoked_all = False
                    continue
                print("%s: the stale credential (prefix %s) was revoked: its secret is not on this host"
                      % (cloud, row.get("prefix")))
            if not revoked_all:
                continue
        status, created = call("POST", "/k8s/clusters/%s/agent/credentials" % quoted,
                                {"expires_in_days": EXPIRES_IN_DAYS}, token=token)
        row = data(created)
        secret = row.get("secret") if isinstance(row, dict) else None
        if not secret:
            print("%s: the credential was not created (HTTP %s)" % (cloud, status))
            failures += 1
            continue
        write_secret(secret_path, str(secret))
        write_secret(id_path, cluster_id)
        print("%s: credential created (slot %s, prefix %s); the secret is on the host in 0600 and was not printed"
              % (cloud, row.get("slot"), row.get("prefix")))
    return 1 if failures else 0


raise SystemExit(main())
'@

# The password of the admin, when the caller has one, travels inside the script (stdin): never in the
# command line of the remote shell, never in a file of the repository.
if ($AdminEmail -or $AdminPassword) {
    $emailJson = $AdminEmail | ConvertTo-Json -Compress
    $passwordJson = $AdminPassword | ConvertTo-Json -Compress
    $code = $code.Replace(
        'email = os.environ.get("CLOUDPILOT_ADMIN_EMAIL") or container_env("ADMIN_BOOTSTRAP_EMAIL")',
        "email = $emailJson"
    ).Replace(
        'password = os.environ.get("CLOUDPILOT_ADMIN_PASSWORD") or container_env("ADMIN_BOOTSTRAP_SECRET")',
        "password = $passwordJson"
    )
}
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("hml-agent-seed-" + [guid]::NewGuid().ToString('N') + '.py')
[IO.File]::WriteAllText($tmp, $code.Replace([string][char]13 + [string][char]10, [string][char]10))
try {
    # HML_AGENT_EXPIRES_DAYS travels in the environment of the remote command, never in the argv of the script.
    $envPrefix = "HML_AGENT_EXPIRES_DAYS=$ExpiresInDays"
    if ($RevokeStale) { $envPrefix += ' HML_AGENT_REVOKE_STALE=1' }
    Invoke-Vps02 "$envPrefix python3 -" -StdinFile $tmp
} finally { Remove-Item $tmp -Force }
