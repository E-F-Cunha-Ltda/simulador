<#
.SYNOPSIS
  The verification of the outbound agents of the three clusters of the HML (SIM-AG-2, item A.4).
.DESCRIPTION
  Runs on vps-02 (the CloudPilot of the HML answers on 127.0.0.1:8020 and the podman of the deploy
  user sees the units). Every item prints PASS or FAIL with the MEASURED value, per cloud. A value
  that could not be read is a FAIL with the reason: nothing is invented here.

  The items: the three clusters online (with access_mode=agent and a fresh reading), zero inbound,
  the revocation, the isolation of the credential, the stale state, the private reachability in the
  three clouds, the precedence of the agent over the direct path, the billing intact and the memory.
#>
[CmdletBinding()]
param(
    [switch]$SkipMutating,
    [int]$FreshSeconds = 300,
    [int]$RevocationSeconds = 60,
    [int]$StaleSeconds = 300,
    [string]$ExpectedCost = ''
)
. "$PSScriptRoot\_common.ps1"
Assert-HostKey

$code = @'
"""The verification of the outbound agents of the HML (SIM-AG-2).

Runs on the host of the HML. Every item prints PASS or FAIL with the measured value, per cloud.
Nothing is invented: a value that could not be read is a FAIL with the reason.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("HML_API", "http://127.0.0.1:8020/api/v1").rstrip("/")
AGENT_DIR = "/home/deploy/.config/cloudpilot-hml/agent"
# The only route of the agent: the ingest of the CloudPilot of the HML.
INGEST_URL = "https://agent-ingest.synthetic-clouds.test/api/v1/k8s/agent/ingest"
CLOUDS = ("eks", "aks", "gke")
FRESH_SECONDS = int(os.environ.get("VERIFY_FRESH_SECONDS", "300"))
REVOCATION_SECONDS = int(os.environ.get("VERIFY_REVOCATION_SECONDS", "60"))
STALE_SECONDS = int(os.environ.get("VERIFY_STALE_SECONDS", "300"))
EXPECTED_COST = os.environ.get("VERIFY_EXPECTED_COST", "")
SKIP_MUTATING = os.environ.get("VERIFY_SKIP_MUTATING", "") == "1"
FAILURES = []
# The report is buffered so that the item "0 environment" can be printed FIRST: it says
# whether the run is valid, and a verdict printed after the results reads as one more
# result. The progress of each item still goes to stderr, so a long run is not silent.
REPORT = []
#: Where the fingerprint measured at the end of the items is written: the wrapper of the
#: .ps1 reads it after restoring the state, because the restoration happens BETWEEN the
#: two measurements of the payload and that window is part of the run.
FINGERPRINT_FILE = "/tmp/verify-agent-fingerprint.json"


def report(item, cloud, ok, measured):
    if not ok:
        FAILURES.append((item, cloud))
    REPORT.append((("PASS" if ok else "FAIL"), item, cloud, measured))
    print("   %s %s" % (item, cloud), file=sys.stderr, flush=True)


def flush_report(environment):
    """The item "0 environment" first, then the items of the run."""
    if environment:
        print(environment, flush=True)
    for verdict, item, cloud, measured in REPORT:
        print("%-4s | %-34s | %-4s | %s" % (verdict, item, cloud, measured), flush=True)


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


def sh(command, allow_failure=False):
    """A command of the host: the output, or the reason it failed.

    ``allow_failure`` keeps the output of a command that exits with a non-zero
    code. ``systemctl --user is-active`` answers "failed" on the stdout and
    exits with 3 when the unit is stopped: that state IS the evidence of the
    stop, and the helper used to swallow it (the line said "unit=?").
    """
    done = subprocess.run(command, shell=True, capture_output=True, text=True, check=False)
    if done.returncode != 0 and not allow_failure:
        return None, (done.stderr or done.stdout).strip()[:200]
    return done.stdout.strip(), None


def container_env(name):
    out, _ = sh("podman exec hml-backend printenv %s" % name)
    return out or ""


def agent_status(token, cluster_id):
    quoted = urllib.parse.quote(cluster_id, safe="/:")
    status, body = call("GET", "/k8s/clusters/%s/agent/status" % quoted, token=token)
    return status, (data(body) if isinstance(data(body), dict) else {})


def seconds_since(stamp):
    if not stamp:
        return None
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - moment).total_seconds()



def psql(query):
    """A read-only query of the database of the HML (the query travels in a file, never in the argv)."""
    path = "/tmp/verify-agent-query.sql"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(query)
    with open(path, "rb") as handle:
        done = subprocess.run(
            ["podman", "exec", "-i", "hml-postgres", "sh", "-c",
             'psql -U "$POSTGRES_USER" -d cloudpilot_hml -At -F "|" -f -'],
            stdin=handle, capture_output=True, text=True, check=False,
        )
    if done.returncode != 0:
        return None, (done.stderr or done.stdout).strip()[:200]
    return [line.split("|") for line in done.stdout.splitlines() if line], None


def read_secret(path):
    """The secret on the host, or None when the file is not there (or is not readable)."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


