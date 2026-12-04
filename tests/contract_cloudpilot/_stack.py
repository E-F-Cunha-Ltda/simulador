"""The local stack the contract test runs the CloudPilot code against.

What it needs, and what it starts when missing (and stops again at the end of the session):

* the three kwok clusters (``deploy/k8s-kwok/cluster.ps1 -Action up|seed|karpenter``): NEVER started here; the
  session is skipped when they do not answer;
* the three cloud simulators as local processes, each in its own venv (the venvs live outside the repository,
  ``D:\\Projetos\\_scratch\\venv-<sim>``, and hold what each ``Containerfile`` installs):
  aws-sim (HTTP, the account's ``endpoint_url``), azure-sim (TLS, ``management.azure.com`` and
  ``login.microsoftonline.com``) and gcp-sim (TLS, ``container.googleapis.com`` and ``oauth2.googleapis.com``);
* the apiserver front: nginx with ``deploy/synthetic-clouds/tls-front/k8s-apiservers.conf`` on the three kwok
  networks, published on loopback (it replaces the client credential with the static token of the cluster);
* a throw-away PostgreSQL (loopback only) for the parts of the product that read the database.

Every port is on 127.0.0.1. Nothing here writes outside ``deploy/k8s-kwok/.state/contract`` (git-ignored).
"""

from __future__ import annotations

import os
import shutil
import ssl
import subprocess
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
STATE = REPO / "deploy" / "k8s-kwok" / ".state"
WORK = STATE / "contract"
SCRATCH = Path(os.environ.get("K8S_CONTRACT_SCRATCH", r"D:\Projetos\_scratch"))
#: The TLS directory of the front: ca.crt signs server-clouds.crt (googleapis + the three apiserver names) and
#: server.crt (management.azure.com, login.microsoftonline.com). Written by deploy/k8s-kwok/front.py.
TLS = Path(os.environ.get("K8S_CONTRACT_TLS_DIR", str(SCRATCH / "front-tls")))
#: Rendered GCP REST fixtures the gcp-sim refuses to start without (any rendered day of the estate).
GCP_FIXTURES = os.environ.get("K8S_CONTRACT_GCP_FIXTURES", "")

PORTS = {"aws": 18086, "azure_http": 18080, "azure_tls": 18444, "gcp": 18085, "front": 18443, "pg": 25432, "bq": 19050}
BQ = "contract-bq"
BQ_IMAGE = "ghcr.io/jjviscomi/bqemulator@sha256:74a00b12add6e5676ea7fb15b78a31aff0c5904ddc2bcf5481194edd5ebcdadc"
APISERVERS = {"aws": 16443, "azure": 16444, "gcp": 16445}
CLUSTER_DIR = {"aws": "eks", "azure": "aks", "gcp": "gke"}
FRONT = "contract-k8s-front"
PG = "contract-pg"
#: The HML bucket and export (deploy/vps02/bin/seed_hml_accounts.py AWS_BUCKET / AWS_EXPORT_NAME).
AWS_BUCKET = "synthetic-focus12-daily-full"
AWS_CUR_EXPORT = "synthetic-cur-legacy-daily"
SSM_DOCUMENT = Path(os.environ.get("K8S_CONTRACT_SSM_DOCUMENT", r"D:\Projetos\cloudpilot-deploy\infra\ssm\cloudpilot-k8s-read.yaml"))
GENERATOR_PYTHON = Path(os.environ.get("K8S_CONTRACT_GENERATOR_PYTHON", r"D:\Projetos\Simulador\.venv\Scripts\python.exe"))
PG_URL = f"postgresql+asyncpg://contract:contract@127.0.0.1:{PORTS['pg']}/contract"


def _ok(url: str, *, cafile: Path | None = None, loose_name: bool = False) -> bool:
    context = ssl.create_default_context(cafile=str(cafile)) if cafile else None
    if context is not None and loose_name:
        context.check_hostname = False  # loopback probe only: the real name is checked by the tests
    try:
        with urllib.request.urlopen(url, timeout=3, context=context) as response:  # noqa: S310 - loopback
            return response.status == 200
    except OSError:
        return False


def cluster_answers(cloud: str) -> bool:
    token = (STATE / CLUSTER_DIR[cloud] / "token").read_text(encoding="utf-8").strip()
    context = ssl.create_default_context(cafile=str(STATE / CLUSTER_DIR[cloud] / "ca.crt"))
    context.check_hostname = False
    request = urllib.request.Request(  # noqa: S310 - loopback
        f"https://127.0.0.1:{APISERVERS[cloud]}/version", headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=3, context=context) as response:  # noqa: S310
            return response.status == 200
    except OSError:
        return False


