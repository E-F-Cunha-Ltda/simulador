"""The S3 projection: what the estate says about buckets, as opposed to what it holds.

The estate's objects are not in the estate — they are the rendered FOCUS artefacts on the
volume (``aws_sim.s3_store``). What the estate *does* carry about S3 is its
``s3_bucket`` resources, and that is what this module projects: the bucket list, each
bucket's owning account and creation instant, and the three bucket-level settings the
auditing call sites ask for.

Five decisions, each one a place a plausible-looking alternative is wrong:

* **A bucket's NAME is its AWS id, not ``Resource.resource_name``.** The estate restarts
  its per-scope counter for every account (``generate/estate_builder.py``), so
  ``s3_bucket-0004`` exists in three accounts — and an S3 bucket name is *globally*
  unique, so three accounts answering that name is not a bucket the estate has three of,
  it is one name the estate cannot mean. ``ids.resource_id`` mints ``bucket-<17 hex>``
  from the resource's own identity, which is exactly the value ``arns.resource_arn``
  already publishes for an ``s3_bucket`` (``arn:aws:s3:::bucket-…``, region and account
  empty because the name is global). Answering the id therefore makes the name
  ``list_buckets`` reports and the ARN the tagging API reports ONE value, which is the
  discipline :mod:`aws_sim.ids` exists to hold. It is also the only addressable choice: ``resource_name`` is the estate's name for the
  bucket (now a valid S3 bucket name — FR-D3 was retired on 2026-12-16), and the id is
  globally unique across scopes, whereas the estate reuses names across accounts. ``boto3``
  refuses any name outside ``^[a-zA-Z0-9.\\-_]{1,255}$`` (``botocore.handlers.validate_bucket_name``).
* **``CreationDate`` is the earliest day the estate billed the bucket**, when it billed it
  at all. The canonical model carries no creation instant for a resource, and
  ``scope.first_charge`` exists for precisely this projection (its docstring names
  ``CreatedTime``/``CreatedAt``); the alternative candidate, ``sim_start``, would claim
  every bucket was created on the day the window opens. A bucket with no line is listed
  with no ``CreationDate`` — absence is absence, and real S3 always sending the element
  does not make inventing one honest.
* **``Owner`` is the account the request was SIGNED with**, decoded from the SigV4
  ``Credential`` by STS's own rule (``projections.sts.parse_access_key`` +
  ``account_from_access_key``) — the same key this shim minted for ``AssumeRole``. The
  buckets themselves are *not* filtered by it: one endpoint serves every account, and
  ``ec2.DescribeInstances`` answers the same way (every account's instances, each
  carrying its ``OwnerId``). Filtering here would hide two thirds of the estate from the
  security scan that lists buckets and audits each one. An unsigned request falls back to
  the estate's first account, which is the fallback ``GetCallerIdentity`` already uses.
* **Every bucket's ACL is still the private default.** The estate now carries the stored
  ACL (``AwsBucketPosture.acl_grants`` / ``effective_grants()``), and the GCP "public bucket"
  finding is unrelated to AWS; serving the posture's ACL on ``GetBucketAcl`` is a separate
  read from the two settings below and is not changed here. What is answered is the ACL S3
  gives a bucket nobody has changed: the owner's ``FULL_CONTROL`` and nothing else. S3 has no
  such thing as a bucket without an ACL, which is why this one is derived rather than
  reported absent; the two *optional* settings below are the ones that can be absent.* **Public access block and bucket policy are the estate's posture.** The estate carries
  ``aws_bucket_postures`` (``model/storage.AwsBucketPosture``, built by
  ``estate_builder._aws_bucket_postures``) and the two settings are served from it, joined
  to the listed bucket through ``resource_uuid`` so the posture answered is the one of the
  bucket whose id the caller holds. ``GetPublicAccessBlock`` answers the four documented
  ``PublicAccessBlockConfiguration`` booleans; ``GetBucketPolicy`` answers the policy
  document as the JSON string the operation documents. A bucket the estate carries no
  posture for (the artefact bucket the uploader fills) and a bucket whose posture has no
  policy keep ``NoSuchPublicAccessBlockConfiguration`` / ``NoSuchBucketPolicy``, the two
  codes the auditing call sites branch on deliberately
  (``security.py (modulo do consumidor):218`` and ``:304``). The policy's bucket ARNs are
  rewritten from the estate's ``resource_name`` to the id the bucket is listed under, so
  the policy never names a bucket the caller cannot address.
The ACL's canonical user id is DERIVED, in the shape AWS uses: 64 hex characters, minted
with ``arns.stable_digest`` from the account so that the same account reports the same id
in the bucket owner and in every grant. ``TODO-verificar``: as with
``model/identity.capacity_reservation_id``, this is a derived id in a documented shape,
not an official AWS identifier.
"""

from __future__ import annotations

import json
from datetime import datetime

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.storage import AwsBucketPolicy, AwsBucketPosture, AwsPolicyStatement

from aws_sim import arns, ids, scope
from aws_sim.projections import sts

#: The estate ``resource_type`` this module owns.
BUCKET_TYPE = "s3_bucket"

#: Length of an AWS canonical user id (it is the full SHA-256 hex digest).
CANONICAL_USER_ID_LENGTH = 64


def buckets(estate: CanonicalEstate) -> tuple[Resource, ...]:
    """The estate's S3 bucket resources, in the order their names sort."""
    owned = (r for r in scope.resources(estate) if r.resource_type == BUCKET_TYPE)
    return tuple(sorted(owned, key=bucket_name))