def matching_credential(active, secret):
    """The active credential whose secret is the one on the host.

    The API shows the secret only once: the prefix is what says whether the file of the host
    still carries the secret of an ACTIVE credential. The mere existence of the file proves
    nothing -- a revoked secret stays on the disk and the agent then answers 401 and dies
    (the crash loop of the EKS, measured on 2026-12-20).
    """
    if not secret:
        return None
    for row in active:
        prefix = str(row.get("prefix") or "")
        if prefix and secret.startswith(prefix):
            return row
    return None


def cost_of(overview):
    """The cost the overview publishes.

    The API of the overview answers ``total_cost``; ``total_cost_usd`` is accepted as a
    fallback. The old name was read here and it never existed in the answer: the comparison of
    the criterion 7 compared ``None`` with the expected value and proved nothing.
    """
    body = data(overview)
    if not isinstance(body, dict):
        return None
    value = body.get("total_cost")
    if value is None:
        value = body.get("total_cost_usd")
    return value


def runtime_fingerprint():
    """The fingerprint of the runtime that answers the HML.

    The HML is shared: another session can recreate the backend in the middle of a
    measurement, and the evidence would then mix two environments. The fingerprint is
    what makes that visible: the container (id, image, start) of the backend and of the
    two workers that share its image, and the revision of the schema.

    Nothing secret is read here: the ids, the images and the revision are not
    credentials.
    """
    fingerprint = {}
    for name in ("hml-backend", "hml-worker", "hml-beat"):
        out, _ = sh("podman inspect %s --format '{{.Id}}|{{.Image}}|{{.State.StartedAt}}'" % name)
        fingerprint[name] = (out or "").strip()
    out, _ = sh("podman exec hml-backend /app/.venv/bin/python -m alembic current")
    revision = ""
    for line in (out or "").splitlines():
        line = line.strip()
        if "(" in line and " " in line:
            revision = line.split()[0]
    fingerprint["revision"] = revision
    return fingerprint


def fingerprint_drift(before, after):
    """The fields of the fingerprint that changed. Empty = the same environment."""
    keys = sorted(set(before) | set(after))
    return [key for key in keys if before.get(key) != after.get(key)]


def environment_line(before, after):
    """The item "0 environment": the run is evidence only if the runtime did not move."""
    drift = fingerprint_drift(before, after)
    if drift:
        FAILURES.append(("0 environment", "hml"))
        return ("FAIL | %-34s | %-4s | environment changed during the check | changed=%s | before=%s | after=%s"
                % ("0 environment", "hml", ",".join(drift),
                   json.dumps(before, sort_keys=True), json.dumps(after, sort_keys=True)))
    return ("PASS | %-34s | %-4s | the runtime did not change (container, image, started_at, revision)"
            % ("0 environment", "hml"))


def write_fingerprint(fingerprint):
    """Leaves the measured fingerprint for the wrapper of the .ps1."""
    try:
        with open(FINGERPRINT_FILE, "w", encoding="utf-8") as handle:
            json.dump(fingerprint, handle, sort_keys=True)
    except OSError:
        pass


def abort(before, message):
    """An abort before the items: the run says why and publishes no partial report."""
    after = runtime_fingerprint()
    write_fingerprint(after)
    flush_report(environment_line(before, after))
    print(message)
    return 2