@dataclass
class Stack:
    started_processes: list[subprocess.Popen[bytes]] = field(default_factory=list)
    started_containers: list[str] = field(default_factory=list)

    # ── simulators ─────────────────────────────────────────────────────────────────────────────
    def _spawn(self, name: str, venv: str, args: list[str], env: dict[str, str]) -> None:
        WORK.mkdir(parents=True, exist_ok=True)
        python = SCRATCH / venv / "Scripts" / "python.exe"
        if not python.is_file():
            raise RuntimeError(f"{name}: venv missing at {python} (install what emulators/{name}/Containerfile installs)")
        full = {**os.environ, **env, "PYTHONDONTWRITEBYTECODE": "1"}
        out = (WORK / f"{name}.log").open("wb")
        self.started_processes.append(
            subprocess.Popen([str(python), *args], cwd=REPO, env=full, stdout=out, stderr=subprocess.STDOUT)  # noqa: S603
        )

    def ensure_sims(self) -> None:
        bundle = {c: str(STATE / d / "bundle" / "bundle.json") for c, d in CLUSTER_DIR.items()}
        if not _ok(f"http://127.0.0.1:{PORTS['aws']}/healthz"):
            self._spawn(
                "aws-sim",
                "venv-aws-sim",
                ["-m", "aws_sim", "serve", "--host", "127.0.0.1", "--port", str(PORTS["aws"])],
                {
                    "PYTHONPATH": f"{REPO};{REPO / 'emulators' / 'aws-sim'}",
                    "SEED": "123",
                    "PROFILE": "medium",
                    "CURRENCY": "USD",
                    "AWS_SIM_K8S_BUNDLE": bundle["aws"],
                    "AWS_SIM_K8S_FRONT_CA_FILE": str(TLS / "ca.crt"),
                    "AWS_SIM_K8S_APISERVER_URL": f"https://127.0.0.1:{APISERVERS['aws']}",
                    "AWS_SIM_K8S_APISERVER_CA_FILE": str(STATE / "eks" / "ca.crt"),
                    "AWS_SIM_K8S_TOKEN_FILE": str(STATE / "eks" / "token"),
                    # The writable S3 store the delivery publishes the CUR into, as sim-aws in HML (FEAT-006).
                    "AWS_SIM_BUCKET": AWS_BUCKET,
                    "AWS_SIM_S3_STORE_DIR": str(_s3_store()),
                    "AWS_SIM_S3_WRITABLE": "1",
                    # The managed node runs the document CloudPilot publishes (read from its repository, read-only).
                    "AWS_SIM_K8S_SSM_DOCUMENT": str(SSM_DOCUMENT),
                },
            )
        if not _ok(f"http://127.0.0.1:{PORTS['azure_http']}/healthz"):
            self._spawn(
                "azure-sim",
                "venv-azure-sim",
                [
                    "-m", "azure_sim", "serve", "--host", "127.0.0.1", "--port", str(PORTS["azure_http"]),
                    "--tls-port", str(PORTS["azure_tls"]),
                    "--tls-cert", str(TLS / "server.crt"), "--tls-key", str(TLS / "server.key"),
                ],
                {
                    "PYTHONPATH": f"{REPO};{REPO / 'emulators' / 'azure-sim'}",
                    "SEED": "123",
                    "PROFILE": "small",
                    "API_PORT": str(PORTS["azure_http"]),
                    "AZURE_SIM_K8S_BUNDLE": bundle["azure"],
                    "AZURE_SIM_K8S_FRONT_CA_FILE": str(TLS / "ca.crt"),
                    "AZURE_SIM_K8S_TOKEN_FILE": str(STATE / "aks" / "token"),
                },
            )
        if not _ok(f"https://127.0.0.1:{PORTS['gcp']}/healthz", cafile=TLS / "ca.crt", loose_name=True):
            fixtures = GCP_FIXTURES or _latest_gcp_fixtures()
            self._spawn(
                "gcp-sim",
                "venv-gcp-sim",
                [
                    "-m", "uvicorn", "gcp_sim.app:app", "--host", "127.0.0.1", "--port", str(PORTS["gcp"]),
                    "--ssl-certfile", str(TLS / "server-clouds.crt"), "--ssl-keyfile", str(TLS / "server-clouds.key"),
                ],
                {
                    "PYTHONPATH": f"{REPO};{REPO / 'emulators' / 'gcp-sim'}",
                    "GCP_SIM_FIXTURES_DIR": fixtures,
                    "GCP_SIM_K8S_BUNDLE": bundle["gcp"],
                    "GCP_SIM_K8S_FRONT_CA_FILE": str(TLS / "ca.crt"),
                    # The BigQuery proxy (a workaround of the emulator's UNNEST alias collision), as in HML.
                    "GCP_SIM_BIGQUERY_UPSTREAM": f"http://127.0.0.1:{PORTS['bq']}",
                },
            )
        deadline = time.monotonic() + 900  # aws-sim builds the medium estate at start (minutes)
        while time.monotonic() < deadline:
            if (
                _ok(f"http://127.0.0.1:{PORTS['aws']}/healthz")
                and _ok(f"http://127.0.0.1:{PORTS['azure_http']}/healthz")
                and _ok(f"https://127.0.0.1:{PORTS['gcp']}/healthz", cafile=TLS / "ca.crt", loose_name=True)
            ):
                return
            for process in self.started_processes:
                if process.poll() is not None:
                    raise RuntimeError(f"a simulator exited ({process.args}); see {WORK}")
            time.sleep(3)
        raise RuntimeError(f"simulators did not become healthy; see {WORK}")

    # ── containers ─────────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _running(name: str) -> bool:
        result = subprocess.run(  # noqa: S603, S607
            ["docker", "inspect", "-f", "{{.State.Running}}", name], capture_output=True, text=True, check=False
        )
        return result.stdout.strip() == "true"

    def _docker(self, *args: str) -> None:
        subprocess.run(["docker", *args], check=True, capture_output=True)  # noqa: S603, S607

    def ensure_front(self) -> None:
        if self._running(FRONT):
            return
        subprocess.run(["docker", "rm", "-f", FRONT], capture_output=True, check=False)  # noqa: S603, S607
        conf = REPO / "deploy" / "synthetic-clouds" / "tls-front" / "k8s-apiservers.conf"
        self._docker(
            "run", "-d", "--name", FRONT, "--network", "kwok-kwok-eks", "-p", f"127.0.0.1:{PORTS['front']}:443",
            "-v", f"{TLS}:/certs:ro", "-v", f"{STATE / 'front'}:/etc/nginx/k8s:ro",
            "-v", f"{conf}:/etc/nginx/conf.d/k8s-apiservers.conf:ro", "nginx:1.27-alpine",
        )
        self.started_containers.append(FRONT)
        for network in ("kwok-kwok-aks", "kwok-kwok-gke"):
            self._docker("network", "connect", network, FRONT)
        time.sleep(2)

    def ensure_pg(self) -> None:
        if self._running(PG):
            return
        subprocess.run(["docker", "rm", "-f", PG], capture_output=True, check=False)  # noqa: S603, S607
        self._docker(
            "run", "-d", "--name", PG, "-p", f"127.0.0.1:{PORTS['pg']}:5432", "-e", "POSTGRES_PASSWORD=contract",
            "-e", "POSTGRES_USER=contract", "-e", "POSTGRES_DB=contract", "postgres:16-alpine",
        )
        self.started_containers.append(PG)
        for _ in range(60):
            if subprocess.run(["docker", "exec", PG, "pg_isready", "-U", "contract"], capture_output=True, check=False).returncode == 0:  # noqa: S603, S607
                time.sleep(1)
                return
            time.sleep(1)
        raise RuntimeError("postgres did not start")

    def ensure_bq(self) -> None:
        """The BigQuery emulator HML runs (same image digest as deploy/vps02/quadlet/sim-bq.container)."""
        if not self._running(BQ):
            subprocess.run(["docker", "rm", "-f", BQ], capture_output=True, check=False)  # noqa: S603, S607
            self._docker("run", "-d", "--name", BQ, "-p", f"127.0.0.1:{PORTS['bq']}:9050", "-e", "PROJECTS=synthetic,contoso-prod-01", BQ_IMAGE)
            self.started_containers.append(BQ)
        for _ in range(60):
            if _ok(f"http://127.0.0.1:{PORTS['bq']}/healthz"):
                return
            time.sleep(1)
        raise RuntimeError("bigquery emulator did not start")

    def down(self) -> None:
        if os.environ.get("K8S_CONTRACT_KEEP") == "1":
            return
        for process in self.started_processes:
            process.terminate()
        for name in self.started_containers:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)  # noqa: S603, S607


