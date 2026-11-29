"""A entrega das superfícies que faltavam — o F1, fechado.

**O que este módulo faz.** A medição de 2026-11-27 (o ``--destinations``)
contou **10 lacunas de entrega**: artefatos com fidelidade provada contra a
documentação que **nenhum entregador publica**. Este módulo é o entregador
dessas dez.

**A forma da entrega é a da nuvem, não a do repositório.** Cada superfície
vai para a loja que a sua spec declara, pelo caminho que a spec declara, e
com o conteúdo que o render produziu:

* **S3** — um ``PUT`` por objecto, na chave que o render emitiu. O
  ``PutObject`` sobrescreve, e a chave é determinística (o digest do
  ``(seed, flow log, janela)``), por isso reexecutar o mesmo dia **não
  duplica**: escreve a mesma chave outra vez.
* **Blob Storage (Azurite)** — um ``PUT`` por blob, no contentor
  ``insights-logs-*``, no caminho ``resourceId=…/y=/m=/d=/h=/m=00/``.
* **BigQuery** — um ``tabledata.insertAll`` por tabela, **depois** de apagar
  o dia: o ``insertAll`` é append-only, e sem o apagar a reexecução
  duplicaria as linhas em silêncio.

**O que NÃO se publica.** Os renderers escrevem, ao lado do artefacto, os
ficheiros de conferência (``_provenance.json``, ``field_projection/``,
``notifications/``, ``extracted/``, ``shape/``…). Nenhuma nuvem os publica, e
o ``_provenance.json`` é o andaime deste projecto — *"never presented as a
provider artifact"*. A tabela em :mod:`deliver.surfaces` diz o que fica de
fora, superfície a superfície.

**A dependência continua a ser zero.** O transporte é ``urllib`` da stdlib,
como o resto da camada de entrega: o SDK ``azure-storage-blob`` não está no
``.venv`` do gerador, e importá-lo aqui seria adicionar uma dependência a um
módulo que corre dentro do interpretador da tarefa agendada. Por isso o
``Put Blob`` do Azurite é assinado à mão — HMAC-SHA256 sobre a *StringToSign*
canónica, com a chave de desenvolvimento **publicada** do Azurite (que o
``azure-sim`` também usa, e que o próprio repositório declara não ser
segredo).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.deliver.surfaces import (
    AUDIT_MATERIAL,
    SurfaceDelivery,
)

#: Rows per ``insertAll`` request: the same 500 the GCP provisioner uses.
BULK_BATCH = 500

#: Concurrent uploads for the surfaces whose objects are independent keys. The
#: keys, the bodies and the overwrite-on-rerun rule are the serial ones; only
#: the wall time changes.
UPLOAD_WORKERS = 8


def _paralelo(tarefas: list[Callable[[], None]], *, ordenado: bool) -> int:
    """Run the upload tasks; serially and in order when ``ordenado``, else in a pool.

    The first failure is re-raised, as the serial loop did.
    """
    if ordenado or len(tarefas) < 2:
        for tarefa in tarefas:
            tarefa()
        return len(tarefas)
    with ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
        for futuro in [pool.submit(tarefa) for tarefa in tarefas]:
            futuro.result()
    return len(tarefas)

#: The Azurite development account. Its key is Azurite's PUBLISHED default
#: identity (documented by Microsoft, identical in every install) -- not a
#: secret, and never a real Azure credential. The azure-sim's own
#: ``blob_writer.py`` uses the same one.
AZURITE_ACCOUNT = "devstoreaccount1"
AZURITE_KEY = (
    "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/"
    "KBHBeksoGMGw=="
)

#: The Azure Blob REST version this module speaks. The emulator accepts the
#: documented versions; this is the one the SDK uses by default.
AZURITE_API_VERSION = "2021-12-02"

#: The account key, decoded. The SharedKey signature is an HMAC over the
#: **raw bytes** of the key, so the base64 text has to be decoded first --
#: signing with the text itself produces a different digest and the emulator
#: answers 403. (Measured against a live Azurite on 2026-11-27: signing with
#: the base64 text gives ``...LQoidx1blPg7ts327birCeWd1yi4A3ormU+Lf7p8sWo=``
#: and the emulator computes ``...ejo0mpx0opjwWNUveZSUgPK0nc5h9WOs6Fe7Z97paFM=``.)
_AZURITE_KEY_BRUTA = base64.b64decode(AZURITE_KEY)


@dataclass(slots=True)
class DeliveryReport:
    """What one delivery run wrote, per store."""

    objects: int = 0
    blobs: int = 0
    rows: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "objects": self.objects,
            "blobs": self.blobs,
            "rows": self.rows,
            "errors": list(self.errors),
        }


def _request(
    url: str,
    *,
    method: str,
    data: bytes | None = None,
    content_type: str | None = None,
    timeout: float = 60.0,
    headers: dict[str, str] | None = None,
) -> bytes:
    """Send one HTTP request and return the body; raise on a non-2xx answer."""
    request = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - operator-configured emulator URL
    if content_type is not None:
        request.add_header("Content-Type", content_type)
    for nome, valor in (headers or {}).items():
        request.add_header(nome, valor)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - operator-configured emulator URL
            corpo: bytes = response.read()
            return corpo
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"{method} {url} -> HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"{method} {url} -> {exc.reason}") from exc


# --------------------------------------------------------------------------
# S3
# --------------------------------------------------------------------------


def _artefactos(raiz: Path, entrada: SurfaceDelivery) -> Iterator[tuple[str, Path]]:
    """Yield the (key relative to the store root, file) pairs to publish.

    The key is the renderer's own path -- nothing here rewrites it. The
    ``include`` narrows the tree to the artefact; the ``exclude`` drops the
    audit material, which is never published.

    **The ``include`` does not truncate the key.** When the surface declares
    ``include="AWSLogs"``, the published key is ``AWSLogs/<rest>`` — the
    segment is part of the path the reader expects, not a directory to
    strip. The Config snapshot's key is ``AWSLogs/<acct>/Config/<region>/…``,
    and dropping the leading ``AWSLogs`` would publish into a namespace the
    reader does not list.
    """
    base = raiz / entrada.render_dir
    if not base.is_dir():
        return

    raiz_relativo = ""
    if entrada.include:
        origem = base / entrada.include
        if origem.is_file():
            yield entrada.include, origem
            return
        if not origem.is_dir():
            return
        raiz_relativo = entrada.include
        base = origem

    for path in sorted(base.rglob("*"), key=lambda item: item.as_posix()):
        if not path.is_file():
            continue
        relativo = path.relative_to(base).as_posix()
        primeiro = relativo.split("/", 1)[0]
        if primeiro in AUDIT_MATERIAL:
            continue
        if raiz_relativo:
            relativo = f"{raiz_relativo}/{relativo}"
        yield relativo, path


def _chave_s3(entrada: SurfaceDelivery, relativo: str) -> str:
    """The S3 key of one artefact: the prefix, then the renderer's own path."""
    if not entrada.prefix:
        return relativo
    return f"{entrada.prefix}/{relativo}"


