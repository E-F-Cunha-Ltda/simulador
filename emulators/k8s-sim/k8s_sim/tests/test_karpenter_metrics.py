"""Tests for the Karpenter metrics shim of the k8s-sim (FEAT-003).

CloudPilot reads ``.../services/karpenter:http-metrics/proxy/metrics`` and parses the text with
``addons/karpenter/prom_text.py::parse_prom_text`` (read-only at ``D:\\Projetos\\cloudpilot-deploy``). The parser below is a
COPY of that logic (same regexes, same tolerance): the k8s-sim never imports the consumer. The assertions pin what
``metrics_source.build_metrics`` needs: the families, the label keys and the unit spellings captured on the real
clusters (real-clusters-report.md section 4.4), and that the values are the ones the seeded objects carry (fixture).
"""
from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from k8s_sim.app import create_app
from k8s_sim.projections import karpenter_metrics

_SAMPLE_RE = re.compile(
    r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(?P<labels>.*)\})?\s+(?P<value>[^\s]+)(?:\s+(?P<timestamp>[0-9]+))?$")
_LABEL_RE = re.compile(r'(?P<key>[a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*"(?P<value>(?:[^"\\]|\\.)*)"')
READ_BY_CLOUDPILOT = (
    "karpenter_build_info", "karpenter_cluster_state_node_count", "karpenter_cluster_state_synced",
    "karpenter_nodepools_limit", "karpenter_nodepools_usage", "karpenter_nodepools_allowed_disruptions",
    "karpenter_nodepools_nodes_consuming_budgets", "karpenter_nodes_allocatable",
    "karpenter_nodes_current_lifetime_seconds", "karpenter_nodeclaims_disrupted_total",
    "karpenter_cloudprovider_errors_total")
AWS_ONLY = ("karpenter_cloudprovider_instance_type_offering_price_estimate",
            "karpenter_interruption_received_messages_total", "karpenter_interruption_deleted_messages_total")
AT = "2026-02-10T12:00:00Z"


def parse(text: str) -> dict[str, Any]:
    """A copy of ``parse_prom_text``: samples, TYPE and HELP lines, malformed count."""
    samples: list[tuple[str, dict[str, str], float]] = []
    types: dict[str, str] = {}
    helps: dict[str, str] = {}
    malformed = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            comment = line[1:].strip()
            if comment.startswith("HELP "):
                parts = comment[5:].split(None, 1)
                helps[parts[0]] = parts[1] if len(parts) > 1 else ""
            elif comment.startswith("TYPE "):
                parts = comment[5:].split()
                types[parts[0]] = parts[1]
            continue
        match = _SAMPLE_RE.match(line)
        if match is None:
            malformed += 1
            continue
        labels = {m.group("key"): m.group("value") for m in _LABEL_RE.finditer(match.group("labels") or "")}
        samples.append((match.group("name"), labels, float(match.group("value"))))
    return {"samples": samples, "types": types, "helps": helps, "malformed": malformed}


def series(parsed: dict[str, Any], name: str) -> list[tuple[dict[str, str], float]]:
    return [(labels, value) for n, labels, value in parsed["samples"] if n == name]


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def scrape(client: TestClient, cloud: str) -> dict[str, Any]:
    response = client.get(f"/karpenter/{cloud}/metrics", params={"time": AT})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    parsed = parse(response.text)
    assert parsed["malformed"] == 0
    return parsed


@pytest.mark.parametrize("cloud", ["aws", "gcp"])
def test_every_family_cloudpilot_reads_is_declared_and_typed(client: TestClient, cloud: str) -> None:
    parsed = scrape(client, cloud)
    for family in READ_BY_CLOUDPILOT:
        assert family in parsed["types"], family
        assert parsed["helps"][family]
    assert parsed["types"]["karpenter_nodeclaims_disrupted_total"] == "counter"
    assert parsed["types"]["karpenter_nodepools_usage"] == "gauge"


