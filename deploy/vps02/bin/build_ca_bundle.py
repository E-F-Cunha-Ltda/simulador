"""Write /out/ca-bundle.pem = certifi roots + the HML CA certificate (public part only).

Runs once on vps-02 inside the CloudPilot backend image (which ships certifi), mounting the
public ``ca.crt`` read-only at /tls and the output directory at /out.
"""

from __future__ import annotations

from pathlib import Path

import certifi

roots = Path(certifi.where()).read_text(encoding="utf-8")
ca = Path("/tls/ca.crt").read_text(encoding="utf-8")
if "PRIVATE KEY" in ca:
    raise SystemExit("/tls/ca.crt carries a private key; refusing to build the bundle")
Path("/out/ca-bundle.pem").write_text(roots.rstrip("\n") + "\n" + ca, encoding="utf-8")
print("ca-bundle.pem written")
