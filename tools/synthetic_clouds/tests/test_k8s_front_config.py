"""The TLS front of the kwok apiservers (FEAT-004): the config names the three hostname families, keeps every secret
out of the versioned files and does not change how the existing front starts."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONF = ROOT / "deploy" / "synthetic-clouds" / "tls-front" / "k8s-apiservers.conf"
OVERLAY = ROOT / "deploy" / "synthetic-clouds" / "compose.tls-front.k8s.yaml"
BASE_CONF = ROOT / "deploy" / "synthetic-clouds" / "tls-front" / "nginx.conf"


def test_the_three_hostname_families_route_to_their_own_apiserver() -> None:
    text = CONF.read_text(encoding="utf-8")
    blocks = re.findall(r"server_name\s+(.+?);.*?set \$kwok_upstream (\S+);.*?proxy_ssl_trusted_certificate (\S+);.*?Bearer \$(\w+)\"", text, re.S)
    assert [(b[1], b[2], b[3]) for b in blocks] == [
        ("https://kwok-kwok-eks-kube-apiserver:6443", "/etc/nginx/k8s/kwok-ca-eks.crt", "kwok_eks_token"),
        ("https://kwok-kwok-aks-kube-apiserver:6443", "/etc/nginx/k8s/kwok-ca-aks.crt", "kwok_aks_token"),
        ("https://kwok-kwok-gke-kube-apiserver:6443", "/etc/nginx/k8s/kwok-ca-gke.crt", "kwok_gke_token"),
    ]
    names = [b[0].strip('"') for b in blocks]
    assert "eks\\.amazonaws\\.com" in names[0] and "azmk8s\\.io" in names[1] and "container\\.googleapis\\.com" in names[2]


def test_the_upstream_certificate_is_always_verified() -> None:
    text = CONF.read_text(encoding="utf-8")
    assert text.count("proxy_ssl_verify on;") == 3
    assert "proxy_ssl_verify off" not in text


def test_no_token_or_key_is_versioned_in_the_front_files() -> None:
    for path in (CONF, OVERLAY):
        text = path.read_text(encoding="utf-8")
        assert "BEGIN" not in text, path
        assert not re.search(r"Bearer [A-Za-z0-9._-]{16,}", text), path
        assert 'default "' not in text, path  # the token maps live in the git-ignored state directory


def test_the_overlay_publishes_no_port_and_the_base_front_is_untouched() -> None:
    overlay = OVERLAY.read_text(encoding="utf-8")
    assert "ports:" not in overlay
    assert ".state/front:/etc/nginx/k8s:ro" in overlay
    # the base config never includes the optional state: the front starts without any kwok cluster
    assert "/etc/nginx/k8s" not in BASE_CONF.read_text(encoding="utf-8")