def main():
    # The fingerprint BEFORE anything: the run measures ONE environment.
    fingerprint_before = runtime_fingerprint()
    email = container_env("ADMIN_BOOTSTRAP_EMAIL")
    password = container_env("ADMIN_BOOTSTRAP_SECRET")
    if not email or not password:
        return abort(fingerprint_before, "FAIL | the admin of the HML is not reachable (no email and no password)")
    status, login = call("POST", "/auth/login", {"email": email, "password": password})
    if status != 200 or not isinstance(login, dict) or "access_token" not in login:
        return abort(fingerprint_before, "FAIL | login of the admin of the HML (HTTP %s)" % status)
    token = login["access_token"]
    status, config = call("GET", "/finops/kubernetes/config", token=token)
    body = data(config) if isinstance(data(config), dict) else {}
    ids = [str(entry) for entry in (body.get("clusters") or [])]
    clusters = {}
    for cluster_id in ids:
        if cluster_id.startswith("arn:aws:eks:"):
            clusters["eks"] = cluster_id
        elif "/providers/Microsoft.ContainerService/managedClusters/" in cluster_id:
            clusters["aks"] = cluster_id
        elif "/clusters/" in cluster_id or "container.googleapis.com" in cluster_id:
            clusters["gke"] = cluster_id
    if len(clusters) != len(CLOUDS):
        return abort(fingerprint_before, "FAIL | the three clusters of the HML | found %s" % sorted(clusters))

    # The cost of the HML BEFORE the check: the criterion is that the billing does not change
    # because of the agent, so the comparison happens inside the run.
    cost_before = cost_of(call("GET", "/finops/kubernetes/overview", token=token)[1])

    # 1. online, access_mode=agent and a fresh reading, per cloud.
    for cloud in CLOUDS:
        cluster_id = clusters[cloud]
        status, info = agent_status(token, cluster_id)
        state = info.get("state")
        coverage = info.get("coverage") or {}
        ages = {}
        for kind, entry in coverage.items():
            age = seconds_since((entry or {}).get("observed_at"))
            if age is not None:
                ages[kind] = int(age)
        freshest = max(ages.values()) if ages else None
        fresh = freshest is not None and freshest < FRESH_SECONDS
        report("1 online", cloud, status == 200 and state == "online" and fresh,
               "state=%s kinds=%s oldest=%ss (limit %ss)" % (state, len(ages), freshest, FRESH_SECONDS))
        rows, error = psql(
            "select access_mode, reachability from k8s_cluster_access where cluster_id = '%s'"
            % cluster_id.replace("'", "''"),
        )
        mode = rows[0][0] if rows and not error else "?"
        reach = rows[0][1] if rows and not error else "?"
        report("1 access_mode=agent", cloud, mode == "agent", "access_mode=%s reachability=%s" % (mode, reach))

    # 2. zero inbound: no port published by the units of the agent, and no direct attempt counted.
    for cloud in CLOUDS:
        out, error = sh("podman port sim-agent-%s" % cloud)
        published = (out or "").strip()
        report("2 zero inbound (port)", cloud, not published,
               "published=%s" % (published if published else "none"))
    # grep -c exits 1 when the count is zero: without the || true the GOOD case (no attempt at all)
    # would be read as a failure of the command.
    attempts, _ = sh("podman logs sim-k8s-front 2>&1 | grep -c ' 444 ' || true")
    report("2 zero inbound (attempts)", "hml", attempts == "0",
           "direct attempts counted by the front: %s" % attempts)


    # 4. isolation: the credential of the EKS with the cluster id of the AKS.
    #    It runs BEFORE the revocation of the item 3: a revoked credential
    #    answers 401 (agent_credential_invalid) and the mismatch of the
    #    cluster would never be measured.
    key_path = "%s/eks.cred" % AGENT_DIR
    if not os.path.exists(key_path):
        report("4 isolation", "eks", False, "the credential of the EKS is not on the host")
    else:
        key = open(key_path, encoding="utf-8").read().strip()
        other = clusters["aks"]
        payload = {
            "kind": "nodes", "schema_version": 2, "cluster_id": other,
            # The contract refuses a reading whose timestamp is outside the
            # window: the probe carries the moment of the probe.
            "observed_at": datetime.now(timezone.utc).isoformat(), "interval_seconds": 120,
            "agent_version": "verify", "kube_system_uid": "verify", "data": {"items": []},
        }
        inner = [
            "import json",
            "import ssl",
            "import urllib.error",
            "import urllib.request",
            "payload = json.dumps(" + json.dumps(payload) + ").encode()",
            "headers = " + json.dumps({"Content-Type": "application/json", "X-API-Key": key}),
            "request = urllib.request.Request(" + json.dumps(INGEST_URL) + ", data=payload, method=" + json.dumps("POST") + ", headers=headers)",
            "context = ssl.create_default_context(cafile=" + json.dumps("/certs/ca-bundle.pem") + ")",
            "try:",
            "    with urllib.request.urlopen(request, timeout=30, context=context) as response:",
            "        print(response.status)",
            "except urllib.error.HTTPError as error:",
            "    body = error.read().decode(errors=" + json.dumps("replace") + ")",
            "    code = " + json.dumps(""),
            "    try:",
            "        code = json.loads(body).get(" + json.dumps("data") + ", {}).get(" + json.dumps("code") + ", " + json.dumps("") + ")",
            "    except ValueError:",
            "        pass",
            "    print(" + json.dumps("%s %s") + " % (error.code, code))",
        ]
        script = chr(10).join(inner)
        done = subprocess.run(["podman", "exec", "-i", "hml-backend", "/app/.venv/bin/python", "-"],
                               input=script, capture_output=True, text=True, check=False)
        answer = (done.stdout or "").strip().splitlines()[-1] if done.stdout else ""
        parts = answer.split(" ") if answer else []
        status_text = parts[0] if parts else ""
        code = parts[1] if len(parts) > 1 else ""
        report("4 isolation", "eks", status_text == "403" and code == "agent_cluster_mismatch",
               "answer=%s (the credential of the EKS with the cluster id of the AKS)" % (answer or "no answer"))

    # 3. revocation: the next request of the agent is refused and the state becomes revoked.
    if SKIP_MUTATING:
        report("3 revocation", "eks", False, "NAO EXECUTADO (the check changes the HML)")
    else:
        cluster_id = clusters["eks"]
        quoted = urllib.parse.quote(cluster_id, safe="/:")
        status, listing = call("GET", "/k8s/clusters/%s/agent/credentials" % quoted, token=token)
        rows = data(listing) if isinstance(data(listing), list) else []
        active = [row for row in rows if isinstance(row, dict) and row.get("active")]
        # The credential that is revoked is the one the AGENT uses: the secret of the host says
        # which one it is (the API shows the secret only once; the prefix identifies it).
        # Revoking another one would leave the agent delivering and the state would never
        # become "revoked" -- the check would measure the wrong credential.
        secret = read_secret("%s/eks.cred" % AGENT_DIR)
        keep = matching_credential(active, secret)
        if keep is None:
            report("3 revocation", "eks", False,
                   "the secret of the host matches no active credential (%s): nothing was revoked"
                   % (", ".join(str(row.get("prefix")) for row in active) or "none"))
        else:
            credential_id = keep.get("id")
            status, _ = call("POST", "/k8s/clusters/%s/agent/credentials/%s/revoke" % (quoted, credential_id),
                             None, token=token)
            deadline = time.monotonic() + REVOCATION_SECONDS
            state = ""
            while time.monotonic() < deadline:
                _, info = agent_status(token, cluster_id)
                state = info.get("state")
                if state == "revoked":
                    break
                time.sleep(3)
            report("3 revocation", "eks", state == "revoked",
                   "state=%s in <%ss (the revoke of the prefix %s answered HTTP %s)"
                   % (state, REVOCATION_SECONDS, keep.get("prefix"), status))

    # 5. stale: the agent of the GKE is stopped for twice the interval.
    if SKIP_MUTATING:
        report("5 stale", "gke", False, "NAO EXECUTADO (the check stops a unit)")
    else:
        # The paragem e MEDIDA: a unit e o container sao lidos depois do comando.
        # A medicao anterior engolia o erro do comando e media um "online" que
        # nao provava nada: com o agente a correr, o estado stale nunca chega.
        _, stop_error = sh("systemctl --user stop sim-agent-gke.service")
        # A unit parada e um estado CONHECIDO ("failed", "inactive", ...): um estado
        # desconhecido (a leitura falhou) nao prova a paragem.
        active, _ = sh("systemctl --user is-active sim-agent-gke.service", allow_failure=True)
        active = (active or "?").strip()
        running, _ = sh("podman ps --filter name=sim-agent-gke --format {{.Names}}")
        running = (running or "").strip()
        stopped_states = ("failed", "inactive", "deactivated", "dead", "exited")
        stopped = active in stopped_states and not running
        if not stopped:
            report("5 stale", "gke", False,
                   "the agent was not stopped (unit=%s, container=%s, error=%s)"
                   % (active, running or "none", stop_error or "none"))
        else:
            time.sleep(STALE_SECONDS)
            _, info = agent_status(token, clusters["gke"])
            state = info.get("state")
            # The evidence carries the INPUTS of the rule: the contact the state
            # is measured from and the interval it is measured against. Without
            # them a "online" that contradicts the stop cannot be read.
            report("5 stale", "gke", state == "stale",
                   "state=%s after %ss without the agent (unit=%s, container=%s, "
                   "last_contact_at=%s, interval=%s)"
                   % (state, STALE_SECONDS, active, running or "none",
                      info.get("last_contact_at"), info.get("interval_seconds")))
        _, start_error = sh("systemctl --user start sim-agent-gke.service")
        deadline = time.monotonic() + 180
        state = ""
        while time.monotonic() < deadline:
            _, info = agent_status(token, clusters["gke"])
            state = info.get("state")
            if state == "online":
                break
            time.sleep(5)
        report("5 stale (back online)", "gke", state == "online" and not start_error,
               "state=%s after the restart (error=%s)" % (state, start_error or "none"))

    # 6. the private reachability of the three clouds.
    for cloud in CLOUDS:
        rows, error = psql(
            "select access_mode, reachability from k8s_cluster_access where cluster_id = '%s'"
            % clusters[cloud].replace("'", "''"),
        )
        reach = rows[0][1] if rows and not error else "?"
        report("6 private reachability", cloud, reach == "private_no_route", "reachability=%s" % reach)

    # 6b. precedence: the direct path does not write the inventory while the agent is online.
    for cloud in CLOUDS:
        _, info = agent_status(token, clusters[cloud])
        contact = info.get("last_contact_at")
        rows, error = psql(
            "select count(*) from k8s_node_inventory where cluster_id = '%s'"
            " and observed_date = current_date and created_at > '%s'"
            % (clusters[cloud].replace("'", "''"), (contact or "1970-01-01T00:00:00+00:00")),
        )
        count = rows[0][0] if rows and not error else "?"
        report("6b precedence (agent over direct)", cloud, count == "0",
               "rows written by the direct path after the contact of the agent: %s" % count)

    # 7. the billing is intact: the cost of the three clusters.
    #    The comparison is inside the run: the cost read BEFORE the check (the agent was
    #    stopped and a credential was revoked in between) has to be the same after it.
    status, overview = call("GET", "/finops/kubernetes/overview", token=token)
    total = cost_of(overview)
    if EXPECTED_COST:
        report("7 billing intact", "hml", str(total) == EXPECTED_COST,
               "total_cost=%s (expected %s; before the check: %s)" % (total, EXPECTED_COST, cost_before))
    elif cost_before is None:
        report("7 billing intact", "hml", False,
               "the cost could not be read before the check: nothing to compare")
    else:
        report("7 billing intact", "hml", status == 200 and str(total) == str(cost_before),
               "total_cost=%s (before the check: %s)" % (total, cost_before))

    # 8. the memory of the three units.
    out, _ = sh("awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo")
    report("8 memory", "hml", True, "MemAvailable=%s MiB" % out)
    out, _ = sh("podman stats --no-stream --format '{{.Name}} {{.MemUsage}}' | grep '^sim-agent-'")
    for line in (out or "").splitlines():
        report("8 memory of the unit", line.split(" ")[0], True, line)

    # The fingerprint AFTER the items: if the runtime moved in between, the evidence
    # mixes two environments and the run is not evidence.
    fingerprint_after = runtime_fingerprint()
    write_fingerprint(fingerprint_after)
    flush_report(environment_line(fingerprint_before, fingerprint_after))

    print("")
    print("FAILURES: %d" % len(FAILURES))
    for item, cloud in FAILURES:
        print("  FAIL %s %s" % (item, cloud))
    return 1 if FAILURES else 0