def bucket_name(resource: Resource) -> str:
    """The bucket name the estate means for ``resource`` (see the module docstring)."""
    return ids.resource_id(resource)


def names(estate: CanonicalEstate) -> tuple[str, ...]:
    """Every bucket name the estate carries, deduplicated and sorted.

    Deduplication is a consequence of the names being ids rather than labels: two
    ``s3_bucket`` resources are two buckets, so their ids differ, and the same name
    appearing twice could only mean one list entry emitted twice.
    """
    return tuple(sorted({bucket_name(resource) for resource in buckets(estate)}))


def owner_accounts(estate: CanonicalEstate) -> dict[str, str]:
    """Bucket name -> the AWS account that owns it."""
    return {bucket_name(resource): resource.parent_scope_id for resource in buckets(estate)}


def creation(estate: CanonicalEstate) -> dict[str, datetime]:
    """Bucket name -> the earliest charge period the estate billed it for.

    A bucket the estate never billed is absent from the mapping, and
    :func:`aws_sim.api.s3` leaves ``CreationDate`` out rather than filling it in —
    ``scope.first_charge`` returns what the estate asserts and nothing else.
    """
    first = scope.first_charge(estate)
    return {
        bucket_name(resource): first[resource.identity.uuid]
        for resource in buckets(estate)
        if resource.identity.uuid in first
    }


def canonical_user_id(account: str) -> str:
    """The canonical user id of ``account``, in AWS's 64-hex-character shape."""
    return arns.stable_digest(f"canonical-user:{account}", length=CANONICAL_USER_ID_LENGTH)


def caller_account(estate: CanonicalEstate, authorization: str | None) -> str:
    """The account the request was signed with, or the estate's first account.

    ``authorization`` is the raw SigV4 header. A key the shim did not mint (a smoke
    request signed with anything else) decodes to nothing, and the fallback is the same
    one ``GetCallerIdentity`` uses so the two never disagree about who the caller is.
    """
    access_key = sts.parse_access_key(authorization)
    account = sts.account_from_access_key(access_key) if access_key else None
    if account is not None:
        return account
    known = sorted(scope.scope_ids(estate))
    return known[0] if known else "000000000000"


def bucket_account(estate: CanonicalEstate, bucket: str, *, fallback: str) -> str:
    """The account to name as ``bucket``'s owner, the caller's account otherwise.

    A bucket the estate carries names its own owner; the artefact bucket (the uploader's
    target) belongs to no estate account, so it borrows the caller's — the only account
    the emulator can defensibly name for it.
    """
    return owner_accounts(estate).get(bucket, fallback)


def bucket_region(estate: CanonicalEstate, bucket: str) -> str | None:
    """The Region the estate gives ``bucket``, or ``None`` when the estate does not carry it."""
    for resource in buckets(estate):
        if bucket_name(resource) == bucket:
            return resource.region_id
    return None


def posture(estate: CanonicalEstate, bucket: str) -> AwsBucketPosture | None:
    """The estate's posture of the bucket listed under the name ``bucket``, if it has one.

    The posture is keyed on the bucket resource's uuid; the listed name is the resource's id
    (see the module docstring), so the join goes through the resource and never through
    ``AwsBucketPosture.bucket_name`` (the estate's ``resource_name``, which is not addressable).
    """
    by_uuid = {item.resource_uuid: item for item in estate.aws_bucket_postures}
    for resource in buckets(estate):
        if bucket_name(resource) == bucket:
            return by_uuid.get(resource.identity.uuid)
    return None


def _principal(principals: tuple[str, ...]) -> str | dict[str, str | list[str]]:
    """The ``Principal`` element of one statement.

    The IAM policy grammar writes the anonymous principal as the scalar ``"*"`` and any other
    principal under its type key; the estate's principals are account-root ARNs, so they go
    under ``AWS`` (the key ``GetBucketPolicy``'s sample response uses), scalar when single.
    """
    if principals == ("*",):
        return "*"
    return {"AWS": principals[0] if len(principals) == 1 else list(principals)}


def _statement(statement: AwsPolicyStatement, *, estate_name: str, served_name: str) -> dict[str, object]:
    """One statement; ``Sid`` is omitted when the estate gives none (it is optional)."""
    rewritten = [
        resource.replace(f"arn:aws:s3:::{estate_name}", f"arn:aws:s3:::{served_name}")
        for resource in statement.resources
    ]
    record: dict[str, object] = {}
    if statement.sid is not None:
        record["Sid"] = statement.sid
    record["Effect"] = statement.effect
    record["Principal"] = _principal(statement.principals)
    record["Action"] = list(statement.actions) if len(statement.actions) > 1 else statement.actions[0]
    record["Resource"] = rewritten if len(rewritten) > 1 else rewritten[0]
    return record


def policy_document(policy: AwsBucketPolicy, *, estate_name: str, served_name: str) -> str:
    """The ``Policy`` string ``GetBucketPolicy`` returns: the policy document as JSON text."""
    document: dict[str, object] = {"Version": policy.version}
    if policy.policy_id is not None:
        document["Id"] = policy.policy_id
    document["Statement"] = [
        _statement(item, estate_name=estate_name, served_name=served_name) for item in policy.statements
    ]
    return json.dumps(document, separators=(",", ":"))