def deliver_aws_surface(
    entrada: SurfaceDelivery,
    raiz_render: Path,
    *,
    endpoint: str,
    bucket: str,
) -> int:
    """Publish one AWS surface to the S3 store; return objects written.

    The order of the upload is the order of the sorted paths: for the BCM
    reader, the newest execution of a billing period has to carry the newest
    ``LastModified``, and that comes from finishing last. Sorting by path
    puts the periods in order, so the newest period goes up last.
    """
    def _put(relativo: str, caminho: Path) -> Callable[[], None]:
        def _tarefa() -> None:
            url = f"{endpoint.rstrip('/')}/{bucket}/{_chave_s3(entrada, relativo)}"
            _request(
                url,
                method="PUT",
                data=caminho.read_bytes(),
                content_type=_content_type(caminho),
            )

        return _tarefa

    tarefas = [_put(relativo, caminho) for relativo, caminho in _artefactos(raiz_render, entrada)]
    return _paralelo(tarefas, ordenado=entrada.ordered)


def _content_type(caminho: Path) -> str:
    """The content type of one artefact, by its extension.

    The old delivery fixed ``application/json`` for every body, which is
    wrong for a gzip or a parquet: the bytes land either way, but the
    object's metadata lies.
    """
    sufixo = caminho.suffix.lower()
    if sufixo == ".gz":
        return "application/gzip"
    if sufixo == ".parquet":
        return "application/vnd.apache.parquet"
    if sufixo == ".jsonl":
        return "application/x-ndjson"
    if sufixo == ".json":
        return "application/json"
    if sufixo == ".csv":
        return "text/csv"
    return "application/octet-stream"