raise SystemExit(main())
'@

# The expectations of the run travel in the environment of the remote command, never in the argv of the
# script and never in a file of the repository.
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("hml-agent-verify-" + [guid]::NewGuid().ToString('N') + '.py')
[IO.File]::WriteAllText($tmp, $code.Replace([string][char]13 + [string][char]10, [string][char]10))
try {
    Invoke-Vps02 "VERIFY_FRESH_SECONDS=$FreshSeconds VERIFY_REVOCATION_SECONDS=$RevocationSeconds VERIFY_STALE_SECONDS=$StaleSeconds VERIFY_EXPECTED_COST=$ExpectedCost VERIFY_SKIP_MUTATING=$(if ($SkipMutating) { 1 } else { 0 }) python3 -" -StdinFile $tmp
} finally { Remove-Item $tmp -Force }

# The revocation of the item 3 leaves the EKS without a credential: the
# secret is shown once by the API, so the credential is re-created here and the
# agent is restarted (it reads the credential once, at the start). Without this
# the verification would leave the HML with one cluster offline.
if (-not $SkipMutating) {
    Write-Host '==> the credential revoked by the check is re-created and the agent of the EKS is restarted'
    & (Join-Path $PSScriptRoot 'seed-hml-agent.ps1') -RevokeStale
    Invoke-Vps02 'systemctl --user restart sim-agent-eks.service'
}