@pytest.mark.parametrize("cloud", ["aws", "gcp"])
def test_values_are_the_ones_of_the_seeded_objects(client: TestClient, cloud: str) -> None:
    fx = karpenter_metrics.load(cloud)
    parsed = scrape(client, cloud)
    [(labels, value)] = series(parsed, "karpenter_build_info")
    assert labels["version"] == fx["build_info"]["version"] and value == 1
    assert series(parsed, "karpenter_cluster_state_node_count") == [({}, float(len(fx["nodes"])))]
    assert series(parsed, "karpenter_cluster_state_synced") == [({}, 1.0)]
    for pool in fx["nodepools"]:
        usage = {lb["resource_type"]: v for lb, v in series(parsed, "karpenter_nodepools_usage") if lb["nodepool"] == pool["name"]}
        assert usage == {k: pytest.approx(v) for k, v in pool["usage"].items()}
        limit = {lb["resource_type"]: v for lb, v in series(parsed, "karpenter_nodepools_limit") if lb["nodepool"] == pool["name"]}
        assert limit == {k: pytest.approx(v) for k, v in pool["limits"].items()}
        # the metric counts what CloudPilot counts: distinct nodes of the pool by lifetime
        pool_nodes = {lb["node_name"] for lb, _ in series(parsed, "karpenter_nodes_current_lifetime_seconds") if lb["nodepool"] == pool["name"]}
        assert len(pool_nodes) == pool["nodes"]


@pytest.mark.parametrize("cloud", ["aws", "gcp"])
def test_usage_resource_types_use_underscores(client: TestClient, cloud: str) -> None:
    kinds = {lb["resource_type"] for lb, _ in series(scrape(client, cloud), "karpenter_nodepools_usage")}
    assert kinds == {"cpu", "memory", "ephemeral_storage", "pods", "nodes", "hugepages_1gi", "hugepages_2mi"}
    assert not any("-" in k for k in kinds)


@pytest.mark.parametrize("cloud", ["aws", "gcp"])
def test_nodes_label_keys_and_managed_semantics(client: TestClient, cloud: str) -> None:
    parsed = scrape(client, cloud)
    rows = series(parsed, "karpenter_nodes_allocatable")
    keys = {"node_name", "nodepool", "capacity_type", "instance_type", "zone", "managed", "resource_type"}
    assert rows and all(keys <= set(lb) for lb, _ in rows)
    by_node = {lb["node_name"]: lb for lb, _ in rows}
    managed_pool = [lb for lb in by_node.values() if lb["managed"] == "false"]
    assert managed_pool and all(lb["nodepool"] == "" and lb["capacity_type"] == "" for lb in managed_pool)
    karpenter = [lb for lb in by_node.values() if lb["managed"] == "true"]
    assert karpenter and all(lb["nodepool"] == "default" and lb["capacity_type"] == "on-demand" for lb in karpenter)
    cpu = {lb["node_name"]: v for lb, v in rows if lb["resource_type"] == "cpu"}
    assert all(0 < v < 64 for v in cpu.values())  # cores, not millicores (CloudPilot scales by 1000)
    lifetime = series(parsed, "karpenter_nodes_current_lifetime_seconds")
    assert len(lifetime) == len(by_node) and all(v > 0 for _, v in lifetime)


def test_lifetime_follows_the_evaluation_instant(client: TestClient) -> None:
    first = dict((lb["node_name"], v) for lb, v in series(scrape(client, "aws"), "karpenter_nodes_current_lifetime_seconds"))
    later = parse(client.get("/karpenter/aws/metrics", params={"time": "2026-02-10T13:00:00Z"}).text)
    for lb, v in series(later, "karpenter_nodes_current_lifetime_seconds"):
        assert v == pytest.approx(first[lb["node_name"]] + 3600)


def test_budget_reason_spelling_differs_per_cloud(client: TestClient) -> None:
    aws = {lb["reason"] for lb, _ in series(scrape(client, "aws"), "karpenter_nodepools_allowed_disruptions")}
    gcp = {lb["reason"] for lb, _ in series(scrape(client, "gcp"), "karpenter_nodepools_allowed_disruptions")}
    assert aws == {"empty", "underutilized"}
    assert gcp == {"Underutilized"}


def test_counters_without_an_observed_event_have_no_sample(client: TestClient) -> None:
    parsed = scrape(client, "aws")
    assert series(parsed, "karpenter_nodeclaims_disrupted_total") == []
    assert series(parsed, "karpenter_cloudprovider_errors_total") == []