def _latest_gcp_fixtures() -> str:
    """The newest rendered ``gcp_rest_fixtures`` under any checkout's ``out/daily`` (gcp-sim needs one to boot)."""
    roots = [REPO / "tools" / "synthetic_clouds" / "out" / "daily", REPO.parents[1] / "tools" / "synthetic_clouds" / "out" / "daily"]
    found = sorted(
        (p for root in roots if root.is_dir() for p in root.glob("*/*/render/gcp_rest_fixtures") if any(p.iterdir())),
        key=lambda p: p.parts[-4],
    )
    if not found:
        raise RuntimeError("no rendered gcp_rest_fixtures found; set K8S_CONTRACT_GCP_FIXTURES")
    return str(found[-1])


def _s3_store() -> Path:
    path = WORK / "s3"
    path.mkdir(parents=True, exist_ok=True)
    return path


def deliver_cur() -> None:
    """Publish the legacy CUR into aws-sim with the generator's real deliverer (generator venv, a subprocess)."""
    subprocess.run(  # noqa: S603
        [str(GENERATOR_PYTHON), str(REPO / "tests" / "contract_cloudpilot" / "export_billing.py"), "--deliver-cur",
         f"http://127.0.0.1:{PORTS['aws']}", AWS_BUCKET],
        cwd=REPO, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, check=True, capture_output=True,
    )


