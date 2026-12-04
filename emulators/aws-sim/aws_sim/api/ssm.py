"""AWS Systems Manager Run Command over JSON-1.1 (FEAT-004, A12/P7): four operations.

Target prefix ``AmazonSSM`` (read from the botocore model by :class:`json_wire.JsonWire`). Served:
``DescribeInstanceInformation``, ``DescribeDocument``, ``SendCommand`` and ``GetCommandInvocation``.

Official pages read 2026-12-04 (https://docs.aws.amazon.com/systems-manager/latest/APIReference/):
``API_SendCommand.html`` (request/response members, ``InvalidInstanceId``/``InvalidDocument`` errors, the
command starts ``Pending``) and ``API_GetCommandInvocation.html`` (``Status``, ``ResponseCode``,
``StandardOutputContent`` capped at 24 000 characters, ``StandardErrorContent`` at 8 000, ``InvalidCommandId``,
``InvocationDoesNotExist``). ``DescribeInstanceInformation`` and ``DescribeDocument`` follow the same API
reference (``InstanceInformationList``/``PingStatus``; ``Document.Name``/``DefaultVersion``).

**No script is executed.** The simulator has no node. It recognises the two programs CloudPilot sends and
produces what they print by GETting the seeded cluster's apiserver itself (option (a) of the investigation,
section 8), so the SSM answer equals the direct read:

* ``AWS-RunShellScript`` carrying the Karpenter CRD script (``addons/karpenter/ssm_script.py``): prints ONE
  JSON ``{api_version, nodepools, nodeclaims, nodeclasses}`` with the raw lists;
* the ``cloudpilot-k8s-read`` document with ``readSet=karpenter``: the compacted payload split in
  ``--- cloudpilot part N/M ---`` parts (``infra/ssm/cloudpilot-k8s-read.yaml``).

Every other program or read set finishes ``Failed`` (``ResponseCode`` 2, a reason on stderr): it is a declared
gap, never an invented answer. The bearer token and the CA the caller sends are ignored (the simulator uses the
mounted files) and are **never stored or echoed**.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from collections import OrderedDict
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import json_wire, k8s_bundle, k8s_reader, paging, ssm_node
from aws_sim.json_wire import JsonApiError

WIRE = json_wire.JsonWire("ssm")

_ACTIONS: frozenset[str] = frozenset(
    {"DescribeInstanceInformation", "DescribeDocument", "SendCommand", "GetCommandInvocation"}
)

RUN_SHELL_SCRIPT = "AWS-RunShellScript"
CLOUDPILOT_DOCUMENT = "cloudpilot-k8s-read"
DOCUMENT_VERSION = "1"

DEFAULT_PAGE = 10  # DescribeInstanceInformation: "10 items when the caller asks for nothing" (CloudPilot target_node.py)
MAX_PAGE = 50
STDOUT_LIMIT = 24000
STDERR_LIMIT = 8000
DEFAULT_PART_BYTES = 20000
MAX_COMMANDS = 256  # invocations kept in memory, oldest dropped first

_INSTANCE_ID = re.compile(r"(^i-(\w{8}|\w{17})$)|(^mi-\w{17}$)")
_SCRIPT_URL = re.compile(r'"https?://[^/"]+(?P<path>/apis?/[^"]*)" -o "\$OUT_DIR/(?P<name>\w+)\.json"')

#: ``CommandId`` -> {instance id -> invocation}. Process-local, bounded.
_COMMANDS: OrderedDict[str, dict[str, dict[str, Any]]] = OrderedDict()


def supported_actions() -> tuple[str, ...]:
    return tuple(sorted(_ACTIONS))


def _clip(text: str, limit: int) -> str:
    return text[:limit]


# ---------------------------------------------------------------------------
# programs
# ---------------------------------------------------------------------------


def _legacy_karpenter_script(script: str) -> str:
    """Run the Karpenter CRD script's reads: the one JSON document it prints."""
    reads = {m.group("name"): m.group("path") for m in _SCRIPT_URL.finditer(script)}
    payload: dict[str, Any] = {"api_version": "v1"}
    for name in ("nodepools", "nodeclaims", "nodeclasses"):
        path = reads.get(name)
        try:
            if path is None:
                raise k8s_reader.ReadError("path missing")
            payload[name] = k8s_reader.get_list(path)
        except k8s_reader.ReadError:
            if name != "nodeclasses":  # curl --fail on the required reads: the script exits non-zero
                raise
            payload[name] = {"items": []}  # the optional read keeps whatever the script could parse
    return json.dumps(payload, separators=(",", ":"))


