"""Static contract of the vps-02 Quadlet units (design simulador-vps02, decisions 1 and 6).

Rules enforced on ``deploy/vps02/quadlet``: a memory limit and an OOM score on every container,
no host-published simulator port (only the two HML app ports, bound to 127.0.0.1), every unit on
the dedicated network, no secret literal, third-party images pinned by digest, and no
``docker cp`` / helper-container fixtures mechanism anywhere in the deployment scripts.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

VPS02 = Path(__file__).resolve().parents[3] / "deploy" / "vps02"
QUADLET = VPS02 / "quadlet"
CONTAINERS = sorted(QUADLET.glob("*.container"))
LOOPBACK_PUBLISHED = {
    "hml-backend": "127.0.0.1:8020:8000",
    "hml-frontend": "127.0.0.1:3020:8080",
}
ALIAS_HOSTS = (
    "management.azure.com",
    "login.microsoftonline.com",
    ".googleapis.com",
    "opencost.synthetic-clouds.test",
    ".eks.amazonaws.com",
    ".azmk8s.io",
    ".amazonaws.com",
)
ALIAS_OWNERS = {"sim-azure", "sim-front", "sim-k8s-front"}
OWN_IMAGE = re.compile(r"^ghcr\.io/efcunha/")
#: The images this deploy BUILDS: they carry the tag of the deploy, the placeholder the
#: generator renders on the host. The other images of the owner are only CONSUMED here: the
#: outbound agent of the CloudPilot is published by its own release pipeline, and its digest is
#: a fact of that release - nobody here can invent one - so it is pinned by digest.
DEPLOY_BUILT_IMAGE = re.compile(r"^ghcr\.io/efcunha/simulador-")


def _lines(path: Path) -> list[str]:
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def _values(path: Path, key: str) -> list[str]:
    return [ln.split("=", 1)[1] for ln in _lines(path) if ln.startswith(key + "=")]


def test_units_exist() -> None:
    names = {p.stem for p in CONTAINERS}
    assert {"sim-azure", "sim-aws", "sim-gcp", "sim-k8s", "sim-front", "sim-generate"} <= names


#: The hml-* units are the CloudPilot's: they live in the CloudPilot repo
#: (infra/contabo/stack-vps02/quadlet/). A copy in the Simulador overwrites the owner
#: with a stale one on every -Action Units (SIM-K8S-F3).
HML_UNIT_FILES = (
    "hml-backend.container",
    "hml-beat.container",
    "hml-frontend.container",
    "hml-infisical.container",
    "hml-infisical-data.volume",
    "hml-migrate.container",
    "hml-postgres.container",
    "hml-pg-data.volume",
    "hml-redis.container",
    "hml-redis-data.volume",
    "hml-worker.container",
)


def test_the_simulator_keeps_no_copy_of_the_hml_units() -> None:
    """No unit of the CloudPilot stack is versioned here."""
    copied = [name for name in HML_UNIT_FILES if (QUADLET / name).exists()]
    assert copied == []
    # The network the simulator's own units join is not a unit of the app stack.
    assert (QUADLET / "hml.network").is_file()


def test_the_units_action_refuses_to_copy_an_hml_unit() -> None:
    """The deploy refuses the copy instead of overwriting the owner with a stale one."""
    script = str(VPS02 / "scripts" / "_common.ps1")
    refused = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-Command",
            f". '{script}'; Assert-SimulatorUnitsOnly -Names @('hml-backend.container')",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert refused.returncode != 0
    assert "CloudPilot" in (refused.stdout + refused.stderr)

    accepted = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-Command",
            f". '{script}'; Assert-SimulatorUnitsOnly -Names @('sim-aws.container', 'hml.network')",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr


@pytest.mark.parametrize("unit", CONTAINERS, ids=lambda p: p.stem)
def test_every_unit_has_a_memory_limit_and_oom_score(unit: Path) -> None:
    args = " ".join(_values(unit, "PodmanArgs"))
    match = re.search(r"--memory=(\d+)([mg])\b", args)
    assert match, f"{unit.name}: no --memory limit"
    score = re.search(r"--oom-score-adj=(\d+)", args)
    assert score, f"{unit.name}: no OOM score so HML dies before Plane/AFFiNE"
    service = re.search(r"^OOMScoreAdjust=(\d+)$", "\n".join(_lines(unit)), re.M)
    assert service, f"{unit.name}: no [Service] OOMScoreAdjust"
    assert service.group(1) == score.group(1), f"{unit.name}: the container and the service disagree on the OOM score"
    assert "--memory-reservation" not in args, f"{unit.name}: reservation is a protection floor, not MemoryHigh"
    high = re.search(r"^MemoryHigh=(\d+)M$", "\n".join(_lines(unit)), re.M)
    assert high, f"{unit.name}: no [Service] MemoryHigh"
    hard = int(match.group(1)) * (1024 if match.group(2) == "g" else 1)
    assert 0 < int(high.group(1)) < hard, f"{unit.name}: MemoryHigh must sit below --memory"


@pytest.mark.parametrize("unit", CONTAINERS, ids=lambda p: p.stem)
def test_unit_joins_only_the_dedicated_network(unit: Path) -> None:
    pods = _values(unit, "Pod")
    if pods:
        # A pod member shares the pod network namespace and podman refuses --network next to --pod: the pod unit
        # declares the network, and it must be the dedicated one.
        assert _values(unit, "Network") == [], unit.name
        assert _values(QUADLET / pods[0], "Network") == ["hml.network"], unit.name
        return
    assert _values(unit, "Network") == ["hml.network"], unit.name


@pytest.mark.parametrize("unit", CONTAINERS, ids=lambda p: p.stem)
def test_no_published_port_except_the_two_loopback_hml_ports(unit: Path) -> None:
    published = _values(unit, "PublishPort")
    assert published == ([LOOPBACK_PUBLISHED[unit.stem]] if unit.stem in LOOPBACK_PUBLISHED else []), unit.name
    assert not any(p.startswith("0.0.0.0") or p.startswith("10.0.0.") for p in published)


@pytest.mark.parametrize("unit", CONTAINERS, ids=lambda p: p.stem)
def test_real_hostname_aliases_only_on_the_simulator_front_units(unit: Path) -> None:
    aliases = _values(unit, "NetworkAlias")
    real = [a for a in aliases if any(a.endswith(h) or a == h for h in ALIAS_HOSTS)]
    assert not real or unit.stem in ALIAS_OWNERS, f"{unit.name} carries real-host aliases {real}"


#: FEAT-006 (decided 2026-12-04): the real AWS STS/EKS names the EKS governed-write path dials. They hijack every
#: AWS account on the network they resolve in (the 2026-10-28 ``account_mismatch`` incident), so they live ONLY on
#: sim-front, whose only network is cloudpilot-hml (no real account), and in no compose file of the local plane.
AWS_WRITE_PATH_ALIASES = ("sts.amazonaws.com", "sts.us-east-1.amazonaws.com", "eks.us-east-1.amazonaws.com")


def test_aws_write_path_aliases_only_on_sim_front_in_the_hml_network() -> None:
    owners = {unit.stem: _values(unit, "NetworkAlias") for unit in CONTAINERS}
    carrying = {stem for stem, aliases in owners.items() if set(aliases) & set(AWS_WRITE_PATH_ALIASES)}
    assert carrying == {"sim-front"}
    assert set(AWS_WRITE_PATH_ALIASES) <= set(owners["sim-front"])
    assert _values(QUADLET / "sim-front.container", "Network") == ["hml.network"]
    compose = Path(__file__).resolve().parents[3] / "deploy" / "synthetic-clouds"
    for path in compose.glob("compose*.yaml"):
        text = path.read_text(encoding="utf-8")
        assert not any(f"- {name}" in text for name in AWS_WRITE_PATH_ALIASES), f"{path.name} aliases a real AWS name"


@pytest.mark.parametrize("unit", CONTAINERS, ids=lambda p: p.stem)
def test_third_party_images_are_pinned_by_digest(unit: Path) -> None:
    (image,) = _values(unit, "Image")
    if DEPLOY_BUILT_IMAGE.match(image):
        assert re.search(r":__SIM_TAG__$", image), f"{unit.name}: the image the deploy builds must carry the deploy tag placeholder"
    else:
        assert "@sha256:" in image, f"{unit.name}: {image} is not pinned by digest"
        assert not image.split("@")[0].endswith(":latest") or "@sha256:" in image


def test_no_secret_literals_in_units() -> None:
    # A `*_FILE=` variable holds a path to a mounted file, not the secret itself.
    secret = re.compile(r"(PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE)[A-Z_]*(?<!_FILE)=\S+", re.IGNORECASE)
    for unit in QUADLET.iterdir():
        for line in _lines(unit):
            if line.startswith(("Environment=", "HealthCmd=", "Exec=")):
                body = line.split("=", 1)[1]
                if secret.search(body):
                    assert "$$" in body or "${" in body, f"{unit.name}: literal secret-like value in {line!r}"


def test_no_docker_cp_or_helper_container_fixture_mechanism() -> None:
    forbidden = re.compile(r"docker\s+(cp|create)\b|podman\s+(cp|create)\b|busybox", re.IGNORECASE)
    for path in VPS02.rglob("*"):
        if not path.is_file() or path.suffix in {".pyc"}:
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.lstrip()
            if stripped.startswith(("#", "//", "*", ".")) or stripped.startswith("Replaces"):
                continue
            assert not forbidden.search(line), f"{path.relative_to(VPS02)}: {line.strip()}"


def test_fixtures_come_from_a_generator_oneshot_not_a_copy() -> None:
    render = QUADLET / "sim-render.container"
    assert "Type=oneshot" in _lines(render)
    assert any(v.startswith("sim-render.volume:/app/tools/synthetic_clouds/out/render") for v in _values(render, "Volume"))
    for consumer in ("sim-gcp", "sim-aws", "sim-gcp-provision"):
        volume = [v for v in _values(QUADLET / f"{consumer}.container", "Volume") if v.startswith("sim-render.volume")]
        assert volume
        assert all(v.endswith(":ro") for v in volume), f"{consumer} must mount the render volume read-only"


def test_certificates_are_mounted_not_baked_and_the_ca_key_never_leaves() -> None:
    for unit in ("sim-azure", "sim-front"):
        assert any(v.startswith("%h/.config/cloudpilot-hml/tls:/certs:ro") for v in _values(QUADLET / f"{unit}.container", "Volume"))
    deploy = (VPS02 / "scripts" / "deploy.ps1").read_text(encoding="utf-8")
    assert "ca.key must never be uploaded" in deploy
    assert "'ca.crt', 'server.crt', 'server.key', 'server-clouds.crt', 'server-clouds.key'" in deploy


def test_daily_timer_is_12h_sao_paulo_and_generate_unit_is_oneshot() -> None:
    timer = (VPS02 / "systemd" / "sim-generate.timer").read_text(encoding="utf-8")
    assert "OnCalendar=*-*-* 12:00:00 America/Sao_Paulo" in timer
    assert "Persistent=true" in timer
    assert "Type=oneshot" in _lines(QUADLET / "sim-generate.container")


def test_hml_env_selects_valid_environment_and_loopback_origin() -> None:
    init_env = (VPS02 / "bin" / "init-env.sh").read_text(encoding="utf-8")
    assert "\nENVIRONMENT=staging\n" in init_env  # config.py: Literal development|staging|production|test
    assert "ALLOWED_ORIGINS=[\"http://localhost:3020\"" in init_env
    assert "ADMIN_BOOTSTRAP_SECRET=" in init_env


def test_init_env_keeps_the_ca_directory_traversable_for_the_uid_100_workers() -> None:
    """The CA bind is public and read by hml-worker/hml-beat as uid 100 (setpriv).

    -Action Env runs init-env.sh after a publish and used to chmod 700 the CA bind, so
    the workers lost /certs/ca-bundle.pem and GCP/Azure returned zero resources without
    a visible error (measured on vps-02, 2026-12-23). Only the env, tls and base dirs
    stay private; the CA directory must remain 0755.
    """
    init_env = (VPS02 / "bin" / "init-env.sh").read_text(encoding="utf-8")
    chmod_lines = [ln for ln in _lines(VPS02 / "bin" / "init-env.sh") if ln.startswith("chmod ")]
    ca_lines = [ln for ln in chmod_lines if '"$BASE/ca"' in ln]
    assert 'chmod 755 "$BASE/ca"' in ca_lines
    assert all("$BASE/ca" not in ln for ln in chmod_lines if ln.startswith("chmod 700 "))
    assert '"$BASE/tls"' in init_env  # the private TLS key material stays 0700


def _git_index_mode(path: Path) -> str | None:
    repo = VPS02.parents[1]
    proc = subprocess.run(
        ["git", "ls-files", "-s", "--", path.relative_to(repo).as_posix()],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return proc.stdout.split()[0]


def test_scripts_run_by_a_systemd_execstart_are_tracked_as_executable() -> None:
    # systemd ExecStart= runs the file itself, so the x bit has to survive the deploy: the tar based
    # Send-Tree copies the mode recorded in the git index and a script without it dies with 203/EXEC.
    # The BigQuery watchdog was silent for 11 days because of exactly that.
    for service in sorted(VPS02.rglob("*.service")):
        for line in _lines(service):
            if not line.startswith("ExecStart="):
                continue
            target = line.split("=", 1)[1].strip()
            script = VPS02 / "bin" / Path(target).name
            if not script.exists():
                continue
            mode = _git_index_mode(script)
            assert mode == "100755", (
                f"{service.name}: ExecStart={target} runs {script.name} directly, so the git index "
                f"must carry the x bit (found {mode})"
            )
