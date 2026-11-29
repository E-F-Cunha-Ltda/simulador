"""The account and region a signed request speaks for, read from its SigV4 ``Authorization`` header.

One aws-sim endpoint serves every account and region, but the services added in Phase 3 / Block 2
(ElastiCache, Amazon MQ, SNS, and their CloudWatch metrics) are regional and per-account in AWS:
``describe_cache_clusters`` of ``eu-west-1`` answers only that region's clusters of the calling
account. A consumer that walks every region (CloudPilot's discovery does) would otherwise receive
each resource once per region. The scope is read, never invented:

* the account is the one the access key id carries (``projections.sts.account_from_access_key``,
  the same decoding STS, IAM and EKS use);
* the region is the third element of the SigV4 credential scope
  (``Credential=<key>/<yyyymmdd>/<region>/<service>/aws4_request``).

A request with no decodable account or region is NOT filtered on that axis (the behaviour of the
unscoped services), so an unsigned probe still sees the whole estate.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from tools.synthetic_clouds.model.resource import Resource

from aws_sim.projections import sts

_CREDENTIAL_SCOPE = re.compile(r"Credential=(?P<key>[^/\s,]+)/(?P<date>\d{8})/(?P<region>[^/\s,]+)/")


@dataclass(frozen=True, slots=True)
class RequestScope:
    """``None`` on an axis means "the request did not say"."""

    account: str | None = None
    region: str | None = None

    def admits(self, resource: Resource) -> bool:
        if self.account is not None and resource.parent_scope_id != self.account:
            return False
        return self.region is None or resource.region_id == self.region


def from_authorization(authorization: str | None) -> RequestScope:
    """The scope a SigV4 ``Authorization`` header names."""
    if not authorization:
        return RequestScope()
    match = _CREDENTIAL_SCOPE.search(authorization)
    if match is None:
        return RequestScope()
    return RequestScope(account=sts.account_from_access_key(match.group("key")), region=match.group("region"))


def from_headers(headers: Mapping[str, str]) -> RequestScope:
    """The scope of a request, from its headers."""
    return from_authorization(headers.get("authorization"))