_NODE_CLAIM_LABEL_KEYS = (
    "karpenter.sh/nodepool",
    "karpenter.sh/capacity-type",
    "node.kubernetes.io/instance-type",
    "topology.kubernetes.io/zone",
    "kubernetes.io/arch",
    "kubernetes.io/hostname",
)
_NODE_CLASS_LABEL_KEYS = (
    "karpenter.sh/capacity-type",
    "kubernetes.io/arch",
    "kubernetes.io/os",
    "node.kubernetes.io/instance-type",
    "topology.kubernetes.io/zone",
)
_KARPENTER_READS = (
    ("nodepools", "/apis/karpenter.sh/v1/nodepools"),
    ("nodeclaims", "/apis/karpenter.sh/v1/nodeclaims"),
    ("nodeclasses", "/apis/karpenter.k8s.aws/v1/ec2nodeclasses"),
)


def _kept_labels(labels: Any, keys: tuple[str, ...]) -> dict[str, str]:
    kept: dict[str, str] = {}
    for key in keys:
        value = str((labels or {}).get(key) or "").strip()
        if value:
            kept[key] = value
    return kept


def _compact_nodepool(item: dict[str, Any]) -> dict[str, Any]:
    spec = item.get("spec") or {}
    status = item.get("status") or {}
    template_spec = (spec.get("template") or {}).get("spec") or {}
    disruption = spec.get("disruption") or {}
    limits = spec.get("limits") or {}
    node_class = template_spec.get("nodeClassRef") or {}
    return {
        "apiVersion": item.get("apiVersion"),
        "metadata": {"name": (item.get("metadata") or {}).get("name")},
        "spec": {
            "limits": {"cpu": limits.get("cpu"), "memory": limits.get("memory")},
            "disruption": {
                "consolidationPolicy": disruption.get("consolidationPolicy"),
                "consolidateAfter": disruption.get("consolidateAfter"),
                "budgets": [
                    {
                        "nodes": b.get("nodes"),
                        "schedule": b.get("schedule"),
                        "duration": b.get("duration"),
                        "reasons": list(b.get("reasons") or []),
                    }
                    for b in disruption.get("budgets") or []
                    if isinstance(b, dict)
                ],
            },
            "template": {
                "spec": {
                    "requirements": [
                        {"key": r.get("key"), "operator": r.get("operator"), "values": list(r.get("values") or [])}
                        for r in template_spec.get("requirements") or []
                        if isinstance(r, dict)
                    ],
                    "nodeClassRef": {
                        "kind": node_class.get("kind"),
                        "name": node_class.get("name"),
                        "group": node_class.get("group"),
                    },
                    "expireAfter": template_spec.get("expireAfter"),
                }
            },
            "expireAfter": spec.get("expireAfter"),
            "weight": spec.get("weight"),
        },
        "status": {"resources": status.get("resources"), "conditions": status.get("conditions")},
    }


def _compact_nodeclaim(item: dict[str, Any]) -> dict[str, Any]:
    metadata = item.get("metadata") or {}
    return {
        "apiVersion": item.get("apiVersion"),
        "metadata": {
            "name": metadata.get("name"),
            "namespace": metadata.get("namespace"),
            "creationTimestamp": metadata.get("creationTimestamp"),
            "labels": _kept_labels(metadata.get("labels"), _NODE_CLAIM_LABEL_KEYS),
        },
        "status": {"conditions": (item.get("status") or {}).get("conditions") or []},
    }


