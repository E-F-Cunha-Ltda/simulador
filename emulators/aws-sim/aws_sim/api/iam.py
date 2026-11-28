"""IAM over the Query protocol: the account credential report.

Two operations, both what FinOps IAM check calls (``security (modulo do consumidor)``):

* ``GenerateCredentialReport`` -> ``COMPLETE``. The real service generates
  asynchronously and answers ``STARTED`` while it works, but a **frozen estate has
  nothing to compute**: answering ``STARTED`` would send every caller into a polling
  loop for a report that already exists, and it would need mutable state to ever finish
  — the one thing this emulator deliberately does not have.
* ``GetCredentialReport`` -> the CSV for the **calling account**, decoded from the
  caller's own access key the way ``sts.GetCallerIdentity`` does. The report is
  per-account, so reading the account from the request (rather than reporting the whole
  estate) keeps the emulator's one account-from-credential rule in the one place it
  already lives.

``authorization`` is threaded in rather than read from the raw request, so the whole
protocol path stays testable without HTTP.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import _aws_read_api as read_api

from aws_sim import query_xml
from aws_sim.api.cloudformation import (
    CODE_INVALID_ACTION,
    CODE_INVALID_PARAMETER,
    CODE_MISSING_PARAMETER,
    AwsApiError,
)
from aws_sim.projections import iam, sts

WIRE = query_xml.IAM

#: The report is ready from the first call; see the module docstring.
STATE_COMPLETE = "COMPLETE"

_ACTIONS: frozenset[str] = frozenset(
    {
        "GenerateCredentialReport",
        "GetCredentialReport",
        "ListUsers",
        "GetLoginProfile",
        "ListMFADevices",
    }
)
#: IAM's own code for "that user has no login profile / does not exist" (HTTP 404, per the page).
CODE_NO_SUCH_ENTITY = "NoSuchEntity"


def supported_actions() -> tuple[str, ...]:
    """The actions this slice answers, sorted. Used by tests and by ``InvalidAction``."""
    return tuple(sorted(_ACTIONS))


def account_for(estate: CanonicalEstate, authorization: str | None) -> str:
    """The account the request speaks for, decoded from its SigV4 credential."""
    access_key = sts.parse_access_key(authorization)
    account = sts.account_from_access_key(access_key) if access_key else None
    return account or iam.covered_account(estate, "")


def _account_users(estate: CanonicalEstate, account: str) -> dict[str, Any]:
    """The account's IAM users by name (the model's users, the credential-report renderer's too)."""
    return {user.user_name: user for acct, user in read_api.iam_users(estate) if acct == account}


def _named_user(estate: CanonicalEstate, account: str, form: Mapping[str, str]) -> Any:
    """The user named by ``UserName``; ``NoSuchEntity`` (404) when the account has none."""
    name = form.get("UserName", "").strip()
    if not name:
        # The real call defaults to the signing principal, which the estate does not model.
        raise AwsApiError(CODE_MISSING_PARAMETER, "UserName is required for this operation.")
    user = _account_users(estate, account).get(name)
    if user is None:
        raise AwsApiError(CODE_NO_SUCH_ENTITY, f"The user with name {name} cannot be found.", 404)
    return user


def _list_users(estate: CanonicalEstate, account: str, form: Mapping[str, str]) -> dict[str, Any]:
    prefix = form.get("PathPrefix", "/").strip() or "/"
    users = [
        read_api.list_user_record(user)
        for user in _account_users(estate, account).values()
        if user.path.startswith(prefix)
    ]
    return {"Users": users, "IsTruncated": False}


def _get_login_profile(estate: CanonicalEstate, account: str, form: Mapping[str, str]) -> dict[str, Any]:
    user = _named_user(estate, account, form)
    profile = read_api.login_profile_record(user)
    if profile is None:
        raise AwsApiError(CODE_NO_SUCH_ENTITY, f"Login Profile for User {user.user_name} cannot be found.", 404)
    return {"LoginProfile": profile}


def _list_mfa_devices(estate: CanonicalEstate, account: str, form: Mapping[str, str]) -> dict[str, Any]:
    user = _named_user(estate, account, form)
    return {"MFADevices": read_api.mfa_device_records(user), "IsTruncated": False}


def dispatch_form(
    estate: CanonicalEstate,
    region: str,
    form: Mapping[str, str],
    *,
    authorization: str | None,
) -> str:
    """Answer one IAM Query-protocol request, returning the XML body."""
    action = form.get("Action", "").strip()
    if not action:
        raise AwsApiError(CODE_MISSING_PARAMETER, "Action is required.")

    version = form.get("Version", "").strip()
    if version != WIRE.api_version():
        raise AwsApiError(
            CODE_INVALID_PARAMETER,
            f"Version {version!r} is not supported; expected {WIRE.api_version()!r}.",
        )

    account = account_for(estate, authorization)
    if action == "GenerateCredentialReport":
        result: dict[str, Any] = {
            "State": STATE_COMPLETE,
            "Description": (
                f"Credential report for account {account} is ready "
                f"({len(iam.users(estate, account))} user rows)."
            ),
        }
    elif action == "GetCredentialReport":
        result = iam.report(estate, account)
    elif action == "ListUsers":
        result = _list_users(estate, account, form)
    elif action == "GetLoginProfile":
        result = _get_login_profile(estate, account, form)
    elif action == "ListMFADevices":
        result = _list_mfa_devices(estate, account, form)
    else:
        raise AwsApiError(
            CODE_INVALID_ACTION,
            f"Action {action} is not served by the IAM simulator. Supported: {', '.join(supported_actions())}.",
        )

    return WIRE.render_result(action, result, f"synth-{uuid.uuid4().hex[:8]}")
