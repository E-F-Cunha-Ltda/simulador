"""Minimal Kubernetes REST client: stdlib ``urllib`` + ``ssl`` only (no new dependency in the venv).

Only what the seeder needs: GET, LIST, server-side apply (``PATCH`` with
``application/apply-patch+yaml``; JSON is valid YAML), DELETE. Authentication is a static bearer token;
the server certificate is verified against the cluster CA (``--ca``), never disabled.
"""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

APPLY_CONTENT_TYPE = "application/apply-patch+yaml"
FIELD_MANAGER = "sim-seed"
PAGE_SIZE = "500"


class KubeError(RuntimeError):
    def __init__(self, status: int, method: str, path: str, body: str) -> None:
        super().__init__(f"{method} {path} -> {status}: {body[:400]}")
        self.status = status


@dataclass(frozen=True, slots=True)
class Resource:
    """Where a kind lives in the REST tree."""

    api_version: str
    kind: str
    plural: str
    namespaced: bool

    def path(self, namespace: str | None = None, name: str | None = None, subresource: str | None = None) -> str:
        base = "/api/v1" if self.api_version == "v1" else f"/apis/{self.api_version}"
        if self.namespaced and namespace:
            base += f"/namespaces/{urllib.parse.quote(namespace)}"
        base += f"/{self.plural}"
        if name:
            base += f"/{urllib.parse.quote(name)}"
        if subresource:
            base += f"/{subresource}"
        return base


class KubeClient:
    def __init__(self, server: str, token: str, ca_file: str | None, timeout: float = 30.0,
                 context: ssl.SSLContext | None = None) -> None:
        self.server = server.rstrip("/")
        self._token = token
        self._timeout = timeout
        if context is not None:
            self._context: ssl.SSLContext | None = context
        elif self.server.startswith("https://"):
            self._context = ssl.create_default_context(cafile=ca_file)
        else:
            self._context = None

    def request(self, method: str, path: str, body: Any = None, content_type: str = "application/json",
                query: dict[str, str] | None = None) -> tuple[int, Any]:
        url = self.server + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None if body is None else json.dumps(body, sort_keys=True).encode()
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310 - https/http to the cluster only
        try:
            with urllib.request.urlopen(req, timeout=self._timeout, context=self._context) as resp:  # noqa: S310
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            text = exc.read().decode(errors="replace")
            if exc.code == 404 and method in ("GET", "DELETE"):
                return 404, None
            raise KubeError(exc.code, method, path, text) from exc

    def get(self, res: Resource, namespace: str | None, name: str) -> dict[str, Any] | None:
        status, body = self.request("GET", res.path(namespace, name))
        return None if status == 404 else body

    def list(self, res: Resource, namespace: str | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        query: dict[str, str] = {"limit": PAGE_SIZE}
        while True:
            status, body = self.request("GET", res.path(namespace), query=query)
            if status == 404 or body is None:
                return items
            items.extend(body.get("items") or [])
            token = (body.get("metadata") or {}).get("continue")
            if not token:
                return items
            query = {"limit": PAGE_SIZE, "continue": token}

    def apply(self, res: Resource, obj: dict[str, Any], *, subresource: str | None = None,
              field_manager: str = FIELD_MANAGER) -> dict[str, Any]:
        meta = obj["metadata"]
        path = res.path(meta.get("namespace"), meta["name"], subresource)
        _, body = self.request("PATCH", path, obj, APPLY_CONTENT_TYPE,
                               query={"fieldManager": field_manager, "force": "true"})
        return dict(body or {})

    def delete(self, res: Resource, namespace: str | None, name: str) -> bool:
        status, _ = self.request("DELETE", res.path(namespace, name), query={"propagationPolicy": "Background"})
        return status != 404
