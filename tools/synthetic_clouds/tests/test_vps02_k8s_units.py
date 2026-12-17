"""Static contract of the Kubernetes simulator units of vps-02 (FEAT-005).

The units are the OUTPUT of ``deploy/vps02/scripts/gen-k8s-units.ps1``; the policy every container must obey (memory,
OOM score, network, digest pins, aliases, secrets) is enforced for these units by ``test_vps02_units.py``, which globs
``quadlet/*.container``. This file adds what is specific to the kwok pods.
"""
from __future__ import annotations

import importlib.util
import ipaddress
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
VPS02 = ROOT / "deploy" / "vps02"
QUADLET = VPS02 / "quadlet"
CLOUDS = ("eks", "aks", "gke")
COMPONENTS = ("etcd", "apiserver", "kcm", "scheduler", "kwok", "metrics-server", "karpenter")
#: Decision D3 of the plan: the controllers kube-controller-manager runs. No HPA, nodelifecycle, podgc, garbage-collector.
D3_CONTROLLERS = "deployment,replicaset,statefulset,daemonset,job,cronjob,endpointslice,endpoint,namespace,serviceaccount,disruption"
K8S_BUDGET_MIB = 4800  # the Kubernetes part of the vps-02 budget (README, "Memory sizing": 4800 MiB since the 2026-12 recalibration)


def _lines(path: Path) -> list[str]:
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def _values(path: Path, key: str) -> list[str]:
    return [ln.split("=", 1)[1] for ln in _lines(path) if ln.startswith(key + "=")]


def _k8s_units() -> list[Path]:
    return sorted(p for p in QUADLET.iterdir() if p.name.startswith(("k8s-", "sim-k8s-")))