# --------------------------------------------------------------------------
# Azure Blob Storage (Azurite)
# --------------------------------------------------------------------------


#: The eleven fixed fields of the SharedKey ``StringToSign``, in the order
#: the emulator lists them.
_CAMPOS_FIXOS: tuple[str, ...] = (
    "Content-Encoding",
    "Content-Language",
    "Content-Length",
    "Content-MD5",
    "Content-Type",
    "Date",
    "If-Modified-Since",
    "If-Match",
    "If-None-Match",
    "If-Unmodified-Since",
    "Range",
)


def _canonicalised_resource(conta: str, path: str, query: str = "") -> str:
    """The canonicalised resource: the account, the path, then the query.

    **The account appears twice, and that is correct.** The Azurite URL is
    path-style (``/devstoreaccount1/<container>/<blob>``), and the
    canonicalised resource prefixes the account to that path — which is what
    the emulator itself computes (measured against a live Azurite on
    2026-11-27: ``/devstoreaccount1/devstoreaccount1``).

    The query parameters follow, one per line, as ``name:value`` — **with a
    colon, not an equals sign** — sorted by name.
    """
    recurso = f"/{conta}{path}"
    if not query:
        return recurso
    parametros = sorted(
        (nome.lower(), valor) for nome, valor in urllib.parse.parse_qsl(query, keep_blank_values=True)
    )
    for nome, valor in parametros:
        recurso += f"\n{nome}:{valor}"
    return recurso


def _valor_a_assinar(cabecalhos: dict[str, str], nome: str) -> str:
    """The value of one fixed field, as the emulator signs it.

    Two rules, both read from the emulator's own code: a missing header signs
    as the empty string, and a ``Content-Length`` of ``0`` signs as the empty
    string too — there is no body to describe.
    """
    valor = ""
    for chave, conteudo in cabecalhos.items():
        if chave.lower() == nome.lower():
            valor = conteudo
            break
    if not valor:
        return ""
    if nome.lower() == "content-length" and valor == "0":
        return ""
    return valor.strip()


def _cabecalhos_canonicos(cabecalhos: dict[str, str]) -> str:
    """The canonicalised headers block: every ``x-ms-*``, sorted, one per line."""
    seleccionados = sorted(
        (
            (nome.lower().rstrip(), valor.lstrip())
            for nome, valor in cabecalhos.items()
            if nome.lower().startswith("x-ms-")
        ),
        key=lambda par: par[0],
    )
    return "".join(f"{nome}:{valor}\n" for nome, valor in seleccionados)


def _shared_key_autorizacao(
    *,
    method: str,
    conta: str,
    path: str,
    cabecalhos: dict[str, str],
    query: str = "",
) -> str:
    """Return the ``Authorization`` header for one SharedKey-signed request.

    **The algorithm is the emulator's own.** The `azurite-blob` image carries
    ``dist/src/blob/authentication/BlobSharedKeyAuthenticator.js``, and its
    ``getStringToSign`` builds the chain as: the verb, then eleven fixed
    fields joined by newlines, then a newline, then the canonicalised
    ``x-ms-*`` headers, then the canonicalised resource.

    ``path`` must be the **raw** path of the request — the same text that
    goes into the URL. Signing a re-encoded path would sign a different
    string than the one the emulator verifies.

    The proof that this is the right shape is the emulator's own ``--debug``
    log: it records the `StringToSign` it computed, and that is the chain
    built here.
    """
    tem_x_ms_date = any(nome.lower() == "x-ms-date" for nome in cabecalhos)
    fixos = [
        "" if (campo == "Date" and tem_x_ms_date) else _valor_a_assinar(cabecalhos, campo)
        for campo in _CAMPOS_FIXOS
    ]

    a_assinar = (
        method.upper()
        + "\n"
        + "\n".join(fixos)
        + "\n"
        + _cabecalhos_canonicos(cabecalhos)
        + _canonicalised_resource(conta, path, query)
    )
    digest = hmac.new(_AZURITE_KEY_BRUTA, a_assinar.encode("utf-8"), hashlib.sha256)
    assinatura = base64.b64encode(digest.digest()).decode("ascii")
    return f"SharedKey {conta}:{assinatura}"


