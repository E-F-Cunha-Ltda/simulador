"""Resource names the estate publishes: valid cloud names for each resource type.

FR-D3 (off-standard names) was retired on 2026-12-16. The naming rule of each type is declared in
`specs/<provider>/resource-naming.contract.json` (source URL + date, or `unverified` with the strictest
documented shape). This module is the generator side of that contract: one deterministic name per
`(resource_type, index)`, lowercase and hyphenated, except the two types whose own syntax has no hyphen
(Azure storage account: lowercase letters and numbers only; BigQuery dataset: letters, numbers, underscores).
"""
from __future__ import annotations

#: Types whose documented name syntax does not allow a hyphen. Every other type uses `<slug>-<nnnn>`.
_NO_HYPHEN = {
    "storage_account": "storageaccount",
    "bigquery": "bigquery_",
}


def resource_name(resource_type: str, index: int) -> str:
    """The cloud-valid name of the `index`-th resource of `resource_type` inside a scope."""
    prefix = _NO_HYPHEN.get(resource_type)
    if prefix is not None:
        return f"{prefix}{index:04d}"
    return f"{resource_type.replace('_', '-')}-{index:04d}"
