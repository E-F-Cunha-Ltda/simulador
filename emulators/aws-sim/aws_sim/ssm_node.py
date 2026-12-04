"""The managed node of the SSM Run Command: runs CloudPilot's OWN read program against the seeded cluster.

The real ``cloudpilot-k8s-read`` document (CloudPilot ``infra/ssm/cloudpilot-k8s-read.yaml``) carries a fixed Python
program that the SSM agent runs ON a node of the cluster: it GETs a fixed path table of the apiserver and prints the
aggregated answer in parts. The simulator has no node, so this module is the node: it runs THAT program, as it is in
the document the operator configured (``AWS_SIM_K8S_SSM_DOCUMENT``, the copy the account holds), never text taken
from the request. The ``AWS-RunShellScript`` fallback of CloudPilot (it sends the rendered document itself) is run
only when the program it carries is byte-identical to the configured one.

What the node needs and how it is given (as the document's shell wrapper does on a real node):
  * ``CLOUDPILOT_API_ENDPOINT``: a loopback relay of this process (plain HTTP on 127.0.0.1, GET only) that forwards to
    the seeded apiserver with the static token and the kwok CA (``k8s_reader``), as the TLS front does for every other
    client. The caller's EKS token (``k8s-aws-v1.``) is written to the work directory, the program validates its shape
    and sends it to the relay, which replaces it;
  * ``ca.pem``: the apiserver CA (the program only checks it is a PEM; the relay speaks HTTP);
  * the work directory is removed when the program ends, like the wrapper's ``trap``.

Stdlib only. All inert unless ``AWS_SIM_K8S_SSM_DOCUMENT`` is set.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from functools import cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from aws_sim import k8s_bundle, k8s_reader

_HEREDOC = re.compile(r"<<'CLOUDPILOT_PROGRAM'\n(?P<body>.*?)\n[ \t]*CLOUDPILOT_PROGRAM\b", re.DOTALL)
PROGRAM_TIMEOUT_SECONDS = 150  # the document's step timeout is 180 s
_document_path = ""


def configure(document_path: str) -> None:
    global _document_path
    _document_path = document_path
    _program.cache_clear()


def extract_program(text: str) -> str | None:
    """The Python program between the ``<<'CLOUDPILOT_PROGRAM'`` heredoc markers, dedented as the shell feeds it."""
    match = _HEREDOC.search(text.replace("\r\n", "\n"))
    if match is None:
        return None
    lines = match.group("body").split("\n")
    indent = min((len(line) - len(line.lstrip(" ")) for line in lines if line.strip()), default=0)
    return "\n".join(line[indent:] for line in lines) + "\n"


@cache
def _program() -> str | None:
    if not _document_path:
        return None
    return extract_program(Path(_document_path).read_text(encoding="utf-8"))


def configured() -> bool:
    return _program() is not None


def is_document_program(script: str) -> bool:
    """Whether a RunShellScript body carries exactly the configured document's program."""
    program, sent = _program(), extract_program(script)
    if program is None or sent is None:
        return False
    return sent == program


class _Relay(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server API
        cluster = k8s_bundle.active()
        if cluster is None or not cluster.apiserver_url:
            self.send_error(503, "no apiserver configured")
            return
        token = Path(cluster.token_file).read_text(encoding="utf-8").strip()
        request = urllib.request.Request(cluster.apiserver_url + self.path, method="GET")  # noqa: S310 - operator env
        request.add_header("Authorization", f"Bearer {token}")
        request.add_header("Accept", self.headers.get("Accept") or "application/json")
        try:
            with urllib.request.urlopen(request, timeout=30, context=k8s_reader.ssl_context(cluster)) as answer:  # noqa: S310
                status, body, ctype = answer.status, answer.read(), answer.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            status, body, ctype = exc.code, exc.read(), exc.headers.get("Content-Type", "")
        except Exception:  # noqa: BLE001 - unreachable apiserver = gateway error, as a proxy answers
            status, body, ctype = 502, b"", "text/plain"
        self.send_response(status)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:  # the relay never logs (the path list is the document's)
        return


@cache
def _relay_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Relay)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


def run(read_set: str, *, credential: str, max_part_bytes: int, metrics_target: str = "", service_ref: str = "") -> tuple[str, str, int]:
    """Run the document's program for one read set; ``(stdout, stderr, exit code)`` as the node reports them."""
    program = _program()
    cluster = k8s_bundle.active()
    if program is None or cluster is None:
        return "", "the managed node has no read program configured\n", 2
    work = tempfile.mkdtemp(prefix="cloudpilot-read.")
    try:
        os.chmod(work, 0o700)
        ca = Path(cluster.apiserver_ca_file).read_text(encoding="utf-8") if cluster.apiserver_ca_file else cluster.front_ca_pem
        Path(work, "ca.pem").write_text(ca, encoding="utf-8")
        Path(work, "credential").write_text(credential, encoding="utf-8")
        env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "CLOUDPILOT_API_ENDPOINT": _relay_url(),
            "CLOUDPILOT_KARPENTER_SERVICE_REF": service_ref,
            "PYTHONIOENCODING": "utf-8",
        }
        done = subprocess.run(  # noqa: S603 - the configured document's program, never the caller's text
            [sys.executable, "-", work, read_set, str(max_part_bytes), metrics_target],
            input=program.encode("utf-8"), capture_output=True, env=env, timeout=PROGRAM_TIMEOUT_SECONDS, check=False,
        )
        # Bytes both ways: the program is UTF-8 (the document has non-ASCII comments) whatever the host code page is.
        # The real node is Linux: a Windows host's child Python writes CRLF, which the node never reports.
        stdout = done.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        stderr = done.stderr.decode("utf-8", "replace").replace("\r\n", "\n")
        return stdout, stderr, done.returncode
    except subprocess.TimeoutExpired:
        return "", "the read program timed out\n", 124
    finally:
        shutil.rmtree(work, ignore_errors=True)