AS_OF = "2026-02-10T12:00:00Z"


def reseed(cluster_dir: str, pod_names: set[tuple[str, str]]) -> None:
    """Put a cluster back to the seed after the governed writes (the rollouts leave controller-made pods).

    The FEAT-002 procedure: kube-controller-manager stopped, every pod that is not a seeded one (or that a
    StatefulSet recreated from a changed template) deleted, the seeder run with the tick at the bundle's as_of, kcm
    started again. Same as ``cluster.ps1 -Action seed`` on a fresh cluster.
    """
    import json

    kubeconfig = str(STATE / cluster_dir / "kubeconfig")
    kcm = f"kwok-kwok-{cluster_dir}-kube-controller-manager"
    subprocess.run(["docker", "stop", kcm], check=True, capture_output=True)  # noqa: S603, S607
    try:
        listed = subprocess.run(  # noqa: S603, S607
            ["kubectl", "--kubeconfig", kubeconfig, "get", "pods", "-A", "-o", "json"], check=True, capture_output=True, text=True
        )
        for pod in json.loads(listed.stdout)["items"]:
            meta = pod["metadata"]
            owners = {o["kind"] for o in meta.get("ownerReferences") or []}
            if "Job" in owners:
                continue
            if (meta["namespace"], meta["name"]) not in pod_names or "StatefulSet" in owners:
                subprocess.run(  # noqa: S603, S607
                    ["kubectl", "--kubeconfig", kubeconfig, "delete", "pod", "-n", meta["namespace"], meta["name"], "--wait=true"],
                    check=True, capture_output=True,
                )
        # With kcm stopped the seeder creates the seeded pods itself (a pod a StatefulSet recreates differs from the
        # seeded one in controller-set fields, and a pod spec cannot be patched).
        script = REPO / "deploy" / "k8s-kwok" / "cluster.ps1"
        with (WORK / f"reseed-{cluster_dir}.log").open("wb") as out:
            subprocess.run(  # noqa: S603, S607
                ["pwsh", "-NoProfile", "-File", str(script), "-Action", "seed", "-Cloud", cluster_dir, "-At", AS_OF],
                check=True, stdout=out, stderr=subprocess.STDOUT,
            )
    finally:
        subprocess.run(["docker", "start", kcm], check=True, capture_output=True)  # noqa: S603, S607


def mint_leaf(name: str, dns_names: list[str]) -> tuple[str, str]:
    """A leaf of the front CA for ``dns_names`` in the git-ignored work dir (the CA key never leaves the TLS dir)."""
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    ca_cert = x509.load_pem_x509_certificate((TLS / "ca.crt").read_bytes())
    ca_key = serialization.load_pem_private_key((TLS / "ca.key").read_bytes(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns_names[0])]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in dns_names]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())  # type: ignore[arg-type]
    )
    WORK.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = WORK / f"{name}.crt", WORK / f"{name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return str(cert_path), str(key_path)


def load_bigquery(statements: list[str], table: str) -> None:
    """Run the renderer's DDL and INSERTs in the emulator (what gcp_sim.provision does in HML).

    The table's rows are deleted between the DDL and the INSERTs: with ``K8S_CONTRACT_KEEP=1`` the emulator outlives
    the session, and ``INSERT`` appends (measured 2026-12-04: 47 copies of each day after a kept container, so the
    GKE day cost read 45x the export). DELETE, not DROP: the delivery deletes the same way against this emulator.
    """
    import json

    ddl = [s for s in statements if not s.lstrip().upper().startswith("INSERT")]
    inserts = [s for s in statements if s.lstrip().upper().startswith("INSERT")]
    for statement in [*ddl, f"DELETE FROM `{table}` WHERE TRUE", *inserts]:
        body = json.dumps({"query": statement, "useLegacySql": False}).encode()
        request = urllib.request.Request(  # noqa: S310 - loopback
            f"http://127.0.0.1:{PORTS['bq']}/bigquery/v2/projects/synthetic/queries", data=body,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            if response.status != 200:
                raise RuntimeError(f"bigquery load failed: {response.status}")


def docker_available() -> bool:
    return shutil.which("docker") is not None