def test_committed_units_equal_the_generator_output() -> None:
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        pytest.skip("pwsh is not installed")
    done = subprocess.run(  # noqa: S603 - fixed argv
        [pwsh, "-NoProfile", "-File", str(VPS02 / "scripts" / "gen-k8s-units.ps1"), "-Check"],
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("cloud", CLOUDS)
def test_every_pod_has_its_components_and_a_static_address(cloud: str) -> None:
    pod = QUADLET / f"k8s-{cloud}.pod"
    assert _values(pod, "Network") == ["hml.network"]
    assert _values(pod, "PublishPort") == []
    address = ipaddress.ip_address(_values(pod, "IP")[0])
    assert address in ipaddress.ip_network("10.90.0.0/24") and int(address) & 0xFF >= 200
    for component in COMPONENTS:
        unit = QUADLET / f"k8s-{cloud}-{component}.container"
        assert unit.is_file(), unit.name
        assert _values(unit, "Pod") == [f"k8s-{cloud}.pod"]
    # the pod address is where the apiserver Service proxy reaches the metrics shim (EKS/GKE only)
    assert (QUADLET / f"k8s-{cloud}-shim.container").is_file() == (cloud != "aks")


def test_pod_addresses_are_unique() -> None:
    addresses = [_values(QUADLET / f"k8s-{c}.pod", "IP")[0] for c in CLOUDS]
    assert len(set(addresses)) == 3


@pytest.mark.parametrize("cloud", CLOUDS)
def test_kcm_runs_exactly_the_d3_allowlist_and_no_hpa(cloud: str) -> None:
    exec_line = " ".join(_values(QUADLET / f"k8s-{cloud}-kcm.container", "Exec"))
    assert f"--controllers={D3_CONTROLLERS}" in exec_line
    for forbidden in ("horizontalpodautoscaling", "nodelifecycle", "podgc", "garbage-collector"):
        assert forbidden not in exec_line


@pytest.mark.parametrize("cloud", CLOUDS)
def test_apiserver_keeps_the_karpenter_taint_fix_and_the_static_token(cloud: str) -> None:
    exec_line = " ".join(_values(QUADLET / f"k8s-{cloud}-apiserver.container", "Exec"))
    assert "--disable-admission-plugins=TaintNodesByCondition" in exec_line  # FEAT-003 measured trap 1
    assert "--token-auth-file=/etc/sim/tokens.csv" in exec_line
    assert "--bind-address=0.0.0.0" in exec_line and "--secure-port=6443" in exec_line


@pytest.mark.parametrize("cloud", CLOUDS)
def test_only_the_apiserver_and_the_shim_listen_on_the_pod_address(cloud: str) -> None:
    for component in ("kcm", "scheduler", "metrics-server", "kwok", "etcd"):
        exec_line = " ".join(_values(QUADLET / f"k8s-{cloud}-{component}.container", "Exec"))
        assert "0.0.0.0" not in exec_line, f"{component} must stay on loopback"
    karpenter = QUADLET / f"k8s-{cloud}-karpenter.container"
    env = _values(karpenter, "Environment")
    assert "METRICS_PORT=8082" in env, "8080 belongs to the shim (the port the apiserver proxy dials)"


def test_aks_has_no_karpenter_service_pod_or_seed_step() -> None:
    assert not (QUADLET / "k8s-aks-shim.container").exists()
    seed = (VPS02 / "bin" / "k8s-seed.sh").read_text(encoding="utf-8")
    assert re.search(r"^\s*eks\)\s*seed .*--karpenter-pod-ip", seed, re.M)
    assert re.search(r"^\s*gke\)\s*seed .*--karpenter-pod-ip", seed, re.M)
    assert not re.search(r"^\s*aks\)", seed, re.M)
    assert "K8S_POD_IP_AKS" not in seed
    assert "K8S_POD_IP_AKS" not in (QUADLET / "sim-k8s-seed.container").read_text(encoding="utf-8")


def test_the_k8s_part_fits_its_memory_budget() -> None:
    total = 0
    for unit in QUADLET.glob("*.container"):
        if unit.name.startswith("k8s-"):
            match = re.search(r"--memory=(\d+)m", " ".join(_values(unit, "PodmanArgs")))
            assert match, unit.name
            total += int(match.group(1))
    assert 0 < total <= K8S_BUDGET_MIB, f"{total} MiB of steady-state limits"


def test_only_the_k8s_front_carries_the_three_apiserver_hostnames() -> None:
    aliases = _values(QUADLET / "sim-k8s-front.container", "NetworkAlias")
    assert len(aliases) == 3
    assert sum(a.endswith(".eks.amazonaws.com") for a in aliases) == 1
    assert sum(a.endswith(".azmk8s.io") for a in aliases) == 1
    assert sum(a.endswith(".container.googleapis.com") for a in aliases) == 1
    for unit in _k8s_units():
        if unit.name != "sim-k8s-front.container":
            assert not [a for a in _values(unit, "NetworkAlias") if "." in a], unit.name


def test_no_token_or_key_literal_in_the_generated_files() -> None:
    hexlike = re.compile(r"\b[0-9a-f]{40,}\b")
    for path in [*_k8s_units(), VPS02 / "nginx" / "k8s-front.conf", VPS02 / "k8s" / "kwok.yaml", *VPS02.glob("bin/k8s-*.sh")]:
        text = path.read_text(encoding="utf-8")
        assert "BEGIN" not in text, path.name
        assert not re.search(r"Bearer [A-Za-z0-9._-]{16,}", text), path.name
        assert not hexlike.search(re.sub(r"sha256:[0-9a-f]{64}", "", text)), path.name
        assert 'default "' not in text, f"{path.name}: the token maps live outside the repository"


def test_the_ca_key_is_never_in_an_uploaded_or_mounted_set() -> None:
    deploy = (VPS02 / "scripts" / "deploy.ps1").read_text(encoding="utf-8")
    assert "ca.key must never be uploaded" in deploy
    assert "'pki\\ca.crt', 'pki\\admin.crt', 'pki\\admin.key'" in deploy
    for unit in _k8s_units():
        assert not [v for v in _values(unit, "Volume") if "ca.key" in v], unit.name
    # the pki directory mounted into the pod holds ca.crt/admin.crt/admin.key only: ca.key lives one level above
    pki_script = (VPS02 / "scripts" / "gen_k8s_pki.py").read_text(encoding="utf-8")
    assert '_write(base / "ca.key"' in pki_script and 'base / "pki" / "ca.key"' not in pki_script


def test_the_k8s_action_exists_and_is_not_part_of_up() -> None:
    deploy = (VPS02 / "scripts" / "deploy.ps1").read_text(encoding="utf-8")
    assert "'K8s', 'K8sStatus'" in deploy
    up = deploy.split("'Up' {", 1)[1].split("'Images' {", 1)[0]
    assert "k8s-" not in up.replace("sim-k8s-bundle", ""), "Up must not start the kwok pods"


def test_init_env_defines_the_flags_with_the_names_of_the_cloudpilot_config() -> None:
    init_env = (VPS02 / "bin" / "init-env.sh").read_text(encoding="utf-8")
    for key in (
        "K8S_FINOPS_ADDONS_ENABLED", "K8S_FINOPS_MANAGEMENT_ACTIONS_ENABLED", "K8S_FINOPS_RIGHTSIZING_ACTIONS_ENABLED",
        "K8S_FINOPS_DECISION_ACTIONS_ENABLED", "K8S_FINOPS_CHARGEBACK_EXPORT_ENABLED", "CUR_RESOURCE_LEVEL_ENABLED",
    ):
        assert re.search(rf"^ensure_var hml-app\.env {key} ", init_env, re.M), key
    # aws-sim has no EKS add-on lifecycle actions (limit 12 of docs/k8s-kwok-clusters.md): the flags stay off in HML
    for key in ("K8S_FINOPS_ADDON_LIFECYCLE_ENABLED", "K8S_FINOPS_ADDON_LIFECYCLE_ALLOWED_CLUSTERS"):
        assert not re.search(rf"^ensure_var hml-app\.env {key} ", init_env, re.M), key
    # names are the ones backend/app/config.py declares (read-only checkout of the product, when present)
    config = Path(os.environ.get("CLOUDPILOT_REPO", r"D:\Projetos\cloudpilot-deploy")) / "backend" / "app" / "config.py"
    if config.is_file():
        declared = config.read_text(encoding="utf-8")
        for key in re.findall(r"^ensure_var hml-app\.env ((?:K8S_|CUR_)\w+) ", init_env, re.M):
            assert re.search(rf"^\s+{key}\b", declared, re.M), f"{key} is not a setting of the CloudPilot config"


def test_cloudpilot_group_of_the_token_matches_the_rbac_binding() -> None:
    from tools.synthetic_clouds.k8s_seed import harness

    spec = importlib.util.spec_from_file_location("gen_k8s_pki", VPS02 / "scripts" / "gen_k8s_pki.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["gen_k8s_pki"] = module
    try:
        spec.loader.exec_module(module)
    except ModuleNotFoundError:  # pragma: no cover - cryptography missing in the venv
        pytest.skip("cryptography is not installed")
    assert module.CLOUDPILOT_GROUP == harness.CLOUDPILOT_GROUP
    assert harness.cloudpilot_binding()["subjects"][0]["name"] == module.CLOUDPILOT_GROUP


def test_cloudpilot_role_writes_only_what_the_governed_actions_patch() -> None:
    from tools.synthetic_clouds.k8s_seed import harness

    writes = [r for r in harness.cloudpilot_cluster_role()["rules"] if set(r["verbs"]) & {"patch", "update", "create", "delete"}]
    granted = {(g, res) for r in writes for g in r["apiGroups"] for res in r["resources"]}
    assert ("apps", "deployments/scale") in granted and ("batch", "cronjobs") in granted
    assert ("*", "*") not in granted
    assert not [r for r in writes if "delete" in r["verbs"] or "create" in r["verbs"]]


def test_seeded_cluster_names_and_hostnames_match_the_bundles() -> None:
    """The names written into the pods (AddHost) and the seed script come from the bundle of seed 123."""
    from tools.synthetic_clouds.k8s_content.bundle import build_bundle

    spec = importlib.util.spec_from_file_location("seed_hml_accounts", VPS02 / "bin" / "seed_hml_accounts.py")
    assert spec and spec.loader
    seed = importlib.util.module_from_spec(spec)
    sys.modules["seed_hml_accounts"] = seed
    spec.loader.exec_module(seed)
    for cloud, cluster in (("aws", "eks"), ("azure", "aks"), ("gcp", "gke")):
        content = build_bundle(cloud, "2026-02-10T12:00:00Z")["content"]
        assert content["identity"]["cluster_id"] == seed.K8S_CLUSTERS[cloud]["cluster_id"]
        assert content["identity"]["name"] == seed.K8S_CLUSTERS[cloud]["name"]
        hostnames = [v for n in content["nodes"] for k, v in n["labels"] if k == "kubernetes.io/hostname"]
        assert _values(QUADLET / f"k8s-{cluster}.pod", "AddHost") == [f"{h}:127.0.0.1" for h in hostnames]
        if cloud == "gcp":
            assert f"{content['identity']['resource_uuid']}.container.googleapis.com" in _values(QUADLET / "sim-k8s-front.container", "NetworkAlias")


def test_seed_script_dry_run_prints_the_calls_and_no_value() -> None:
    env = {**os.environ, "ADMIN_BOOTSTRAP_EMAIL": "dry@example.test", "ADMIN_BOOTSTRAP_SECRET": "dry-run-secret-value", "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(VPS02 / "bin" / "seed_hml_accounts.py"), "--dry-run"],
        capture_output=True, text=True, timeout=60, check=False, env=env,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    out = done.stdout
    assert "failures=0" in out and "cluster_account_map" in out
    assert "/write-role/rotate-external-id" in out and "/governance/budgets" in out
    assert out.count("/integration") == 3 and "dry-run-secret-value" not in out

def test_the_bundle_script_can_widen_the_billing_window() -> None:
    """The unit does not set the window, so the committed behaviour is the profile's; a backfill passes both.

    Measured on the HML on 2026-12-06: the azure bundle carried 41 cost_days and the product asked for 213, so the
    Azure projection wrapped the profile. ``K8S_SIM_START``/``K8S_WINDOW_DAYS`` are the way to make the bundle carry
    the window instead.
    """
    script = (VPS02 / "bin" / "k8s-bundle.sh").read_text(encoding="utf-8")
    assert "K8S_SIM_START" in script
    assert "K8S_WINDOW_DAYS" in script
    assert "--window-days" in script and "--sim-start" in script
    # Unset means unset: the flags are only added when the caller asked, so the unit keeps the profile window.
    assert '${K8S_WINDOW_DAYS:-}' in script and '${K8S_SIM_START:-}' in script
