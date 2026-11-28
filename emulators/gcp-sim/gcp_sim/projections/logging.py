"""The Cloud Logging projection: the estate's VPC Flow Logs as ``LogEntry`` objects.

WHY THE CLOUD LOGGING API IS THE SURFACE
----------------------------------------
``specs/gcp/vpc-flow-logs-bigquery.schema.json`` declares the **native** destination of
the VPC Flow Logs to be Cloud Logging -- "This data is then sent to Logging in the Google
Cloud project of the VPC network that reported the flow"
(https://docs.cloud.google.com/vpc/docs/flow-logs, consulted 2026-11-27) -- and records
that BigQuery is reached from there by two documented and DISTINCT mechanisms: a sink to a
BigQuery dataset with WRITE ENABLED, and a read-only LINKED dataset. Neither of them is a
table this simulator writes, so what a consumer can actually read is the Cloud Logging
API, and this module produces what that API publishes.

THE ENTRIES ARE THE ESTATE'S FLOW LOGS -- NOT A VERSION OF THEM
---------------------------------------------------------------
The payload of an entry is the record the GENERATOR renders
(``tools/synthetic_clouds/render/gcp_flow_logs.py``): the same projection of the same
canonical ``NetworkFlow``, over the same estate. The renderer is **called** here, not
copied, so the entry cannot drift from the artifact the fidelity tests check. A record
the estate cannot place is NOT published -- see :func:`entry`.

WHAT AN ENTRY PUBLISHES, AND WHY IT IS EXACTLY THAT
----------------------------------------------------
``LogEntry`` publishes twenty-odd members
(https://docs.cloud.google.com/logging/docs/reference/v2/rest/v2/LogEntry); this
projection publishes six:

* ``logName`` -- the name of the log the entry belongs to. The flow logs of a subnet
  live in the ``compute.googleapis.com/vpc_flows`` log: "The
  ``compute.googleapis.com/vpc_flows`` log collects log entries for subnets"
  (https://docs.cloud.google.com/vpc/docs/access-flow-logs). The other flow log,
  ``networkmanagement.googleapis.com/vpc_flows``, belongs to the VPC-Flow-Logs
  *configuration* managed by the Network Management API, and the estate models no such
  configuration -- so the subnet log is the one this emulator publishes.
* ``resource`` -- the monitored resource that produced the entry: the reporting subnet
  (``gce_subnetwork``; labels ``project_id``, ``subnetwork_id``, ``subnetwork_name``,
  ``location`` -- https://docs.cloud.google.com/logging/docs/api/v2/resource-list).
* ``timestamp`` / ``receiveTimestamp`` -- the instant the aggregated record closed. See
  "THE TIMESTAMP" below.
* ``insertId`` -- the opaque unique identifier the API assigns when the writer omits it
  ("If the insertId is omitted when writing a log entry, the Logging API assigns its own
  unique identifier in this field").
* ``jsonPayload`` -- the record itself, in the nesting the official queries read
  (``jsonPayload.connection.dest_ip``, ``jsonPayload.src_vpc.vpc_name`` --
  https://docs.cloud.google.com/vpc/docs/access-flow-logs).

Every other published member is ABSENT, and each absence is the estate's silence or the
record's:

* ``severity`` -- the record format publishes no severity, and the member is optional.
* ``labels`` -- the official page says the flow-log labels (``target_resource_name`` and
  the configuration name) "are available only in the networkmanagement.googleapis.com/vpc_flows
  log"; the subnet log carries none.
* ``httpRequest``, ``operation``, ``trace``, ``spanId``, ``sourceLocation``, ``metadata``,
  ``errorGroups``, ``apphub*``, ``otel``, ``protoPayload``, ``textPayload`` -- the flow
  log record has no such member, and the payload is a ``jsonPayload``.

THE TIMESTAMP
-------------
The record publishes TWO instants of its own -- ``start_time`` ("Timestamp of the first
observed packet during the aggregated time interval") and ``end_time`` ("Timestamp of the
last observed packet during the aggregated time interval") -- and the entry's timestamp is
the ``end_time``: the flow-log pipeline aggregates first and writes to Logging afterwards
("Aggregation. Information for sampled packets is aggregated over a configurable
aggregation interval to produce a flow log entry" ... "Write to Logging. The final log
entries are written to Cloud Logging", https://docs.cloud.google.com/vpc/docs/flow-logs),
so the record does not exist before its window closes.

``receiveTimestamp`` carries the SAME instant: the simulator has no ingestion clock of
its own, and inventing a lag between the event and its ingestion would be inventing a
timestamp. A capture of a real entry shows the same equality ("receiveTimestamp":
"2019-06-14T03:50:10.845445834Z", "timestamp": "2019-06-14T03:50:10.845445834Z" --
https://github.com/elastic/beats/blob/v7.0.68/x-pack/filebeat/module/googlecloud/vpcflow/test/vpc-flow-log-entries.json.log,
consulted 2026-11-27; third-party capture, cited as non-normative corroboration).

WHAT IS NOT IN THE PAYLOAD
--------------------------
A path the estate does not fill is NOT published. The metadata annotations are optional
("If you select no metadata, this omits all metadata fields" --
https://docs.cloud.google.com/vpc/docs/about-flow-logs-records#metadata_annotations), so
the payload carries the annotations the estate actually has and not 181 keys of which
most are empty.

ONE RESIDUAL, DECLARED
----------------------
The ``gce_subnetwork`` descriptor publishes FOUR labels, and the estate models THREE of
them: ``project_id`` and ``subnetwork_name`` come from the reporting subnet, ``location``
is the region of that subnet. ``subnetwork_id`` is "the unique numerical identifier of
the subnetwork" and the estate does not model it -- the canonical network segment carries
the subnet's PATH, not its number. A number invented here would be a value nothing in the
estate supports, so the label is left out and the gap is declared here.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from tools.synthetic_clouds.fidelity.artifacts import is_empty_value
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render.gcp_flow_logs import GcpFlowLogsRenderer

#: The log id of the subnet flow logs, URL-encoded the way the API spells it
#: ("[LOG_ID] must be URL-encoded within logName").
LOG_ID = "compute.googleapis.com%2Fvpc_flows"

#: The monitored resource of a subnet flow log entry.
MONITORED_RESOURCE_TYPE = "gce_subnetwork"

#: The record's ``reporter`` value -> the prefix of the side that reported the flow.
#: The record format publishes ``reporter`` as "The side that reported the flow", with
#: ``SRC``/``DEST`` for VMs and serverless endpoints.
_REPORTING_SIDE = {"SRC": "src", "DEST": "dest"}


def log_name(project: str) -> str:
    """The name of one project's flow log, as the API spells it."""
    return f"projects/{project}/logs/{LOG_ID}"


