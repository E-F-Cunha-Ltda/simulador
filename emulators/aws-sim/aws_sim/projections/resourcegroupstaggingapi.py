"""The Resource Groups Tagging API projection: every AWS resource, with its tags.

This is the endpoint FinOps tag governance reads (``scanner (modulo do consumidor)``),
and it is the one place where **every** AWS resource appears regardless of type — the
per-service projections only show the type they own. The ARN therefore comes from
``aws_sim.arns`` like everybody else's, which is what lets the scanner's ARN be matched
later against ``DescribeDBInstances`` or ``DescribeLoadBalancers`` output.

Tag *pairs*, not tag sets: the estate stores ``(key, value)`` tuples in order, so the
wire keeps that order instead of re-sorting into a map the caller would have to unpack.

CloudFormation-managed resources also carry the three tags CloudFormation adds to
every resource it creates (``aws:cloudformation:logical-id``, ``stack-id`` and
``stack-name``). The estate's IaC snapshot is the ownership fact; the stack
name/ARN/logical id are the same values the CloudFormation projection publishes,
so the account-inventory classifier reads the provider's own management marker
instead of guessing from the estate's business tags.

One consequence of keying on the ARN is worth stating: a bucket name is global in AWS but
this estate names buckets per account, so a few names repeat across accounts and their
``arn:aws:s3:::<name>`` collides. Both rows are returned rather than one being dropped —
the tags differ between them, and hiding one would turn a conflict in the data into a
missing resource. The ARN cannot carry the account; that is what makes it global.

Nothing is filtered here — the emulator returns the estate's resources and the caller
narrows. The two filters the API defines are handled in ``api/resourcegroupstaggingapi.py``,
one by applying it and one by refusing it, so a filtered request never silently returns
an unfiltered answer.
"""

from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource

from aws_sim import arns, scope


def tag_pairs(
    resource: Resource, extra: tuple[tuple[str, str], ...] = ()
) -> list[dict[str, str]]:
    """The resource's tags in the wire shape both this API and ELBv2 use."""
    return [{"Key": key, "Value": value} for key, value in (*resource.tags, *extra)]


def _cloudformation_management_tags(
    estate: CanonicalEstate,
) -> dict[str, tuple[tuple[str, str], ...]]:
    """``resource uuid -> (logical-id, stack-id, stack-name)`` for CFN-managed resources.

    Only a resource CloudFormation created gets these tags. The projection marks the
    resources declared by the account's IaC snapshot as ``IN_SYNC``; everything else
    is the out-of-band population CloudFormation reports as ``MODIFIED`` and it must
    not receive a management tag.
    """
    from aws_sim.projections import cloudformation

    rows: dict[str, tuple[tuple[str, str], ...]] = {}
    for stack in cloudformation.stacks(estate, ""):
        for drift in stack.resources:
            if drift.status != cloudformation.DRIFT_IN_SYNC:
                continue
            rows[drift.physical_id] = (
                ("aws:cloudformation:logical-id", drift.logical_id),
                ("aws:cloudformation:stack-id", stack.arn),
                ("aws:cloudformation:stack-name", stack.name),
            )
    return rows


def resources(estate: CanonicalEstate) -> tuple[dict[str, Any], ...]:
    """One ``ResourceTagMappingList`` entry per AWS resource that has an ARN, by ARN.

    A resource type with no ARN in AWS (``data_transfer``, a cost line rather than an
    object) is left out: the mapping is keyed by ARN, so there is no honest way to
    include it.
    """
    management_tags = _cloudformation_management_tags(estate)
    rows: list[dict[str, Any]] = []
    for resource in scope.resources(estate):
        arn = arns.resource_arn(resource)
        if arn is None:
            continue
        rows.append(
            {
                "ResourceARN": arn,
                "Tags": tag_pairs(
                    resource, management_tags.get(resource.identity.uuid, ())
                ),
            }
        )
    return tuple(sorted(rows, key=lambda row: row["ResourceARN"]))
