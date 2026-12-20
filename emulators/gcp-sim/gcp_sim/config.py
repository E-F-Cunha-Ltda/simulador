"""The gcp-sim scenario switches (SIM-AG-1b).

The gcp-sim has no settings object: every ``GCP_SIM_*`` variable it reads is read from
the environment where it is used (``fixtures.py``, ``monitoring_grpc.py``,
``routers/bigquery_proxy.py``, ``k8s_bundle.py``). This module is the one place where
the scenario switches are parsed, so the rule of the list is written once:

* the list names WHO is affected by the switch, not WHAT it does: a name that matches
  nothing is ignored by the consumer, and a duplicated name is one name;
* the order the operator wrote is kept;
* an empty list means NONE: the public scenario, the one the simulator published before
  the switches existed.

**The switches are the operator's and they are OFF by default.** They change the SCENARIO
of one cluster, never the contract of the surface: with the lists empty, every cluster
keeps the document the simulator always published.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

#: The clusters published with a PRIVATE control plane (no public endpoint).
GKE_PRIVATE_CLUSTERS = "GCP_SIM_GKE_PRIVATE_CLUSTERS"

#: The clusters published with the public IP endpoint OFF and the DNS endpoint OPEN: the
#: cluster has a route (through the DNS endpoint) and must not be called private.
GKE_DNS_ONLY_CLUSTERS = "GCP_SIM_GKE_DNS_ONLY_CLUSTERS"


def _name_list(env: Mapping[str, str], key: str) -> tuple[str, ...]:
    """A comma-separated list of names. Empty means none."""
    raw = env.get(key, "")
    items = tuple(part.strip() for part in raw.split(",") if part.strip())
    seen: dict[str, None] = {}
    for item in items:
        seen.setdefault(item, None)
    return tuple(seen)


def gke_private_clusters(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The GKE clusters published with a PRIVATE control plane (SIM-AG-1b).

    Read from the environment, and not from a settings object, because the route that
    composes the answer (``routers/container.py``) is not part of this phase's
    allowlist: the scenario is resolved where the answer is composed.
    """
    base: Mapping[str, str] = os.environ if env is None else env
    return _name_list(base, GKE_PRIVATE_CLUSTERS)


def gke_dns_only_clusters(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The GKE clusters published with the public IP OFF and the DNS endpoint OPEN.

    The variant that keeps the classification honest: a cluster without a public IP is
    not automatically a cluster without a route.
    """
    base: Mapping[str, str] = os.environ if env is None else env
    return _name_list(base, GKE_DNS_ONLY_CLUSTERS)
