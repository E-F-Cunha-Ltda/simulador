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
import secrets
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CLUSTERS = ("eks", "aks", "gke")
CLOUDPILOT_GROUP = "cloudpilot-hml"  # tools.synthetic_clouds.k8s_seed.harness.CLOUDPILOT_GROUP (a test pins both)
DAYS = 3650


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
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"kwok-{cluster}-hml-ca")])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .sign(key, hashes.SHA256()))
    return key, cert


def make_admin(cluster: str, ca_key: rsa.RSAPrivateKey, ca: x509.Certificate) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _key()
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
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(ca.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=DAYS))
            .add_extension(x509.SubjectAlternativeName(general), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return key, cert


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


def generate_cluster(out: Path, cluster: str, force: bool) -> None:
    base = out / cluster
    if (base / "pki" / "ca.crt").is_file() and not force:
        print(f"keep   {cluster} (exists; --force to regenerate)")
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
    args = parser.parse_args()
    for cluster in CLUSTERS:
        generate_cluster(args.out, cluster, args.force)
    write_front(args.out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