def _compact_nodeclass(item: dict[str, Any]) -> dict[str, Any]:
    metadata = item.get("metadata") or {}
    return {
        "apiVersion": item.get("apiVersion"),
        "metadata": {
            "name": metadata.get("name"),
            "labels": _kept_labels(metadata.get("labels"), _NODE_CLASS_LABEL_KEYS),
        },
    }


_COMPACTORS = {
    "nodepools": _compact_nodepool,
    "nodeclaims": _compact_nodeclaim,
    "nodeclasses": _compact_nodeclass,
}


def _document_karpenter(max_part_bytes: int) -> str:
    """The ``karpenter`` read set of the CloudPilot document, rendered in parts."""
    payload: dict[str, Any] = {
        "read_set": "karpenter",
        "status": "ok",
        "api_version": "v1",
        "nodepools": {"items": []},
        "nodeclaims": {"items": []},
        "nodeclasses": {"items": []},
    }
    failed: list[str] = []
    for name, path in _KARPENTER_READS:
        try:
            items = k8s_reader.get_list(path)["items"]
        except k8s_reader.ReadError:
            failed.append(name)
            continue
        payload[name] = {"items": [_COMPACTORS[name](item) for item in items if isinstance(item, dict)]}
    required_failed = [n for n in ("nodepools", "nodeclaims") if n in failed]
    if required_failed:
        payload["status"] = "partial" if len(required_failed) < 2 else "blocked"
        if payload["status"] == "blocked":
            payload["reason"] = "cluster_read_failed"
    answer = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    parts = [answer[i : i + max_part_bytes] for i in range(0, len(answer), max_part_bytes)] or [""]
    rendered: list[str] = []
    for index, part in enumerate(parts, start=1):
        rendered.append(f"--- cloudpilot part {index}/{len(parts)} ---")
        rendered.append(part)
    return "\n".join(rendered) + "\n"


def _first(parameters: dict[str, Any], key: str) -> str:
    return str((parameters.get(key) or [""])[0])


#: The values the CloudPilot fallback renders into its copy of the document's shell wrapper.
_RENDERED = {
    "read_set": re.compile(r"CLOUDPILOT_READ_SET='(?P<v>[a-z]+)'"),
    "metrics_target": re.compile(r"CLOUDPILOT_METRICS_TARGET='(?P<v>[0-9.:]*)'"),
    "service_ref": re.compile(r"CLOUDPILOT_KARPENTER_SERVICE_REF='(?P<v>[a-z0-9/-]*)'"),
    "credential": re.compile(r"printf '%s' '(?P<v>k8s-aws-v1\.[A-Za-z0-9_-]+)' > \"\$WORK_DIR/credential\""),
}


def _run_fallback_program(script: str) -> tuple[str, str, int]:
    """CloudPilot's AWS-RunShellScript fallback: its rendered copy of the document, run like the document."""
    values = {key: (m.group("v") if (m := pattern.search(script)) else "") for key, pattern in _RENDERED.items()}
    return ssm_node.run(
        values["read_set"], credential=values["credential"], max_part_bytes=DEFAULT_PART_BYTES,
        metrics_target=values["metrics_target"], service_ref=values["service_ref"],
    )