def test_eks_synthetic_families_are_marked_and_documented(client: TestClient) -> None:
    parsed = scrape(client, "aws")
    marked = {lb["family"] for lb, _ in series(parsed, "simulador_synthetic_series")}
    assert marked == set(AWS_ONLY) == set(karpenter_metrics.SYNTHETIC_FAMILIES)
    for family in AWS_ONLY:
        assert parsed["helps"][family].endswith("(synthetic: simulador)")
        assert parsed["types"][family] in {"gauge", "counter"}
    prices = series(parsed, "karpenter_cloudprovider_instance_type_offering_price_estimate")
    assert prices and all(set(lb) == {"capacity_type", "instance_type", "zone"} and v > 0 for lb, v in prices)
    assert {lb["message_type"] for lb, _ in series(parsed, "karpenter_interruption_received_messages_total")} == {"no_op", "instance_terminated"}


def test_gke_has_neither_synthetic_nor_aws_only_family(client: TestClient) -> None:
    parsed = scrape(client, "gcp")
    for family in AWS_ONLY:
        assert family not in parsed["types"] and series(parsed, family) == []
    assert series(parsed, "simulador_synthetic_series") == []
    assert all(not h.endswith("(synthetic: simulador)") for h in parsed["helps"].values())


def test_aks_has_no_route(client: TestClient) -> None:
    response = client.get("/karpenter/azure/metrics")
    assert response.status_code == 404 and "not found" in response.text


def test_metrics_path_needs_the_cloud_of_the_instance(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("K8S_SIM_KARPENTER_CLOUD", raising=False)
    assert client.get("/metrics").status_code == 404
    monkeypatch.setenv("K8S_SIM_KARPENTER_CLOUD", "gcp")
    assert client.get("/metrics", params={"time": AT}).text == client.get("/karpenter/gcp/metrics", params={"time": AT}).text
    monkeypatch.setenv("K8S_SIM_KARPENTER_CLOUD", "azure")
    assert client.get("/metrics").status_code == 404


def test_invalid_time_is_a_400(client: TestClient) -> None:
    assert client.get("/karpenter/aws/metrics", params={"time": "yesterday"}).status_code == 400


def test_lab_scrape_of_the_real_controller_is_appended(monkeypatch: pytest.MonkeyPatch) -> None:
    lab = [
        "# HELP karpenter_build_info dup", "# TYPE karpenter_build_info gauge",
        'karpenter_build_info{version="1.15.1"} 1',
        "# HELP karpenter_nodeclaims_created_total Number of nodeclaims created in total by Karpenter.",
        "# TYPE karpenter_nodeclaims_created_total counter",
        'karpenter_nodeclaims_created_total{nodepool="kwok-lab",reason="provisioned"} 2',
        'karpenter_nodeclaims_disrupted_total{capacity_type="on-demand",consolidation_policy="when_empty_or_underutilized",'
        'nodepool="kwok-lab",reason="empty",termination_mode="graceful"} 1',
        'karpenter_nodes_current_lifetime_seconds{node_name="kwok-lab-aaaaa",nodepool="kwok-lab"} 12',
        'karpenter_nodes_current_lifetime_seconds{node_name="kwok-lab-bbbbb",nodepool="kwok-lab"} 11',
        'karpenter_nodepools_usage{nodepool="default",resource_type="cpu"} 99',
    ]
    monkeypatch.setattr(karpenter_metrics, "_scrape_lab", lambda url: lab)
    parsed = parse(karpenter_metrics.render("aws", at=datetime(2026, 2, 10, 12, tzinfo=UTC), scrape_url="http://lab"))
    assert parsed["malformed"] == 0
    [(_, count)] = series(parsed, "karpenter_cluster_state_node_count")
    assert count == len(karpenter_metrics.load("aws")["nodes"]) + 2
    assert series(parsed, "karpenter_nodeclaims_disrupted_total")[0][0]["reason"] == "empty"
    assert series(parsed, "karpenter_nodeclaims_created_total")
    assert len(series(parsed, "karpenter_build_info")) == 1  # the fidelity one only
    assert all(v != 99 for _, v in series(parsed, "karpenter_nodepools_usage"))  # other pools are not copied
    assert "karpenter_nodeclaims_created_total" in parsed["types"]


def test_number_text_is_valid_prometheus() -> None:
    for value in (0, 1, 1.93, 4021104640.0, 8.330534912e9, 17179869184.0, 406.683655524):
        text = karpenter_metrics._fmt(value)
        assert math.isclose(float(text), value, rel_tol=1e-8), text
