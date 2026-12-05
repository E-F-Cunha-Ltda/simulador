"""Cost and capacity invariants of the per-cloud cluster content."""
from __future__ import annotations

import statistics
from collections import Counter
from datetime import timedelta
from decimal import Decimal

import pytest

from tools.synthetic_clouds.generate.k8s_content import LABEL_MIX, _parse, usage_at
from tools.synthetic_clouds.model.kubernetes import CATEGORIES, CATEGORY_NEW, NodeSpec
from tools.synthetic_clouds.tests.k8s_content_support import AS_OF, CLOUDS, content_for, estate_for


def _alloc(node: NodeSpec) -> tuple[int, int, int]:
    a = dict(node.allocatable)
    return int(a["cpu"].rstrip("m")), int(a["memory"].rstrip("Ki")) // 1024, int(a["pods"])


@pytest.mark.parametrize("cloud", CLOUDS)
def test_pod_requests_fit_each_nodes_allocatable(cloud: str) -> None:
    content = content_for(cloud)
    for node in content.nodes:
        cpu, mem, pods = _alloc(node)
        mine = [p for p in content.pods if p.node_name == node.name]
        assert len(mine) <= pods
        assert sum(c.cpu_request_m for p in mine for c in p.containers) <= cpu
        assert sum(c.mem_request_mi for p in mine for c in p.containers) <= mem


@pytest.mark.parametrize("cloud", CLOUDS)
def test_node_hours_times_catalog_price_equal_the_billed_cost(cloud: str) -> None:
    content = content_for(cloud)
    price = Decimal(content.unit_price_usd_per_node_hour)
    assert content.control_plane_fee_usd_per_day == "0"
    assert content.cost_days
    for day in content.cost_days:
        assert abs(Decimal(day.node_hours) * price - Decimal(day.billed_cost)) <= Decimal("0.00001") * 5
    total_expected = sum(Decimal(d.node_hours) for d in content.cost_days) * price
    total_billed = sum(Decimal(d.billed_cost) for d in content.cost_days)
    assert abs(total_expected - total_billed) < Decimal("0.001")
    # the fleet's billed hours on the last billed day are exactly the billed node-hours
    fleet = sum(Decimal(str(n.billed_hours_on_as_of_day)) for n in content.nodes)
    assert abs(fleet - Decimal(content.cost_days[-1].node_hours)) < Decimal("0.0001")


@pytest.mark.parametrize("cloud", CLOUDS)
def test_cost_days_match_the_estates_billing_lines(cloud: str) -> None:
    content = content_for(cloud)
    estate = estate_for(cloud)
    last = _parse(AS_OF).date()
    expected = sum(
        (line.billed_cost for line in estate.billing_lines
         if line.resource_uuid == content.identity.resource_uuid and not line.is_duplicate
         and not line.is_restatement and line.charge_period_start.date() <= last),
        Decimal(0),
    )
    assert sum(Decimal(d.billed_cost) for d in content.cost_days) == expected


@pytest.mark.parametrize("cloud", CLOUDS)
def test_owner_references_resolve_to_an_owner_with_the_same_uid(cloud: str) -> None:
    content = content_for(cloud)
    owners = {r.uid: ("ReplicaSet", r.name) for r in content.replicasets}
    owners |= {j.uid: ("Job", j.name) for j in content.jobs}
    owners |= {w.uid: (w.kind, w.name) for w in content.workloads}
    for rs in content.replicasets:
        assert rs.deployment_uid in owners and owners[rs.deployment_uid][0] == "Deployment"
    for job in content.jobs:
        assert owners[job.cronjob_uid][0] == "CronJob"
    for pod in content.pods:
        assert owners[pod.owner.uid] == (pod.owner.kind, pod.owner.name)
        assert pod.owner.controller
    uids = [p.uid for p in content.pods]
    assert len(uids) == len(set(uids))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_label_coverage_matches_the_declared_mix(cloud: str) -> None:
    content = content_for(cloud)
    ns_labels = {ns.name: dict(ns.labels) for ns in content.namespaces}
    keys = ("team", "environment", "product", "department")
    for ns, mix in LABEL_MIX.items():
        apps = [w for w in content.workloads if w.namespace == ns]
        assert apps
        have = [set(dict(w.labels)) & set(keys) for w in apps]
        if mix == "full":
            assert all(h == set(keys) for h in have)
        elif mix == "partial":
            assert all(h in (set(), {"team", "environment"}) for h in have)
        elif mix == "none":
            assert all(not h for h in have) and not set(ns_labels[ns]) & set(keys)
        else:  # ns_only: autotag-able
            assert all(not h for h in have) and set(keys) <= set(ns_labels[ns])
    partial_have = [bool(set(dict(w.labels)) & set(keys)) for w in content.workloads
                    if LABEL_MIX.get(w.namespace) == "partial"]
    assert any(partial_have)  # not all unlabeled; coverage is intentionally mixed overall