def _run(document_name: str, parameters: dict[str, Any]) -> tuple[str, str, int]:
    """Produce ``(stdout, stderr, response_code)`` for one program. Never executes the caller's text."""
    name = document_name.rsplit("/", 1)[-1]
    try:
        if name == RUN_SHELL_SCRIPT:
            commands = parameters.get("commands") or [""]
            script = str(commands[0])
            if ssm_node.is_document_program(script):
                return _run_fallback_program(script)
            if "/apis/karpenter.sh/" in script and "nodeclaims" in script:
                return _legacy_karpenter_script(script), "", 0
            return "", "this script is not served by the simulator\n", 2
        if name == CLOUDPILOT_DOCUMENT:
            read_set = str((parameters.get("readSet") or [""])[0])
            part_bytes = int((parameters.get("maxPartBytes") or [DEFAULT_PART_BYTES])[0])
            if read_set == "karpenter" and not ssm_node.configured():
                return _document_karpenter(part_bytes), "", 0
            if ssm_node.configured():
                # FEAT-006: every read set (ops, nodes, karpenter, metrics, consolidation) is answered by the
                # document's OWN program run on the simulated node (aws_sim.ssm_node).
                return ssm_node.run(
                    read_set,
                    credential=_first(parameters, "credential"),
                    max_part_bytes=part_bytes,
                    metrics_target=_first(parameters, "metricsTarget"),
                    service_ref=_first(parameters, "karpenterServiceRef"),
                )
            return "", f"read set {read_set!r} is not served by the simulator\n", 2
    except k8s_reader.ReadError as exc:
        return "", f"cluster read failed: {exc}\n", 1
    except (ValueError, TypeError):
        return "", "invalid parameters\n", 2
    return "", "document not served by the simulator\n", 2


# ---------------------------------------------------------------------------
# operations
# ---------------------------------------------------------------------------


def _seeded() -> k8s_bundle.SeededCluster:
    cluster = k8s_bundle.active()
    if cluster is None:
        raise JsonApiError("InvalidInstanceId", "No managed node is registered.")
    return cluster


def _describe_instance_information(body: dict[str, Any]) -> dict[str, Any]:
    cluster = k8s_bundle.active()
    wanted: set[str] | None = None
    for item in body.get("Filters") or []:
        if item.get("Key") == "InstanceIds":
            wanted = set(item.get("Values") or [])
    size = body.get("MaxResults", DEFAULT_PAGE)
    if isinstance(size, bool) or not isinstance(size, int) or not 5 <= size <= MAX_PAGE:
        raise JsonApiError("ValidationException", "MaxResults must be 5 to 50.")
    rows = [
        {
            "InstanceId": node.instance_id,
            "PingStatus": "Online",
            "PlatformType": "Linux",
            "ResourceType": "EC2Instance",
            "IPAddress": node.private_ip,
            "ComputerName": node.private_dns_name,
        }
        for node in (cluster.nodes if cluster else ())
        if wanted is None or node.instance_id in wanted
    ]
    try:
        chunk, token = paging.page(rows, size, body.get("NextToken") or None)
    except paging.InvalidToken as exc:
        raise JsonApiError("InvalidNextToken", "The specified token is not valid.") from exc
    result: dict[str, Any] = {"InstanceInformationList": chunk}
    if token is not None:
        result["NextToken"] = token
    return result


def _served_document(name: str) -> bool:
    short = name.rsplit("/", 1)[-1]
    return short in (RUN_SHELL_SCRIPT, CLOUDPILOT_DOCUMENT)


def _describe_document(body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("Name") or "")
    if not name or not _served_document(name):
        raise JsonApiError("InvalidDocument", "The specified document does not exist.")
    return {
        "Document": {
            "Name": name.rsplit("/", 1)[-1],
            "DocumentVersion": DOCUMENT_VERSION,
            "DefaultVersion": DOCUMENT_VERSION,
            "Status": "Active",
            "DocumentType": "Command",
        }
    }


