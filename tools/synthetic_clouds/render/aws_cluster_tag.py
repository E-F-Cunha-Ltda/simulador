"""The AWS-generated cost allocation tag that names the EKS cluster of a cost line.

Source (read 2026-12-03 by the estate task, re-read 2026-12-04):
https://docs.aws.amazon.com/eks/latest/userguide/eks-using-tags.html, section "Tagging your
resources for billing": "The AWS generated cost allocation tag, specifically ``aws:eks:cluster-name``,
lets you break down Amazon EC2 instance costs by individual Amazon EKS cluster". The CUR column
form of an AWS-generated tag is the documented ``resourceTags/aws:<tag-key>`` pattern
(``specs/aws/cur-legacy.schema.json`` ``column_patterns``).

MODEL DEVIATION (declared, not hidden): the AWS page puts the tag on the EC2 instances of the
cluster. The estate has no per-node EC2 line for a cluster: it bills the cluster's node-hours on the
``eks_cluster`` resource itself. The tag therefore rides on THOSE lines, which is what a consumer
that attributes cost by this tag needs, and it is the only line family that is cluster-specific.
The value is the cluster name the aws-sim publishes (``Resource.resource_name``).
"""
from __future__ import annotations

from collections.abc import Mapping

from tools.synthetic_clouds.model.billing import BillingLine
from tools.synthetic_clouds.model.resource import Resource

EKS_CLUSTER_NAME_TAG = "aws:eks:cluster-name"
EKS_CLUSTER_RESOURCE_TYPE = "eks_cluster"


def cluster_name_tags(line: BillingLine, resources: Mapping[str, Resource]) -> tuple[tuple[str, str], ...]:
    """``(("aws:eks:cluster-name", <name>),)`` for a line of an EKS cluster resource, else ``()``."""
    resource = resources.get(line.resource_uuid) if line.resource_uuid else None
    if resource is None or resource.resource_type != EKS_CLUSTER_RESOURCE_TYPE:
        return ()
    return ((EKS_CLUSTER_NAME_TAG, resource.resource_name),)