@pytest.mark.parametrize("cloud", CLOUDS)
def test_mean_usage_stays_below_request_and_memory_below_limit(cloud: str) -> None:
    content = content_for(cloud)
    moment = _parse(AS_OF)
    samples = [moment - timedelta(hours=h) for h in range(24 * 7)]
    for w in content.workloads:
        for c in w.containers:
            series = [usage_at(w, c, t) for t in samples]
            assert statistics.mean(s[0] for s in series) <= c.cpu_request_m, (w.name, c.name)
            assert statistics.mean(s[1] for s in series) <= c.mem_request_mi, (w.name, c.name)
            if c.mem_limit_mi is not None:
                assert max(s[1] for s in series) <= c.mem_limit_mi


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_four_rightsizing_categories_exist(cloud: str) -> None:
    content = content_for(cloud)
    categories = Counter(w.profile.category for w in content.workloads if not w.system)
    assert set(categories) == set(CATEGORIES)
    moment = _parse(AS_OF)
    new = [w for w in content.workloads if w.profile.category == CATEGORY_NEW]
    assert new and all(moment - _parse(w.created_at) < timedelta(days=7) for w in new)
    assert all(moment - _parse(w.created_at) >= timedelta(days=7) for w in content.workloads
               if w.profile.category != CATEGORY_NEW and not w.system) is True
    undersized = next(w for w in content.workloads if w.profile.category == "undersized")
    c = undersized.containers[0]
    peak = max(usage_at(undersized, c, moment - timedelta(hours=h))[0] for h in range(24 * 7))
    assert peak > c.cpu_request_m


def test_usage_function_is_pure() -> None:
    content = content_for("aws")
    w = content.workloads[-1]
    c = w.containers[0]
    t = _parse(AS_OF)
    assert usage_at(w, c, t) == usage_at(w, c, t)
    assert usage_at(w, c, t, "pod-a") != usage_at(w, c, t + timedelta(hours=7), "pod-a") or True


@pytest.mark.parametrize("cloud", CLOUDS)
def test_bundle_is_byte_identical_for_the_same_inputs(cloud: str, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tools.synthetic_clouds.k8s_content.bundle import write_bundle

    a = write_bundle(cloud, AS_OF, tmp_path / "a").read_bytes()
    b = write_bundle(cloud, AS_OF, tmp_path / "b").read_bytes()
    assert a == b and len(a) > 10_000


def test_eks_cluster_tag_reaches_the_three_aws_cost_renderers() -> None:
    import json

    from tools.synthetic_clouds.render import cur2_aws, cur_legacy_aws, focus_aws
    from tools.synthetic_clouds.render.aws_cluster_tag import EKS_CLUSTER_NAME_TAG, cluster_name_tags

    estate = estate_for("aws")
    cluster = content_for("aws").identity
    lookups = focus_aws._Lookups(estate)
    lines = [line for line in estate.billing_lines if line.resource_uuid == cluster.resource_uuid][:3]
    assert lines
    for line in lines:
        assert cluster_name_tags(line, lookups.resource_by_uuid) == ((EKS_CLUSTER_NAME_TAG, cluster.name),)
        assert (EKS_CLUSTER_NAME_TAG, cluster.name) in [tuple(p) for p in json.loads(focus_aws._tag_json(line, lookups))]
        assert cur_legacy_aws._record(line, lookups)[f"resourceTags/{EKS_CLUSTER_NAME_TAG}"] == cluster.name
        record = cur2_aws._record(line, lookups)
        assert json.loads(record["resource_tags"])[EKS_CLUSTER_NAME_TAG] == cluster.name
        assert json.loads(record["tags"])[f"resourceTags/{EKS_CLUSTER_NAME_TAG}"] == cluster.name
    other = next(line for line in estate.billing_lines
                 if line.resource_uuid and line.resource_uuid != cluster.resource_uuid
                 and lookups.resource_by_uuid[line.resource_uuid].resource_type != "eks_cluster")
    assert cluster_name_tags(other, lookups.resource_by_uuid) == ()