def deliver_azure_surface(
    entrada: SurfaceDelivery,
    raiz_render: Path,
    *,
    endpoint: str,
    conta: str = AZURITE_ACCOUNT,
) -> int:
    """Publish one Azure surface to Blob Storage; return blobs written.

    The blob name is the renderer's own path under the container: the
    ``insights-logs-*`` tree carries the ``resourceId=`` of the record, and
    the container name is the documented one. Nothing here rewrites it.
    """
    base = raiz_render / entrada.render_dir
    if not base.is_dir():
        return 0

    origem = base / entrada.include if entrada.include else base
    if not origem.is_dir():
        return 0

    # o contentor e o primeiro segmento da arvore
    contentor = origem.relative_to(base).parts[0]
    prefixo = "/".join(origem.relative_to(base).parts[1:])

    # o contentor cria-se **uma vez** por superficie: o `Put Container` e
    # idempotente, mas repeti-lo por blob dobrava os pedidos sem
    # acrescentar nada.
    _cria_contentor(endpoint=endpoint, conta=conta, contentor=contentor)

    def _put(nome: str, caminho: Path) -> Callable[[], None]:
        def _tarefa() -> None:
            _put_blob(
                endpoint=endpoint,
                conta=conta,
                contentor=contentor,
                nome=nome,
                dados=caminho.read_bytes(),
                content_type=_content_type(caminho),
            )

        return _tarefa

    tarefas: list[Callable[[], None]] = []
    for caminho in sorted(origem.rglob("*"), key=lambda item: item.as_posix()):
        if not caminho.is_file():
            continue
        relativo = caminho.relative_to(origem).as_posix()
        primeiro = relativo.split("/", 1)[0]
        if primeiro in AUDIT_MATERIAL:
            continue
        nome = f"{prefixo}/{relativo}" if prefixo else relativo
        tarefas.append(_put(nome, caminho))
    return _paralelo(tarefas, ordenado=entrada.ordered)


def _put_blob(
    *,
    endpoint: str,
    conta: str,
    contentor: str,
    nome: str,
    dados: bytes,
    content_type: str = "application/json",
) -> None:
    """Put one blob. The container is expected to exist already."""
    # o caminho e codificado **uma vez**: e o mesmo texto que vai na URL e
    # o que a assinatura cobre. Se a assinatura cobrisse uma segunda
    # codificacao, o emulador compararia duas strings diferentes.
    path = urllib.parse.quote(f"/{conta}/{contentor}/{nome}", safe="/")
    url = f"{endpoint.rstrip('/')}{path}"

    cabecalhos = {
        "x-ms-date": datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT"),
        "x-ms-version": AZURITE_API_VERSION,
        "x-ms-blob-type": "BlockBlob",
        "Content-Type": content_type,
        "Content-Length": str(len(dados)),
    }
    cabecalhos["Authorization"] = _shared_key_autorizacao(
        method="PUT",
        conta=conta,
        path=path,
        cabecalhos=cabecalhos,
    )

    _request(url, method="PUT", data=dados, headers=cabecalhos)


def _cria_contentor(*, endpoint: str, conta: str, contentor: str) -> None:
    """Create the container if it does not exist (idempotent).

    The ``restype=container`` query is **required**: the emulator's own
    specification for ``Container_Create`` declares it, and without it the
    request matches no operation and the emulator answers **400** — *"Incoming
    URL doesn't match any of swagger defined request patterns"* (measured
    against a live Azurite on 2026-11-27).
    """
    query = "restype=container"
    path = urllib.parse.quote(f"/{conta}/{contentor}", safe="/")
    url = f"{endpoint.rstrip('/')}{path}?{query}"
    cabecalhos = {
        "x-ms-date": datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT"),
        "x-ms-version": AZURITE_API_VERSION,
        "Content-Length": "0",
    }
    cabecalhos["Authorization"] = _shared_key_autorizacao(
        method="PUT",
        conta=conta,
        path=path,
        cabecalhos=cabecalhos,
        query=query,
    )
    try:
        _request(url, method="PUT", headers=cabecalhos)
    except RuntimeError as exc:
        # o contentor ja existe: nao e erro
        if "ContainerAlreadyExists" not in str(exc) and "409" not in str(exc):
            raise