def project_of(entry: Mapping[str, Any]) -> str:
    """The project an entry belongs to, read off its ``logName``."""
    name = str(entry.get("logName") or "")
    parts = name.split("/")
    return parts[1] if len(parts) > 1 and parts[0] == "projects" else ""


def _payload(record: Mapping[str, Any]) -> dict[str, Any]:
    """The record's fields that carry a value, nested the way a query reads them.

    The generator's artifact carries the 181 documented paths FLATTENED
    (``connection.src_ip``) with the containers empty; the Logging payload is the same
    record read the way the official queries read it -- ``jsonPayload.connection.dest_ip``,
    ``jsonPayload.src_vpc.vpc_name``
    (https://docs.cloud.google.com/vpc/docs/access-flow-logs).

    A path with no value is NOT published: the metadata annotations are optional, so an
    entry carries the annotations the estate actually has and not 181 keys of which most
    are empty. "Empty" is the project's own notion (``fidelity.artifacts.is_empty_value``:
    ``None``, the empty string, the empty list and the empty object are absence; zero and
    false are values).
    """
    payload: dict[str, Any] = {}
    for path, value in record.items():
        if is_empty_value(value):
            continue
        parts = path.split(".")
        node = payload
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        leaf = parts[-1]
        current = node.get(leaf)
        if isinstance(current, dict) and isinstance(value, dict):
            current.update(value)
        else:
            node[leaf] = value
    return payload


def _insert_id(name: str, timestamp: str, payload: Mapping[str, Any]) -> str:
    """The opaque unique identifier of one entry.

    The API assigns one when the writer omits it, and uses it to order the entries that
    share a log name and a timestamp ("In queries, the insertId is also used to order log
    entries that have the same logName and timestamp values"). The simulator derives it
    from the entry's own content, so it is stable across calls and across restarts --
    which is what the contract asks of a published identifier.
    """
    material = json.dumps(
        {"logName": name, "timestamp": timestamp, "jsonPayload": payload},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def entry(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """One ``LogEntry`` for one flow record; ``None`` when the estate cannot place it.

    The log belongs to the project of the REPORTING VPC network ("VPC Flow Logs writes
    logs to the project of the reporting VPC network",
    https://docs.cloud.google.com/vpc/docs/flow-logs), and the record says which side
    reported (``reporter``). The monitored resource is that side's subnet.

    A record whose reporting side carries no VPC in the estate has no project and no
    subnet: there is no source for that entry, so it is NOT published.
    """
    side = _REPORTING_SIDE.get(str(record.get("reporter") or ""))
    if side is None:
        return None
    project = str(record.get(f"{side}_vpc.project_id") or "")
    if not project:
        return None
    payload = _payload(record)
    timestamp = str(record.get("end_time") or "")
    name = log_name(project)
    return {
        "logName": name,
        "resource": {
            "type": MONITORED_RESOURCE_TYPE,
            "labels": {
                "project_id": project,
                "subnetwork_name": str(record.get(f"{side}_vpc.subnetwork_name") or ""),
                "location": str(record.get(f"{side}_vpc.subnetwork_region") or ""),
            },
        },
        "timestamp": timestamp,
        "receiveTimestamp": timestamp,
        "insertId": _insert_id(name, timestamp, payload),
        "jsonPayload": payload,
    }


def entries_from_records(records: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
    """One entry per record the estate can place, in the records' own order."""
    published = (entry(record) for record in records)
    return tuple(item for item in published if item is not None)


def entries(estate: CanonicalEstate) -> tuple[dict[str, Any], ...]:
    """The estate's flow logs as log entries.

    The records come from the GENERATOR's renderer, so the entries are the same events
    the artifact carries -- not a second, looser version of them.
    """
    return entries_from_records(GcpFlowLogsRenderer().build_records(estate))
