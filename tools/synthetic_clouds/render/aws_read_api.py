"""Renderers of the AWS read-API surfaces closed by FEAT-002.

Seven surfaces, one class each, all the same shape: the estate is projected (by
``_aws_read_api``, the module the aws-sim emulator also imports) into the members the
official type page documents, one JSON record per answer, and the attribution the member
cannot carry (account, cluster, bucket) goes into ``_provenance.json`` in the same order.

* ``aws/iam-list-users``                      -- ``User`` members of ``ListUsers``
* ``aws/iam-get-login-profile``               -- ``LoginProfile`` of each console user
* ``aws/iam-list-mfa-devices``                -- ``MFADevice`` of each MFA user
* ``aws/eks-describe-nodegroup``              -- ``Nodegroup`` per cluster
* ``aws/eks-describe-addon``                  -- ``Addon`` per cluster and managed add-on
* ``aws/savingsplans-describe-savings-plans`` -- ``SavingsPlan`` per plan
* ``aws/s3-get-bucket-location``              -- ``LocationConstraint`` per bucket

Every member the model cannot supply is ``unverified`` in the spec and absent here;
``_require_projection`` fails closed on a value for a column outside the projected set.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity.spec import SurfaceSpec, load_spec
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import _aws_read_api as api
from tools.synthetic_clouds.render.base import RenderError

_SPECS = Path(__file__).resolve().parents[3] / "specs" / "aws"

#: One entry per record: the record and the attribution shipped in the provenance.
Row = tuple[dict[str, Any], dict[str, Any]]


def _spec(slug: str) -> SurfaceSpec:
    return load_spec(_SPECS / f"{slug}.schema.json")


def _require_projection(spec: SurfaceSpec, record: dict[str, Any], projected: frozenset[str], where: str) -> None:
    """Fail closed on a member outside the spec, or a value outside the projected set."""
    documented = {c.name for c in spec.columns if c.belongs_to_schema}
    unknown = sorted(set(record) - documented)
    if unknown:
        raise RenderError(f"{spec.surface}: {where} emitiu membros fora da spec: {unknown}")
    unsourced = sorted(name for name, value in record.items() if value is not None and name not in projected)
    if unsourced:
        raise RenderError(
            f"{spec.surface}: {where} preencheu colunas sem fonte no modelo canonico (lacuna, nao valor): {unsourced}"
        )


def _write(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def _render(
    *,
    slug: str,
    renderer: str,
    action: str,
    response_file: str,
    projected: frozenset[str],
    rows: list[Row],
    attribution_key: str,
    derivations: list[dict[str, str]],
    out_dir: Path,
) -> list[Path]:
    spec = _spec(slug)
    for index, (record, _attr) in enumerate(rows):
        _require_projection(spec, record, projected, f"registro {index}")
    target = out_dir / renderer
    written = [_write(target / response_file, [record for record, _ in rows])]
    written.append(
        _write(
            target / "_provenance.json",
            {
                "kind": "provenance",
                "surface": spec.surface,
                "spec": f"specs/aws/{slug}.schema.json",
                "renderer": renderer,
                "mechanism": {"kind": "read_api", "action": action, "artifact_format": "json"},
                "counts": {"records": len(rows)},
                "columns": {s.name: [c.name for c in s.columns] for s in spec.sets},
                attribution_key: [{"index": i, **attr} for i, (_, attr) in enumerate(rows)],
                "model_gaps": [{"field": item.name, "reason": item.reason} for item in spec.unverified_fields],
                "not_generated": [],
                "derivations": derivations,
            },
        )
    )
    return written


class IamListUsersRenderer:
    """``ListUsers``: the ``User`` members of every IAM user, by account."""

    name = "iam_list_users"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        rows: list[Row] = [
            (api.list_user_record(user), {"account": account}) for account, user in api.iam_users(estate)
        ]
        return _render(
            slug="iam-list-users", renderer=self.name, action="iam:ListUsers",
            response_file="list-users-response.json",
            projected=frozenset({"Arn", "CreateDate", "Path", "UserName", "PasswordLastUsed"}),
            rows=rows, attribution_key="response_order",
            derivations=[{"field": "CreateDate", "reason": "o modelo guarda a data; o tipo e date-time ISO 8601, escrito como meia-noite UTC (representacao, nao fato novo)."}],
            out_dir=out_dir,
        )


class IamGetLoginProfileRenderer:
    """``GetLoginProfile``: the ``LoginProfile`` of every user that has a password."""

    name = "iam_get_login_profile"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        rows: list[Row] = []
        for account, user in api.iam_users(estate):
            record = api.login_profile_record(user)
            if record is not None:
                rows.append((record, {"account": account}))
        return _render(
            slug="iam-get-login-profile", renderer=self.name, action="iam:GetLoginProfile",
            response_file="get-login-profile-response.json",
            projected=frozenset({"UserName"}), rows=rows, attribution_key="response_order",
            derivations=[{"field": "NoSuchEntity", "reason": "usuario sem senha (password_enabled falso) nao tem registro: a pagina da acao diz que ele recebe 404 NoSuchEntity."}],
            out_dir=out_dir,
        )


class IamListMfaDevicesRenderer:
    """``ListMFADevices``: the ``MFADevice`` of every user with MFA active."""

    name = "iam_list_mfa_devices"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        rows: list[Row] = [
            (device, {"account": account})
            for account, user in api.iam_users(estate)
            for device in api.mfa_device_records(user)
        ]
        return _render(
            slug="iam-list-mfa-devices", renderer=self.name, action="iam:ListMFADevices",
            response_file="list-mfa-devices-response.json",
            projected=frozenset({"UserName"}), rows=rows, attribution_key="response_order",
            derivations=[{"field": "MFADevices", "reason": "um dispositivo por usuario com mfa_active; sem MFA a lista e vazia."}],
            out_dir=out_dir,
        )


class EksDescribeNodegroupRenderer:
    """``DescribeNodegroup``: the derived node group of each EKS cluster."""

    name = "eks_describe_nodegroup"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        segments = api.segments_by_resource(estate)
        profiles = api.nodegroup_profiles(estate)
        rows: list[Row] = [
            (
                api.nodegroup_record(c, segments.get(c.identity.uuid), profiles.get(c.identity.uuid)),
                {"account": c.parent_scope_id, "region": c.region_id, "cluster": c.resource_name},
            )
            for c in api.eks_clusters(estate)
        ]
        return _render(
            slug="eks-describe-nodegroup", renderer=self.name, action="eks:DescribeNodegroup",
            response_file="describe-nodegroup-response.json",
            projected=frozenset(
                {"clusterName", "nodegroupName", "status", "subnets", "instanceTypes", "scalingConfig", "capacityType", "nodeRole"}
            ),
            rows=rows,
            attribution_key="response_order",
            derivations=[
                {"field": "status", "reason": "ACTIVE porque o cluster do mesmo estate e ACTIVE; o modelo nao tem estado de node group."},
                {"field": "subnets", "reason": "a sub-rede do segmento de rede da interface do proprio cluster (NetworkInterface.segment_uuid -> NetworkSegment.subnet_id): o node group derivado pendura no cluster e roda onde a interface dele esta."},
                {"field": "instanceTypes", "reason": "os tipos distintos das instancias EC2 da mesma conta e regiao do cluster (EksNodegroupProfile)."},
                {"field": "scalingConfig", "reason": "minSize = maxSize = desiredSize = o numero dessas instancias: o estado nao modela autoscaling, o grupo tem tamanho fixo."},
                {"field": "capacityType", "reason": "ON_DEMAND, valor do enum documentado: o estado nao modela precos Spot."},
                {"field": "nodeRole", "reason": "ARN de role IAM derivado do id do cluster, da mesma forma que o roleArn do cluster publicado pelo aws-sim."},
            ],
            out_dir=out_dir,
        )


class EksDescribeAddonRenderer:
    """``DescribeAddon``: each managed add-on of each EKS cluster."""

    name = "eks_describe_addon"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        rows: list[Row] = [
            (api.addon_record(c, addon), {"account": c.parent_scope_id, "region": c.region_id, "cluster": c.resource_name})
            for c in api.eks_clusters(estate)
            for addon in api.EKS_DEFAULT_ADDONS
        ]
        return _render(
            slug="eks-describe-addon", renderer=self.name, action="eks:DescribeAddon",
            response_file="describe-addon-response.json",
            projected=frozenset({"addonName", "clusterName", "status", "addonVersion"}), rows=rows,
            attribution_key="response_order",
            derivations=[
                {"field": "addonName", "reason": "os tres add-ons gerenciados que a AWS instala em todo cluster (vpc-cni, kube-proxy, coredns)."},
                {"field": "addonVersion", "reason": "a versao mais recente que a pagina de cada add-on publica para a versao do Kubernetes do cluster (1.31); mapa fechado EKS_ADDON_VERSIONS."},
            ],
            out_dir=out_dir,
        )


class SavingsPlansDescribeSavingsPlansRenderer:
    """``DescribeSavingsPlans``: each AWS Savings Plan of the estate."""

    name = "savingsplans_describe_savings_plans"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        rows: list[Row] = [
            (api.savings_plan_record(c, estate.sim_now, estate.currency), {"account": c.scope_id})
            for c in api.aws_savings_plans(estate)
        ]
        return _render(
            slug="savingsplans-describe-savings-plans", renderer=self.name,
            action="savingsplans:DescribeSavingsPlans",
            response_file="describe-savings-plans-response.json",
            projected=frozenset({"savingsPlanId", "savingsPlanArn", "state", "currency", "savingsPlanType"}), rows=rows,
            attribution_key="response_order",
            derivations=[
                {"field": "state", "reason": "active/queued/retired conforme o relogio simulado esteja dentro, antes ou depois do periodo do Commitment."},
                {"field": "savingsPlanType", "reason": "Compute: o Commitment do estado e um compromisso de gasto por hora que cobre toda hora de computo da conta, sem familia de instancia nem regiao -- os dois membros que um plano EC2Instance precisa nomear. Valor do dominio publicado (Compute | EC2Instance | SageMaker | Database), escolhido pela semantica do Commitment (Commitment.plan_type)."},
            ],
            out_dir=out_dir,
        )


class S3GetBucketLocationRenderer:
    """``GetBucketLocation``: the ``LocationConstraint`` of every bucket."""

    name = "s3_get_bucket_location"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        rows: list[Row] = [
            ({"LocationConstraint": api.location_constraint(b.region_id)}, {"account": b.account_id, "bucket": b.bucket_name})
            for b in api.bucket_postures(estate)
        ]
        return _render(
            slug="s3-get-bucket-location", renderer=self.name, action="s3:GetBucketLocation",
            response_file="get-bucket-location-response.json",
            projected=frozenset({"LocationConstraint"}), rows=rows, attribution_key="response_order",
            derivations=[{"field": "LocationConstraint", "reason": "null para us-east-1, como a pagina documenta; a regiao do bucket vem do AwsBucketPosture."}],
            out_dir=out_dir,
        )


#: Kept so a reader can see the full set at a glance (and tests can iterate it).
RENDERERS: tuple[Callable[[], Any], ...] = (
    IamListUsersRenderer,
    IamGetLoginProfileRenderer,
    IamListMfaDevicesRenderer,
    EksDescribeNodegroupRenderer,
    EksDescribeAddonRenderer,
    SavingsPlansDescribeSavingsPlansRenderer,
    S3GetBucketLocationRenderer,
)