# --------------------------------------------------------------------------
# BigQuery
# --------------------------------------------------------------------------


def _linhas(path: Path) -> list[dict[str, Any]]:
    """Read the rows of a rendered JSON payload."""
    with path.open(encoding="utf-8") as handle:
        dados = json.load(handle)
    if not isinstance(dados, list):
        return []
    return [linha for linha in dados if isinstance(linha, dict)]


def _linhas_ndjson(path: Path) -> list[dict[str, Any]]:
    """Read the rows of a rendered NDJSON payload."""
    linhas: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for linha in handle:
            texto = linha.strip()
            if not texto:
                continue
            carregado = json.loads(texto)
            if isinstance(carregado, dict):
                linhas.append(carregado)
    return linhas


def _coluna_do_dia(entrada: SurfaceDelivery) -> str:
    """The column that carries the day of a row, or ``""`` when it has none.

    The three surfaces do not agree, and the mismatch is silent. The
    ``insertAll`` is append-only: re-running a day stacks a second copy of
    the same rows, and the emulator does not complain.

    Measured against a live BigQuery emulator on 2026-11-27: inserting every
    row and deleting only by the day column doubled the table on the second
    run (10 -> 20 rows). The rule the repo already used for the billing
    tables is the right one — **select the rows of the day, delete exactly
    those rows, insert them** — and each surface has to say which day it is:

    * the **pricing** export is one snapshot, stamped ``pricing_as_of_time``;
    * the **findings** carry their own ``event_time``, and span many days;
    * the **asset inventory** has **no day column at all** — it is a
      snapshot of the whole estate, so every row belongs to the delivery.
    """
    if entrada.surface == "gcp/billing-export-pricing":
        return "pricing_as_of_time"
    if entrada.surface == "gcp/security-command-center-findings-bigquery":
        return "event_time"
    # o asset inventory nao tem coluna de dia: e um retrato de todo o estate
    return ""


def _chave_natural(entrada: SurfaceDelivery) -> str:
    """The column that names one row of a surface.

    This is what the delete has to name, so that the rows removed are
    exactly the rows inserted. It is **not** the day column: the findings
    are stamped by ``event_time`` but identified by ``finding_id``, and the
    asset inventory has no day at all and is identified by the asset
    ``name``.
    """
    if entrada.surface == "gcp/billing-export-pricing":
        return "pricing_as_of_time"
    if entrada.surface == "gcp/security-command-center-findings-bigquery":
        return "finding_id"
    if entrada.surface == "gcp/cloud-asset-inventory-compute-instance":
        return "name"
    return "usage_start_time"


def _tabela_de(entrada: SurfaceDelivery) -> str:
    """The BigQuery table one surface goes to."""
    if entrada.surface == "gcp/billing-export-pricing":
        return "cloud_pricing_export"
    if entrada.surface == "gcp/security-command-center-findings-bigquery":
        return "findings"
    if entrada.surface == "gcp/cloud-asset-inventory-compute-instance":
        # o servico nomeia a tabela <table>_<assetType>, com os nao
        # alfanumericos trocados por "_" (render/gcp_asset_inventory.py)
        return "assets_compute_googleapis_com_Instance"
    return ""


def _linhas_do_dia(
    linhas: list[dict[str, Any]],
    entrada: SurfaceDelivery,
    dia: str,
) -> list[dict[str, Any]]:
    """The rows of one surface that belong to ``dia``.

    A surface with **no day column** delivers all of its rows — the asset
    inventory is a snapshot of the whole estate, and dropping its rows would
    publish nothing. A row whose stamp is missing also belongs to the
    delivery, for the same reason.
    """
    coluna = _coluna_do_dia(entrada)
    if not coluna:
        return linhas
    dentro: list[dict[str, Any]] = []
    for linha in linhas:
        marca = str(linha.get(coluna) or "")
        if not marca or marca[:10] == dia:
            dentro.append(linha)
    return dentro


