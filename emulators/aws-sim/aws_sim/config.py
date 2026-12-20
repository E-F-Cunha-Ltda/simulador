"""Env-driven settings with fail-closed validation (mirrors azure-sim's config).

Every env input is validated BEFORE anything is served, and a bad value raises
:class:`ConfigError` — fatal at the ``__main__`` boundary, never a half-configured
service. Deliberately small: this slice answers five read-only operations, so there is
no export schedule, no blob container and no partition sizing to configure.

``AWS_SIM_API_VERSION`` is **not** configurable and defaults to the version read from
botocore's service model. It is exposed as a setting only so a test can prove the
service rejects a mismatched ``Version`` parameter; letting an operator pin a different
version would let the emulator disagree with the client it exists to serve.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

PROFILES: frozenset[str] = frozenset({"small", "medium", "large"})
CURRENCIES: frozenset[str] = frozenset({"USD", "BRL"})


class ConfigError(ValueError):
    """Raised on any invalid env input — fatal, fail-closed before serving."""


@dataclass(slots=True, frozen=True)
class Settings:
    """Validated, immutable simulator settings."""

    seed: int
    profile: str
    currency: str
    region: str
    api_page_size: int
    denied_account: str = ""
    # A09: the S3 surface (``api/s3.py``) is served on this same endpoint, because
    # ``AWS_SERVICE_ENDPOINT`` is one endpoint for every service. These two name the
    # rendered artefact tree it serves and the bucket that tree's objects belong to.
    # Both default UNSET, and unset changes nothing: the S3 routes answer the estate's
    # bucket list with every object listing empty, which is the same estate answer the
    # rest of this slice gives for a service with nothing to project.
    s3_store_dir: str = ""
    s3_bucket: str = ""
    # FEAT-006: PutObject into the store (the daily delivery publishes the CUR here in HML). Unset = read-only.
    s3_writable: bool = False
    # FEAT-004: the Kubernetes cluster seeded into kwok (see ``aws_sim.k8s_bundle``). All unset = inert.
    k8s_bundle: str = ""
    k8s_front_ca_file: str = ""
    k8s_apiserver_url: str = ""
    k8s_apiserver_ca_file: str = ""
    k8s_token_file: str = ""
    # FEAT-006: the cloudpilot-k8s-read document the account holds; its program runs on the simulated node (ssm_node).
    k8s_ssm_document: str = ""
    # SIM-AG-1: the EKS clusters published with a PRIVATE endpoint (no public access at all). Empty — the default —
    # means every cluster keeps the public endpoint and the published document is the one that existed before the
    # flag: the switch changes the SCENARIO, not the contract of the surface.
    eks_private_clusters: tuple[str, ...] = ()


def _require_int(env: Mapping[str, str], key: str, default: str) -> int:
    raw = env.get(key, default).strip()
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be an integer, got {raw!r}") from exc


def _require_enum(env: Mapping[str, str], key: str, default: str, allowed: frozenset[str]) -> str:
    value = env.get(key, default).strip()
    if value not in allowed:
        raise ConfigError(f"{key} must be one of {sorted(allowed)}, got {value!r}")
    return value


def _require_name_list(env: Mapping[str, str], key: str) -> tuple[str, ...]:
    """A comma-separated list of names. Empty means none.

    The list names WHO is affected by the switch, not WHAT it does: a name that matches
    nothing is ignored by the consumer, and a duplicated name is one name. The order the
    operator wrote is kept.
    """
    raw = env.get(key, "").strip()
    if not raw:
        return ()
    names = tuple(part.strip() for part in raw.split(","))
    return tuple(dict.fromkeys(name for name in names if name))


def _existing_file(env: Mapping[str, str], key: str) -> str:
    """A path env input: empty means unset, a set path must be a readable file (fail closed)."""
    value = env.get(key, "").strip()
    if value and not os.path.isfile(value):
        raise ConfigError(f"{key} must name an existing file, got {value!r}")
    return value


def load_settings(env: Mapping[str, str] | None = None, **overrides: object) -> Settings:
    """Load and validate settings from ``env`` (defaults to ``os.environ``)."""
    base: dict[str, str] = dict(os.environ if env is None else env)
    for key, value in overrides.items():
        if value is not None:
            base[key.upper()] = str(value)

    seed = _require_int(base, "SEED", "42")
    profile = _require_enum(base, "PROFILE", "small", PROFILES)
    currency = _require_enum(base, "CURRENCY", "USD", CURRENCIES)

    region = base.get("AWS_SIM_REGION", "us-east-1").strip()
    if not region:
        raise ConfigError("AWS_SIM_REGION must not be empty")

    api_page_size = _require_int(base, "API_PAGE_SIZE", "100")
    if api_page_size < 1:
        raise ConfigError(f"API_PAGE_SIZE must be >= 1, got {api_page_size}")

    # A08: the one member account STS refuses with AccessDenied, so the failed-connection
    # surfaces can be exercised. Empty means no account is denied.
    denied_account = base.get("AWS_SIM_DENIED_ACCOUNT", "").strip()
    if denied_account and (len(denied_account) != 12 or not denied_account.isdigit()):
        raise ConfigError(
            f"AWS_SIM_DENIED_ACCOUNT must be a 12-digit account id, got {denied_account!r}"
        )

    return Settings(
        seed=seed,
        profile=profile,
        currency=currency,
        region=region,
        api_page_size=api_page_size,
        denied_account=denied_account,
        # Neither is validated for existence on purpose: compose starts this container
        # before ``aws-up.ps1`` copies the rendered tree into the volume, so a store
        # directory that is not there yet is the normal state at startup, not a
        # misconfiguration. An unreadable or missing tree simply contributes no bucket.
        s3_store_dir=base.get("AWS_SIM_S3_STORE_DIR", "").strip(),
        s3_bucket=base.get("AWS_SIM_BUCKET", "").strip(),
        s3_writable=base.get("AWS_SIM_S3_WRITABLE", "").strip() == "1",
        k8s_bundle=_existing_file(base, "AWS_SIM_K8S_BUNDLE"),
        k8s_front_ca_file=_existing_file(base, "AWS_SIM_K8S_FRONT_CA_FILE"),
        k8s_apiserver_url=base.get("AWS_SIM_K8S_APISERVER_URL", "").strip(),
        k8s_apiserver_ca_file=_existing_file(base, "AWS_SIM_K8S_APISERVER_CA_FILE"),
        k8s_token_file=_existing_file(base, "AWS_SIM_K8S_TOKEN_FILE"),
        k8s_ssm_document=_existing_file(base, "AWS_SIM_K8S_SSM_DOCUMENT"),
        eks_private_clusters=_require_name_list(base, "AWS_SIM_EKS_PRIVATE_CLUSTERS"),
    )
