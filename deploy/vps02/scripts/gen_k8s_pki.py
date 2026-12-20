"""PKI, tokens and kubeconfigs of the three HML kwok clusters (local, run by gen-tls.ps1; FEAT-005).

Writes, OUTSIDE the repository, under ``<out>/<eks|aks|gke>/``::

    pki/ca.crt pki/admin.crt pki/admin.key   kube-apiserver serving + client certificate (as kwokctl does)
    ca.key                                   NEVER uploaded (deploy.ps1 uploads an explicit allow-list)
    tokens.csv                               ``--token-auth-file``: sim-seed (system:masters) + cloudpilot (group)
    token                                    sim-seed bearer token (seeder, Karpenter)
    cloudpilot-token                         the token the TLS front swaps in for CloudPilot's own credential
    kubeconfig                               client-cert kubeconfig of kcm/scheduler/kwok/metrics-server (127.0.0.1)
    kubeconfig-karpenter                     token kubeconfig of Karpenter KWOK (127.0.0.1, tls-server-name localhost)

and ``<out>/front/``: ``front-token.conf`` (nginx maps), ``kwok-ca-<c>.crt``. Existing material is kept
(re-running never rotates a token or a CA); ``--force`` regenerates. Nothing is printed except file names.

    python gen_k8s_pki.py <out-dir> [--force]
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import ipaddress
import re
import secrets
import shutil
import subprocess
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
except ImportError:  # the render of the RBAC of the agent does NOT need the PKI (--agent-rbac-only)
    x509 = None  # type: ignore[assignment]

CLUSTERS = ("eks", "aks", "gke")
CLOUDPILOT_GROUP = "cloudpilot-hml"  # tools.synthetic_clouds.k8s_seed.harness.CLOUDPILOT_GROUP (a test pins both)
DAYS = 3650
#: The group and the user of the outbound agent (SIM-AG-2): a static user of its own, with a token of its own.
AGENT_GROUP = "cloudpilot-agent"
AGENT_USER = "cloudpilot-agent"
#: The chart of the agent: the ClusterRole of the agent is RENDERED from it, never written by hand.
DEFAULT_AGENT_CHART = Path(r"D:\Projetos\cloudpilot-cluster-agent\charts\cloudpilot-cluster-agent")

def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _pem_key(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption())


def _write(path: Path, data: bytes | str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.write_bytes(data.replace(b"\r\n", b"\n"))
    path.chmod(mode)


def sans(cluster: str) -> list[str]:
    """DNS/IP names of the apiserver certificate: in-pod (127.0.0.1/localhost) and the pod network alias."""
    return ["localhost", "127.0.0.1", f"k8s-{cluster}", f"k8s-{cluster}.synthetic-clouds.test",
            "kubernetes", "kubernetes.default", "kubernetes.default.svc", "kubernetes.default.svc.cluster.local"]


def make_ca(cluster: str) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _key()
    return key, _issue_ca(cluster, key)


def _issue_ca(cluster: str, key: rsa.RSAPrivateKey) -> x509.Certificate:
    """The CA of the cluster: the SubjectKeyIdentifier is NOT optional.

    The OpenSSL 3.x of the image of the agent (the one that reads the cluster) verifies the chain in the
    strict mode: a CA without the SubjectKeyIdentifier is refused with "Missing Authority Key
    Identifier" (measured on 2026-12-20, in the HML: the agent could not open the connection to the
    apiserver). The CA of the lab (kwokctl) carries it, and the CA of the HML did not.
    """
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"kwok-{cluster}-hml-ca")])
    now = dt.datetime.now(dt.UTC)
    return (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )


def _issue_admin(cluster: str, key: rsa.RSAPrivateKey, ca_key: rsa.RSAPrivateKey, ca: x509.Certificate) -> x509.Certificate:
    """The certificate of the admin of the cluster (it is also the serving certificate of the apiserver).

    It carries the AuthorityKeyIdentifier of the CA: the strict verification of the OpenSSL 3.x requires it
    too (the leaf points at the key of the CA).
    """
    names = sans(cluster)
    general: list[x509.GeneralName] = []
    for n in names:
        try:
            general.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            general.append(x509.DNSName(n))
    now = dt.datetime.now(dt.UTC)
    subject = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "system:masters"),
                         x509.NameAttribute(NameOID.COMMON_NAME, "kubernetes-admin")])
    return (
        x509.CertificateBuilder().subject_name(subject).issuer_name(ca.subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=DAYS))
        .add_extension(x509.SubjectAlternativeName(general), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )


def make_admin(cluster: str, ca_key: rsa.RSAPrivateKey, ca: x509.Certificate) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _key()
    return key, _issue_admin(cluster, key, ca_key, ca)


def _kubeconfig(cluster: str, ca_pem: bytes, user: dict[str, str], tls_server_name: str | None = None) -> str:
    ca_b64 = base64.b64encode(ca_pem).decode()
    extra = f", tls-server-name: {tls_server_name}" if tls_server_name else ""
    user_yaml = ", ".join(f"{k}: {v}" for k, v in user.items())
    return (
        "apiVersion: v1\nkind: Config\n"
        f"clusters:\n- name: kwok-{cluster}\n  cluster: {{server: 'https://127.0.0.1:6443', certificate-authority-data: {ca_b64}{extra}}}\n"
        f"users:\n- name: sim\n  user: {{{user_yaml}}}\n"
        f"contexts:\n- name: kwok-{cluster}\n  context: {{cluster: kwok-{cluster}, user: sim}}\ncurrent-context: kwok-{cluster}\n"
    )


def _has_ski(cert: x509.Certificate) -> bool:
    """Whether the certificate carries the SubjectKeyIdentifier (the OpenSSL 3.x in strict mode wants it).
    """
    return any(ext.oid == x509.ExtensionOID.SUBJECT_KEY_IDENTIFIER for ext in cert.extensions)


def generate_cluster(out: Path, cluster: str, force: bool) -> None:
    base = out / cluster
    if (base / "pki" / "ca.crt").is_file() and not force:
        # A CA without the SubjectKeyIdentifier is refused by the OpenSSL 3.x of the image of the agent
        # ("Missing Authority Key Identifier", measured on 2026-12-20 in the HML). The certificate is
        # re-issued with the SAME key: the identities, the tokens and the kubeconfigs do not move.
        ca_path = base / "pki" / "ca.crt"
        try:
            current = x509.load_pem_x509_certificate(ca_path.read_bytes())
        except ValueError:
            current = None
        if current is not None and _has_ski(current):
            print(f"keep   {cluster} (exists; --force to regenerate)")
            return
        key_path = base / "ca.key"
        if not key_path.is_file():
            print(f"keep   {cluster} (exists without the SubjectKeyIdentifier and the key is gone: --force to regenerate)")
            return
        ca_key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        ca = _issue_ca(cluster, ca_key)
        _write(ca_path, ca.public_bytes(serialization.Encoding.PEM), 0o644)
        admin_key_path = base / "pki" / "admin.key"
        if admin_key_path.is_file():
            admin_key = serialization.load_pem_private_key(admin_key_path.read_bytes(), password=None)
            admin = _issue_admin(cluster, admin_key, ca_key, ca)
            _write(base / "pki" / "admin.crt", admin.public_bytes(serialization.Encoding.PEM), 0o644)
        print(f"reissued {cluster} (the CA now carries the SubjectKeyIdentifier; the key and the tokens are the same)")
        return
    ca_key, ca = make_ca(cluster)
    admin_key, admin = make_admin(cluster, ca_key, ca)
    ca_pem = ca.public_bytes(serialization.Encoding.PEM)
    _write(base / "ca.key", _pem_key(ca_key))
    _write(base / "pki" / "ca.crt", ca_pem, 0o644)
    _write(base / "pki" / "admin.crt", admin.public_bytes(serialization.Encoding.PEM), 0o644)
    _write(base / "pki" / "admin.key", _pem_key(admin_key))
    seed_token = secrets.token_hex(32)
    cp_token = secrets.token_hex(32)
    _write(base / "token", seed_token)
    # World-readable on purpose (inside the mode-700 config dir): aws-sim/azure-sim run as a non-owner uid and read it.
    # It is the least-privilege identity (ClusterRole cloudpilot-hml), not the seed token.
    _write(base / "cloudpilot-token", cp_token, 0o644)
    # token,user,uid,"group": --token-auth-file. The seed identity is system:masters (seeder + Karpenter, inside HML);
    # CloudPilot gets the cloudpilot-hml group, bound to a least-privilege ClusterRole by the seeder (--harness).
    _write(base / "tokens.csv", f'{seed_token},sim-seed,sim-seed,"system:masters"\n{cp_token},cloudpilot,cloudpilot,"{CLOUDPILOT_GROUP}"\n')
    _write(base / "kubeconfig", _kubeconfig(cluster, ca_pem, {
        "client-certificate": "/etc/kubernetes/pki/admin.crt", "client-key": "/etc/kubernetes/pki/admin.key"}), 0o644)
    # Karpenter's image runs as a non-root user that is not the file owner: the kubeconfig is world-readable, the
    # directory it lives in (~/.config/cloudpilot-hml, mode 700) is what keeps other host users out.
    _write(base / "kubeconfig-karpenter", _kubeconfig(cluster, ca_pem, {"token": seed_token}, "localhost"), 0o644)
    print(f"create {cluster}")


def ensure_agent_identity(out: Path, cluster: str) -> None:
    """The static user of the outbound agent: a token of its own, in the group cloudpilot-agent.

    The token is written once (0600) and never rotated: the agent of the cluster would lose the access
    in the middle of a cycle. The line of the token-auth file of the apiserver is added once too.
    """
    path = out / "agent" / f"{cluster}.token"
    if path.is_file():
        token = path.read_text(encoding="utf-8").strip()
    else:
        token = secrets.token_hex(32)
        _write(path, token, 0o600)
    csv = out / cluster / "tokens.csv"
    line = f'{token},{AGENT_USER},{AGENT_USER},"{AGENT_GROUP}"'
    if csv.is_file():
        text = csv.read_text(encoding="utf-8")
        if f",{AGENT_USER}," not in text:
            _write(csv, text.rstrip("\n") + "\n" + line + "\n")
    else:
        _write(csv, line + "\n")


def render_agent_rbac(out: Path, cluster: str, chart: Path | None) -> None:
    """The RBAC of the agent: the ClusterRole RENDERED from its chart, and the binding of its group.

    The chart binds a ServiceAccount; the agent of the HML authenticates with a static token, so the
    GROUP of the user takes the place of the ServiceAccount in the binding. Nothing is printed but the
    file names, and the secret of the token never leaves the token file.
    """
    if chart is None or not chart.is_dir():
        print(f"agent rbac {cluster}: NAO EXECUTADO (the chart of the agent is not found: {chart})")
        return
    helm = shutil.which("helm")
    if helm is None:
        print(f"agent rbac {cluster}: NAO EXECUTADO (helm is not installed)")
        return
    # helm renders the WHOLE chart before it filters the output, so the values the chart requires are
    # given: the ClusterRole does not read any of them (the render of the deployment is never used).
    done = subprocess.run(  # noqa: S603 - fixed argv
        [
            helm, "template", "cloudpilot-cluster-agent", str(chart),
            "-s", "templates/clusterrole.yaml",
            "--set", "image.digest=sha256:" + "0" * 64,
            "--set", "cluster.id=simulator-hml",
            "--set", "cloudpilot.url=https://agent-ingest.synthetic-clouds.test",
            "--set", "credential.existingSecret=cloudpilot-agent-credential",
        ],
        capture_output=True, text=True, check=False,
    )
    if done.returncode != 0:
        print(f"agent rbac {cluster}: NAO EXECUTADO (helm template failed: {done.stderr.strip()[:200]})")
        return
    role = done.stdout
    found = re.search(r"^metadata:\n  name: (.+)$", role, re.M)
    role_name = found.group(1).strip() if found else "cloudpilot-cluster-agent"
    binding = (
        "apiVersion: rbac.authorization.k8s.io/v1\n"
        "kind: ClusterRoleBinding\n"
        "metadata:\n"
        f"  name: {AGENT_GROUP}\n"
        "roleRef:\n"
        "  apiGroup: rbac.authorization.k8s.io\n"
        "  kind: ClusterRole\n"
        f"  name: {role_name}\n"
        "subjects:\n"
        "  - apiGroup: rbac.authorization.k8s.io\n"
        "    kind: Group\n"
        f"    name: {AGENT_GROUP}\n"
    )
    _write(out / "agent" / f"{cluster}.role.yaml", role)
    _write(out / "agent" / f"{cluster}.binding.yaml", binding)
    print(f"agent rbac {cluster}: role {role_name} + binding of the group {AGENT_GROUP}")


def write_front(out: Path) -> None:
    lines = ["# Generated by gen_k8s_pki.py. Holds the CloudPilot token of each kwok cluster: never versioned."]
    for cluster in CLUSTERS:
        token = (out / cluster / "cloudpilot-token").read_text(encoding="utf-8").strip()
        lines.append(f'map "" $kwok_{cluster}_token {{ default "{token}"; }}')
        _write(out / "front" / f"kwok-ca-{cluster}.crt", (out / cluster / "pki" / "ca.crt").read_bytes(), 0o644)
    _write(out / "front" / "front-token.conf", "\n".join(lines) + "\n", 0o644)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out", type=Path)
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--agent-chart",
        type=Path,
        default=DEFAULT_AGENT_CHART,
        help="the chart of the CloudPilot outbound agent: its ClusterRole is rendered from here",
    )
    parser.add_argument(
        "--no-agent-rbac",
        action="store_true",
        help="do not render the RBAC of the agent (helm is not installed, for instance)",
    )
    parser.add_argument(
        "--agent-rbac-only",
        action="store_true",
        help=("render ONLY the RBAC of the agent: the identity of the static user is created on the host "
               "(the clusters live there), and this mode needs neither the PKI nor the cryptography package"),
    )
    args = parser.parse_args()
    if args.agent_rbac_only:
        for cluster in CLUSTERS:
            render_agent_rbac(args.out, cluster, args.agent_chart)
        print(f"wrote the RBAC of the agent in {args.out}")
        return 0
    if x509 is None:
        raise SystemExit("the cryptography package is required to generate the PKI of the clusters")
    for cluster in CLUSTERS:
        generate_cluster(args.out, cluster, args.force)
        ensure_agent_identity(args.out, cluster)
    if not args.no_agent_rbac:
        for cluster in CLUSTERS:
            render_agent_rbac(args.out, cluster, args.agent_chart)
    write_front(args.out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
