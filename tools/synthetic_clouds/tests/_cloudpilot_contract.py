"""Shared checks for the per-read consumer-contract tests (FEAT-004).

One :class:`Contract` per row of ``fidelity/cloudpilot_reads.READS`` that is ``covered`` or
``partial``. It is a **pinned fixture**: the names CloudPilot reads from the response, copied
from the cited ``backend/app/...:line`` (``READS[i].cloudpilot_ref``). Three checks fire for each:

* **Shape** -- the emulator's answer carries every pinned key (``keys``) on its first item and
  the container the consumer iterates (``root``), and the keys the consumer reads but the
  Simulador deliberately does not publish (``absent``, always ``partial`` rows) are really absent.
* **Status** -- the declared status in ``READS`` equals what the contract measures: a
  ``covered`` row has no ``absent``/``empty`` declaration, a ``partial`` row has at least one.
  A row cannot drift from the table without a test failing.
* **Drift** -- when CloudPilot is present, every pinned key string still occurs in the cited
  file, so a rename on the consumer side fails here instead of silently voiding the pin.

Nothing is invented: a key the consumer reads and the Simulador cannot source stays ``absent``
with the reason in ``READS`` (and the spec's ``unverified``).
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from tools.synthetic_clouds.fidelity import cloudpilot_reads as reads
from tools.synthetic_clouds.tests import _cloudpilot_loader as cp

_BY_ID = {read.id: read for read in reads.READS}


@dataclass(frozen=True)
class Contract:
    """What CloudPilot reads from one response, pinned from its source."""

    row: str
    #: Dotted path to the list (or dict) the consumer iterates; ``""`` = the payload itself.
    root: str
    #: Keys the consumer reads on each item (or on the dict when ``root`` is a dict).
    keys: tuple[str, ...] = ()
    #: Keys the consumer reads that the Simulador does NOT publish (``partial`` rows).
    absent: tuple[str, ...] = ()
    #: The container is empty by design (no estate source); the envelope is contract-correct.
    empty: bool = False
    #: Consumer-side tokens (SDK attribute names) to grep in the cited file when ``keys`` are
    #: wire names the Python SDK renames (``vmSize`` -> ``vm_size``). Empty = grep ``keys``/``absent``.
    pins: tuple[str, ...] = ()
    #: CloudPilot file (``backend/app/...``) that reads the keys when it is not the row's cited file.
    source: str = ""
    #: Nested list keys to descend before taking the first item (``Reservations`` -> ``Instances``).
    flatten: tuple[str, ...] = ()


def _walk(payload: Any, dotted: str) -> Any:
    node = payload
    for part in filter(None, dotted.split(".")):
        node = node[part] if isinstance(node, dict) else None
        if node is None:
            return None
    return node


def _has(item: Any, dotted: str) -> bool:
    """True when the dotted path exists on ``item`` (``properties.hardwareProfile.vmSize``)."""
    node = item
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def _first_item(container: Any, flatten: tuple[str, ...]) -> Any:
    if isinstance(container, dict):
        return container
    if isinstance(container, list):
        items: Iterable[Any] = container
        for key in flatten:
            items = [inner for item in items for inner in item.get(key, [])]
        return next(iter(items), None)
    return None


def check(contract: Contract, payload: Any) -> None:
    """Assert ``payload`` honours ``contract`` and that the contract equals the table's status."""
    read = _BY_ID[contract.row]
    assert read.status in (reads.STATUS_COVERED, reads.STATUS_PARTIAL), contract.row
    if read.status == reads.STATUS_COVERED:
        assert not contract.absent and not contract.empty, f"{contract.row}: covered cannot declare gaps"
    else:
        assert contract.absent or contract.empty, f"{contract.row}: partial must declare its gap"
    container = _walk(payload, contract.root)
    assert container is not None, f"{contract.row}: container {contract.root!r} missing from the answer"
    if contract.empty:
        assert container in ([], {}), f"{contract.row}: expected the contract-correct empty answer"
        return
    item = _first_item(container, contract.flatten)
    assert item is not None, f"{contract.row}: {contract.root!r} is empty -- the estate should serve data"
    for key in contract.keys:
        assert _has(item, key), f"{contract.row}: consumer reads {key!r} but the answer lacks it"
    for key in contract.absent:
        assert not _has(item, key), f"{contract.row}: {key!r} is now published; promote the row"


def check_pins(contract: Contract) -> None:
    """Drift: every pinned key string still occurs in the CloudPilot file the row cites."""
    read = _BY_ID[contract.row]
    rel = read.cloudpilot_ref.rpartition(":")[0]
    text = "\n".join(cp.cloudpilot_text(contract.source or rel))
    tokens = contract.pins or tuple(key.rpartition(".")[2] for key in (*contract.keys, *contract.absent))
    missing = [key for key in tokens if key not in text]
    assert not missing, f"{contract.row}: {missing} no longer appear in {contract.source or rel}"
    assert cp.line_contains(rel, int(read.cloudpilot_ref.rpartition(":")[2]), read.cloudpilot_symbol), (
        f"{contract.row}: {read.cloudpilot_symbol!r} moved from {read.cloudpilot_ref}"
    )


def covered_or_partial(cloud: str) -> set[str]:
    """Row ids of one cloud (live area) the contract tests must cover."""
    return {
        read.id
        for read in reads.READS
        if read.cloud == cloud
        and read.area == reads.AREA_LIVE
        and read.status in (reads.STATUS_COVERED, reads.STATUS_PARTIAL)
    }