def _send_command(body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("DocumentName") or "")
    if not name:
        raise JsonApiError("ValidationException", "DocumentName is required.")
    if not _served_document(name):
        raise JsonApiError("InvalidDocument", "The specified document does not exist.")
    instance_ids = [str(i) for i in body.get("InstanceIds") or []]
    if not instance_ids:
        for target in body.get("Targets") or []:
            if target.get("Key") == "InstanceIds":
                instance_ids.extend(str(v) for v in target.get("Values") or [])
    known = set(_seeded().instance_ids())
    for instance_id in instance_ids:
        if not _INSTANCE_ID.match(instance_id) or instance_id not in known:
            raise JsonApiError("InvalidInstanceId", f"Instances not in a valid state for account: {instance_id}")
    if not instance_ids:
        raise JsonApiError("ValidationException", "InstanceIds or Targets is required.")
    parameters = body.get("Parameters") or {}
    stdout, stderr, code = _run(name, parameters)
    # The id is derived from the request WITHOUT the parameters, which carry the bearer token.
    digest = hashlib.sha256(json.dumps([name, instance_ids, time.time_ns()]).encode()).hexdigest()
    command_id = str(uuid.UUID(digest[:32]))
    ok = code == 0
    now = time.time()
    invocation = {
        "CommandId": command_id,
        "DocumentName": name.rsplit("/", 1)[-1],
        "DocumentVersion": str(body.get("DocumentVersion") or ""),
        "PluginName": "cloudpilotRead" if name.endswith(CLOUDPILOT_DOCUMENT) else "aws:runShellScript",
        "ResponseCode": code,
        "StandardOutputContent": _clip(stdout, STDOUT_LIMIT),
        "StandardErrorContent": _clip(stderr, STDERR_LIMIT),
        "StandardOutputUrl": "",
        "StandardErrorUrl": "",
        "Status": "Success" if ok else "Failed",
        "StatusDetails": "Success" if ok else "Failed",
        "Comment": str(body.get("Comment") or ""),
        "ExecutionStartDateTime": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now)),
        "ExecutionEndDateTime": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now)),
        "ExecutionElapsedTime": "PT0S",
    }
    _COMMANDS[command_id] = {instance_id: {**invocation, "InstanceId": instance_id} for instance_id in instance_ids}
    while len(_COMMANDS) > MAX_COMMANDS:
        _COMMANDS.popitem(last=False)
    return {
        "Command": {
            "CommandId": command_id,
            "DocumentName": invocation["DocumentName"],
            "DocumentVersion": invocation["DocumentVersion"],
            "Comment": invocation["Comment"],
            "InstanceIds": instance_ids,
            "RequestedDateTime": now,
            "ExpiresAfter": now + 3600,
            "Status": "Pending",
            "StatusDetails": "Pending",
            "TargetCount": len(instance_ids),
            "CompletedCount": 0,
            "ErrorCount": 0,
            "DeliveryTimedOutCount": 0,
        }
    }


def _get_command_invocation(body: dict[str, Any]) -> dict[str, Any]:
    command_id = str(body.get("CommandId") or "")
    instance_id = str(body.get("InstanceId") or "")
    if not command_id or not instance_id:
        raise JsonApiError("ValidationException", "CommandId and InstanceId are required.")
    invocations = _COMMANDS.get(command_id)
    if invocations is None:
        raise JsonApiError("InvalidCommandId", "The specified command ID is not valid.")
    invocation = invocations.get(instance_id)
    if invocation is None:
        raise JsonApiError("InvocationDoesNotExist", "The command and instance did not match any invocation.")
    return dict(invocation)


def dispatch(estate: CanonicalEstate, operation: str, body: dict[str, Any]) -> dict[str, Any]:
    if operation == "DescribeInstanceInformation":
        return _describe_instance_information(body)
    if operation == "DescribeDocument":
        return _describe_document(body)
    if operation == "SendCommand":
        return _send_command(body)
    if operation == "GetCommandInvocation":
        return _get_command_invocation(body)
    raise JsonApiError(
        "UnknownOperationException",
        f"Operation {operation} is not served by the SSM simulator. Supported: {', '.join(supported_actions())}.",
    )


def render(estate: CanonicalEstate, target: str | None, body: dict[str, Any]) -> str:
    operation = WIRE.operation_for_target(target)
    if operation is None:
        raise JsonApiError("UnknownOperationException", f"Target {target!r} is not served.")
    return WIRE.render_result(dispatch(estate, operation, body))
