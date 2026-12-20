"""Ensure the HML front leaf names every alias sim-front routes (local, run by gen-tls.ps1).

The routing table and the certificate are one contract (as in ensure-cloudpilot.ps1): the
SAN list is ``gen_cloud_front_tls.DEFAULT_DNS_NAMES`` plus the ``NetworkAlias=`` lines of
``quadlet/sim-front.container`` -- e.g. ``opencost.synthetic-clouds.test``, which the
generator defaults do not carry. Re-signs with the same CA only when a name is missing.

Usage: front_leaf.py <tls-dir>
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "emulators" / "azure-sim" / "scripts"))

import gen_cloud_front_tls as generator  # noqa: E402
from cryptography import x509  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1])
    # sim-front and sim-k8s-front (the three apiserver hostnames) share the leaf: the routing table and the
    # certificate are one contract. The front of the ingest of the agent (SIM-AG-2) is a unit of its own and
    # serves ONE hostname: the leaf has to name it, or the agent refuses the certificate of the product.
    aliases = tuple(
        line.split("=", 1)[1].strip()
        for name in ("sim-front.container", "sim-k8s-front.container", "sim-agent-ingest.container")
        if (HERE.parent / "quadlet" / name).is_file()
        for line in (HERE.parent / "quadlet" / name).read_text(encoding="utf-8").splitlines()
        if line.startswith("NetworkAlias=")
    )
    names = tuple(dict.fromkeys(tuple(generator.DEFAULT_DNS_NAMES) + aliases))
    leaf = out / "server-clouds.crt"
    present: list[str] = []
    if leaf.is_file():
        san = x509.load_pem_x509_certificate(leaf.read_bytes()).extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        )
        present = list(san.value.get_values_for_type(x509.DNSName))
    missing = [name for name in names if name not in present]
    if missing:
        generator.generate(out, days=3650, dns_names=names)
    print(f"front leaf: {len(names)} names; re-signed for: {', '.join(missing) or 'nothing'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
