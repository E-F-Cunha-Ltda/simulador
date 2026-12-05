"""Network shim: the real cloud hostnames resolve to the local simulators.

In HML the CloudPilot containers resolve ``management.azure.com``, ``*.googleapis.com`` and the three apiserver
hostnames to the simulator front through network aliases (deploy/vps02). Here the same effect is obtained inside
the test process, without touching the CloudPilot code:

* every mapped hostname resolves to a loopback ALIAS address of its own (``127.77.0.N``) on the SAME port the
  product dials (443). A relay listens there and forwards byte for byte to the simulator's local port (or, for a
  simulator that speaks plain HTTP, terminates TLS first with a leaf of the front CA). Keeping the port matters:
  anyio (under ``httpx``) keeps the port it was asked for and only takes the address from the resolver
  (measured 2026-12-04: a port-rewriting resolver sent the AKS credential call to whatever listened on
  ``127.0.0.1:443``);
* :func:`socket.getaddrinfo` and :meth:`socket.socket.connect` are patched, because httplib2 (under
  ``googleapiclient``) connects by hostname and never asks the resolver (measured 2026-12-04: a resolver-only shim
  let one GKE listing reach the real Google API with a throw-away key and get ``invalid_grant``);
* a name of a real cloud family without a route is REFUSED, so the contract can never talk to a real cloud.

TLS SNI and the ``Host`` header keep the real hostname, so certificate verification runs against the names the
front leaf carries.
"""

from __future__ import annotations

import re
import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

_ORIGINAL: Callable[..., Any] = socket.getaddrinfo
_ORIGINAL_CONNECT: Callable[..., Any] = socket.socket.connect
_ORIGINAL_CONNECT_EX: Callable[..., Any] = socket.socket.connect_ex
#: (hostname regex, port) -> alias address that the relay for that target listens on (same port).
_ROUTES: list[tuple[re.Pattern[str], int, str]] = []
_RELAYS: dict[tuple[int, int, str | None], Relay] = {}
#: Every (host, port) that was redirected, for the assertions that prove the path was the real one.
HITS: list[tuple[str, int]] = []
#: Real cloud name families. A name of these families with no route is refused.
_REAL_CLOUD = re.compile(r"(.*\.)?(googleapis\.com|amazonaws\.com|azure\.com|microsoftonline\.com|azmk8s\.io|windows\.net)")


class RealCloudEgress(OSError):
    """A connection to a real cloud hostname that no route maps to the simulators."""


class Relay:
    """Listen on ``bind_ip:port`` and pipe every connection to ``127.0.0.1:target_port``.

    With ``tls`` (a ``(cert, key)`` pair) the relay terminates TLS first: it stands for the front where the
    simulator answers plain HTTP (the BigQuery emulator; aws-sim behind the STS and EKS names the write path dials).
    """

    def __init__(self, bind_ip: str, port: int, target_port: int, tls: tuple[str, str] | None = None) -> None:
        self._context: ssl.SSLContext | None = None
        if tls is not None:
            self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self._context.load_cert_chain(*tls)
        self._target = target_port
        self._server = socket.create_server((bind_ip, port))
        self.address = bind_ip
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        try:
            front: Any = self._context.wrap_socket(client, server_side=True) if self._context else client
            upstream = socket.create_connection(("127.0.0.1", self._target))
        except OSError:
            client.close()
            return
        threading.Thread(target=_pump, args=(upstream, front), daemon=True).start()
        _pump(front, upstream)

    def close(self) -> None:
        self._server.close()


def _pump(source: Any, sink: Any) -> None:
    try:
        while data := source.recv(65536):
            sink.sendall(data)
    except OSError:
        pass
    finally:
        for end in (source, sink):
            try:
                end.close()
            except OSError:
                pass


def add_route(host_pattern: str, port: int, target_port: int, *, tls: tuple[str, str] | None = None) -> None:
    """Resolve ``host_pattern`` (full-match regex) on ``port`` to a relay that forwards to ``target_port``."""
    key = (port, target_port, tls[0] if tls else None)
    relay = _RELAYS.get(key)
    if relay is None:
        relay = Relay(f"127.77.0.{len(_RELAYS) + 1}", port, target_port, tls)
        _RELAYS[key] = relay
    _ROUTES.append((re.compile(host_pattern), port, relay.address))


def _port_number(port: Any) -> int:
    try:
        return int(port) if port is not None else 443
    except (TypeError, ValueError):
        return 443 if str(port) == "https" else 80


def _route(name: Any, port: Any) -> str | None:
    """The alias address of ``(name, port)``; raises for an unmapped real cloud name."""
    host = name.decode() if isinstance(name, bytes) else name
    if not isinstance(host, str):
        return None
    host, number = host.lower().rstrip("."), _port_number(port)
    for pattern, wanted, address in _ROUTES:
        if number == wanted and pattern.fullmatch(host):
            HITS.append((host, number))
            return address
    if _REAL_CLOUD.fullmatch(host):
        raise RealCloudEgress(f"contract: refused egress to the real cloud name {host}:{number} (no simulator route)")
    return None


def _getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
    address = _route(host, port)
    return _ORIGINAL(address or host, port, *args, **kwargs)


def _translate(address: Any) -> Any:
    if isinstance(address, tuple) and len(address) >= 2:
        alias = _route(address[0], address[1])
        if alias is not None:
            return (alias, *address[1:])
    return address


def _connect(self: socket.socket, address: Any) -> Any:
    return _ORIGINAL_CONNECT(self, _translate(address))


def _connect_ex(self: socket.socket, address: Any) -> Any:
    return _ORIGINAL_CONNECT_EX(self, _translate(address))


@contextmanager
def installed() -> Iterator[None]:
    socket.getaddrinfo = _getaddrinfo
    socket.socket.connect = _connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _connect_ex  # type: ignore[method-assign]
    try:
        yield
    finally:
        socket.getaddrinfo = _ORIGINAL
        socket.socket.connect = _ORIGINAL_CONNECT  # type: ignore[method-assign]
        socket.socket.connect_ex = _ORIGINAL_CONNECT_EX  # type: ignore[method-assign]
        for relay in _RELAYS.values():
            relay.close()
        _RELAYS.clear()
        _ROUTES.clear()