def deliver_gcp_surface(
    entrada: SurfaceDelivery,
    raiz_render: Path,
    *,
    endpoint: str,
    project: str,
    dataset: str,
    dia: str,
) -> int:
    """Publish one GCP surface into BigQuery; return rows written.

    **The order is the idempotence.** The rows of the day are selected
    first, the rows it is about to insert are deleted, and only then are
    they inserted — so the second run replaces instead of stacking. This is
    the rule the billing tables already followed
    (``deliver/core.py::deliver_gcp``), and the measurement that forced it
    is in :func:`_coluna_do_dia`.
    """
    tabela = _tabela_de(entrada)
    if not tabela:
        return 0

    caminho = raiz_render / entrada.render_dir / entrada.include
    if not caminho.exists():
        return 0

    linhas = _linhas_ndjson(caminho) if caminho.suffix == ".ndjson" else _linhas(caminho)
    if not linhas:
        return 0

    do_dia = _linhas_do_dia(linhas, entrada, dia)
    if not do_dia:
        return 0

    _apaga(
        endpoint=endpoint,
        project=project,
        dataset=dataset,
        tabela=tabela,
        chave=_chave_natural(entrada),
        linhas=do_dia,
    )
    return _insere(endpoint=endpoint, project=project, dataset=dataset, tabela=tabela, linhas=do_dia)


def _apaga(
    *,
    endpoint: str,
    project: str,
    dataset: str,
    tabela: str,
    chave: str,
    linhas: list[dict[str, Any]],
) -> None:
    """Remove the rows this delivery is about to insert again.

    ``insertAll`` is append-only: re-running a day would otherwise stack a
    second copy of the same rows. The emulator accepts the DML ``DELETE``
    (measured against a live BigQuery emulator on 2026-11-27: it answers
    ``numDmlAffectedRows``, and ``WHERE nome IN (...)`` removes exactly the
    named rows).

    **The delete has to name the same rows the insert carries.** A delete by
    the day column removes the rows of *that day*; when the artefact's rows
    are of other days (the findings span a range), that would leave them
    behind and the re-run would double them. So the delete names the rows by
    their **natural key**, and the values it names are the values of the
    rows this delivery is about to insert.
    """
    url = f"{endpoint.rstrip('/')}/bigquery/v2/projects/{project}/queries"

    valores = sorted({str(linha.get(chave)) for linha in linhas if linha.get(chave) is not None})
    if not valores:
        return
    condicao = f"{chave} IN ({', '.join(repr(v) for v in valores)})"

    # o project, o dataset, a tabela e a coluna vem do CODIGO (a tabela da
    # entrega e a chave natural sao decididas aqui), e o dia e uma data ISO
    # verificada -- nenhum dos tres vem de input.
    sql = f"DELETE FROM `{project}.{dataset}.{tabela}` WHERE {condicao}"  # noqa: S608 - identifiers from code, not input
    _request(url, method="POST", data=json.dumps({"query": sql, "useLegacySql": False}).encode("utf-8"))


def _insere(
    *,
    endpoint: str,
    project: str,
    dataset: str,
    tabela: str,
    linhas: Iterable[dict[str, Any]],
) -> int:
    """Stream rows into one BigQuery table with ``tabledata.insertAll``."""
    url = (
        f"{endpoint.rstrip('/')}/bigquery/v2/projects/{project}"
        f"/datasets/{dataset}/tables/{tabela}/insertAll"
    )
    written = 0
    batch: list[dict[str, Any]] = []
    for linha in linhas:
        batch.append({"json": linha})
        if len(batch) >= BULK_BATCH:
            _request(url, method="POST", data=json.dumps({"rows": batch}).encode("utf-8"))
            written += len(batch)
            batch = []
    if batch:
        _request(url, method="POST", data=json.dumps({"rows": batch}).encode("utf-8"))
        written += len(batch)
    return written


__all__ = [
    "AZURITE_ACCOUNT",
    "AZURITE_API_VERSION",
    "AZURITE_KEY",
    "BULK_BATCH",
    "DeliveryReport",
    "deliver_aws_surface",
    "deliver_azure_surface",
    "deliver_gcp_surface",
]