# ── the window of the restoration ────────────────────────────────────────────
# The payload measured the fingerprint before and after the items; the restoration
# above happened BETWEEN those two measurements, so the runtime is read once more,
# here, AFTER the state was restored. If it differs from the fingerprint the payload
# left behind, the environment changed during the run: the run is not evidence and
# the script fails (exit != 0) instead of publishing a mixed result.
$fingerprintFile = '/tmp/verify-agent-fingerprint.json'
$remoteFingerprint = 'printf ''hml-backend|''; podman inspect hml-backend --format "{{.Id}}|{{.Image}}|{{.State.StartedAt}}" 2>/dev/null; printf ''\nhml-worker|''; podman inspect hml-worker --format "{{.Id}}|{{.Image}}|{{.State.StartedAt}}" 2>/dev/null; printf ''\nhml-beat|''; podman inspect hml-beat --format "{{.Id}}|{{.Image}}|{{.State.StartedAt}}" 2>/dev/null; printf ''\nrevision|''; podman exec hml-backend /app/.venv/bin/python -m alembic current 2>/dev/null | grep ''('' | tail -1'
$current = @{}
foreach ($line in ((Invoke-Vps02 $remoteFingerprint) -join "`n").Split("`n")) {
    $parts = $line -split '\|', 2
    if ($parts.Count -eq 2) { $current[$parts[0].Trim()] = $parts[1].Trim() }
}
if ($current.ContainsKey('revision')) { $current['revision'] = ($current['revision'] -split '\s+')[0] }
$after = Invoke-Vps02 "cat $fingerprintFile 2>/dev/null || echo '{}'"
$measured = ($after -join "`n") | ConvertFrom-Json
$drift = @()
foreach ($property in $measured.PSObject.Properties) {
    $expected = [string]$property.Value
    $actual = if ($current.ContainsKey($property.Name)) { [string]$current[$property.Name] } else { '' }
    if ($expected -ne $actual) { $drift += $property.Name }
}
if ($drift.Count -gt 0) {
    Write-Host ("FAIL | environment changed during the check | changed={0} | after_the_items={1} | now={2}" -f ($drift -join ','), (($measured | ConvertTo-Json -Compress)), (($current | ConvertTo-Json -Compress)))
    exit 1
}
