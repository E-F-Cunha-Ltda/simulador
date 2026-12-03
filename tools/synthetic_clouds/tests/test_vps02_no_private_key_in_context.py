"""No private key may reach any simulator image (simulador-vps02 mandatory condition).

``azure-sim``'s Containerfile does ``COPY emulators/azure-sim`` and the git-ignored ``tls/``
directory holds ``ca.key``/``server.key``: before the ignore files were fixed, the image
carried the CA private key. These tests model the build context + ``.dockerignore`` effect
(``deploy/vps02/bin/check_context_keys.py``) for every image and fail on any key.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[3]
CHECKER_PATH = REPO / "deploy" / "vps02" / "bin" / "check_context_keys.py"

# (Containerfile, build context) for every image built for the vps-02 deployment.
IMAGES = {
    "azure-sim": (REPO / "emulators/azure-sim/Containerfile", REPO),
    "aws-sim": (REPO / "emulators/aws-sim/Containerfile", REPO),
    "gcp-sim": (REPO / "emulators/gcp-sim/Dockerfile", REPO),
    "k8s-sim": (REPO / "emulators/k8s-sim/Containerfile", REPO / "emulators/k8s-sim"),
    "generator": (REPO / "deploy/vps02/Containerfile.generator", REPO),
}

PEM_KEY = "-----BEGIN " + "PRIVATE KEY-----\nMIIB\n-----END " + "PRIVATE KEY-----\n"


def _load_checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_context_keys", CHECKER_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = _load_checker()


@pytest.mark.parametrize("image", sorted(IMAGES))
def test_no_private_key_can_reach_the_image(image: str) -> None:
    containerfile, context = IMAGES[image]
    assert containerfile.is_file(), containerfile
    assert checker.find_private_keys(containerfile, context) == []


def test_the_real_tls_directory_is_excluded_from_the_azure_context() -> None:
    """The directory the incident came from: whatever is in it locally must be ignored."""
    containerfile, context = IMAGES["azure-sim"]
    rules = checker.load_ignore(checker.ignore_file_for(containerfile, context))
    assert checker.is_ignored("emulators/azure-sim/tls/ca.key", rules)
    assert checker.is_ignored("emulators/azure-sim/tls/server.key", rules)


def _context_with_key(tmp_path: Path, ignore: str | None) -> tuple[Path, Path]:
    (tmp_path / "app" / "tls").mkdir(parents=True)
    (tmp_path / "app" / "tls" / "ca.key").write_text(PEM_KEY, encoding="utf-8")
    (tmp_path / "app" / "code.py").write_text("x = 1\n", encoding="utf-8")
    containerfile = tmp_path / "Containerfile"
    containerfile.write_text("FROM scratch\nCOPY app /app\n", encoding="utf-8")
    if ignore is not None:
        (tmp_path / ".dockerignore").write_text(ignore, encoding="utf-8")
    return containerfile, tmp_path


def test_checker_fails_when_a_key_is_in_the_context(tmp_path: Path) -> None:
    containerfile, context = _context_with_key(tmp_path, ignore=None)
    findings = checker.find_private_keys(containerfile, context)
    assert any("app/tls/ca.key" in f for f in findings)


def test_checker_passes_once_dockerignore_excludes_tls(tmp_path: Path) -> None:
    containerfile, context = _context_with_key(tmp_path, ignore="**/tls\n")
    assert checker.find_private_keys(containerfile, context) == []


def test_checker_catches_a_key_under_an_innocent_name(tmp_path: Path) -> None:
    containerfile, context = _context_with_key(tmp_path, ignore="**/tls\n")
    (context / "app" / "notes.txt").write_text(PEM_KEY, encoding="utf-8")
    findings = checker.find_private_keys(containerfile, context)
    assert any("app/notes.txt" in f for f in findings)


def test_checker_ignores_certificates(tmp_path: Path) -> None:
    containerfile, context = _context_with_key(tmp_path, ignore="**/tls\n")
    (context / "app" / "ca.crt").write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8")
    assert checker.find_private_keys(containerfile, context) == []
