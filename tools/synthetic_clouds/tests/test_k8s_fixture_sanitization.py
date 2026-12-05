"""Every committed k8s fixture and CRD is free of real identifiers (account ids, keys, tokens, emails, private
IPs of real resources) and the set stays small. Patterns: ``k8s_content/fixtures/build_fixtures.FORBIDDEN``."""
from __future__ import annotations

from pathlib import Path

import pytest

from tools.synthetic_clouds.k8s_content.fixtures.build_fixtures import FORBIDDEN, findings

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "tools" / "synthetic_clouds" / "k8s_content" / "fixtures"
CRDS = REPO / "deploy" / "k8s-kwok" / "crds"
FILES = sorted(FIXTURES.glob("*/*.json")) + sorted(CRDS.glob("*/*.json"))
MAX_FIXTURE_BYTES = 64 * 1024  # system fixtures, all clouds
MAX_CRD_BYTES = 600 * 1024


def test_the_fixture_set_is_not_empty() -> None:
    assert {p.parent.name for p in FIXTURES.glob("*/system.json")} == {"aws", "azure", "gcp"}
    assert len(list(CRDS.glob("*/*.json"))) >= 12


@pytest.mark.parametrize("path", FILES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_k8s_fixture_has_no_real_identifier(path: Path) -> None:
    assert findings(path.read_text(encoding="utf-8")) == []


def test_k8s_fixture_size_is_capped() -> None:
    assert sum(p.stat().st_size for p in FIXTURES.glob("*/*.json")) <= MAX_FIXTURE_BYTES
    assert sum(p.stat().st_size for p in CRDS.glob("*/*.json")) <= MAX_CRD_BYTES


@pytest.mark.parametrize("sample", [
    "arn:aws:iam::911368690069:role/x", "AKIAABCDEFGHIJKLMNOP", "eyJhbGciOiJSUzI1NiIs.eyJzdWIiOiJ4eHh4eCJ9",
    "owner@example.com", "10.77.17.43", "/subscriptions/61a34ffc-1111-2222-3333-444455556666/x",
])
def test_k8s_fixture_sanitizer_catches(sample: str) -> None:
    assert findings(sample), sample
    assert FORBIDDEN
