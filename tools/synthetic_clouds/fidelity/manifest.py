"""O índice das medições publicadas: ``manifest.jsonl``.

**O que este ficheiro é.** O AWS Emulator publica, em cada release, um
``scores.json.gz`` — o placar de fidelidade. Verificado contra o release
``v1.0.665`` (2026-11-27): o release traz **um único asset**, o
``scores.json.gz``. Não há ``manifest.jsonl`` nenhum, nem no release nem na
árvore do repositório — o ``grep`` por ``manifest`` na tag devolve ficheiros de
outra coisa (manifests de export S3, do CloudFormation, do CodeArtifact).

Dito isso: **o AWS Emulator também não precisa de um**, porque cada release
publica uma nota e o release *é* o índice. O simulador é diferente — a nota
muda a cada dia gerado, e nada no repositório diz qual é a última. Um
`manifest.jsonl` é o índice que falta: **uma linha por medição publicada**,
em ordem cronológica, para o consumidor saber o que existe sem ter de
adivinhar o nome do ficheiro.

**O formato: JSON Lines.** Uma medição por linha, JSON completo, sem
paralelas. A escolha é deliberada:

* o consumidor lê o ficheiro de uma vez e apanha a última linha — o índice é
  append-only, e a última linha é a medição mais recente;
* append-only não precisa de reescrever o ficheiro inteiro, o que importa
  porque o índice vive ao lado dos artefactos publicados e reescrevê-lo
  poderia deixá-lo truncado se o processo morresse a meio;
* uma linha por medição é verificável linha a linha: o checksum de cada
  `scores.json.gz` está *na* linha, e não num índice separado que poderia
  divergir do ficheiro.

**O que a linha carrega.** O suficiente para o consumidor decidir se quer o
ficheiro, e o suficiente para detectar que o ficheiro trocou:

.. code-block:: json

    {
      "schemaVersion": 1,
      "kind": "fidelity-score",
      "commit": "dd23ded2",
      "scoredAt": "2026-11-27T18:42:48.123456+00:00",
      "score": {
        "path": "scores.json.gz",
        "sha256": "5fa76227…",
        "bytes": 1432852,
        "schemaVersion": 1
      },
      "rate": 96.97,
      "units": {"total": 343, "passed": 320, "failed": 10, "skipped": 13},
      "services": ["synthetic.aws", "synthetic.gcp", "synthetic.azure"],
      "surfaces": 49
    }

**O que a linha NÃO carrega, e porquê.** Não carrega o `units` inteiro — o
placar já o carrega, e duplicá-lo num índice que cresce a cada dia seria
crescer sem necessidade. O índice carrega a **taxa** e os **contadores**, que
é o que se consulta sem abrir o `.gz`. E não carrega nada sobre a *qualidade*
da medição além da contagem: o placar é a evidência, e um índice que
discordasse dele seria uma segunda fonte — que é exactamente o que o
`AGENTS.md` proíbe.

**A cadência.** Uma linha por medição publicada. O `--scores` grava o
`scores.json.gz` e, se apontado para um directório, acrescenta a linha ao
`manifest.jsonl` desse directório. Reexecutar com a mesma revisão acrescenta
uma linha igual — o índice é um **log**, não um estado: quem quer a última
medição lê a última linha; quem quer o histórico lê o ficheiro inteiro.

**Por que isto é honesto.** O `manifest.jsonl` não é o formato do AWS
Emulator — não existe lá. É uma decisão **nossa**, registada como tal: o
índice que o simulador publica porque produz uma nota por dia, e o AWS
Emulator não produz. Quem comparar os dois não vai encontrar campos a
faltar; vai encontrar um ficheiro a mais, e ele está documentado como
decisão do simulador.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: A versão do formato do índice. Um campo novo entra com a versão subindo.
MANIFEST_SCHEMA_VERSION = 1

#: O nome do índice dentro do directório publicado.
MANIFEST_NAME = "manifest.jsonl"

#: O tipo da linha. Distingue esta linha de qualquer outra coisa que um
#: consumidor possa encontrar no mesmo directório.
MANIFEST_KIND = "fidelity-score"


@dataclass(frozen=True, slots=True)
class ScoreEntry:
    """One published measurement, as it appears in the index."""

    commit: str
    scored_at: str
    score_path: str
    score_sha256: str
    score_bytes: int
    score_schema_version: int
    rate: float
    units_total: int
    units_passed: int
    units_failed: int
    units_skipped: int
    services: tuple[str, ...]
    surfaces: int
    schema_version: int = MANIFEST_SCHEMA_VERSION
    kind: str = MANIFEST_KIND

    def to_json(self) -> dict[str, Any]:
        """Return the line as a JSON-serialisable mapping."""
        return {
            "schemaVersion": self.schema_version,
            "kind": self.kind,
            "commit": self.commit,
            "scoredAt": self.scored_at,
            "score": {
                "path": self.score_path,
                "sha256": self.score_sha256,
                "bytes": self.score_bytes,
                "schemaVersion": self.score_schema_version,
            },
            "rate": self.rate,
            "units": {
                "total": self.units_total,
                "passed": self.units_passed,
                "failed": self.units_failed,
                "skipped": self.units_skipped,
            },
            "services": list(self.services),
            "surfaces": self.surfaces,
        }

    def to_line(self) -> str:
        """Return the line as it is written: one JSON object, one line."""
        return json.dumps(self.to_json(), ensure_ascii=False, sort_keys=True)


def sha256_de(path: Path) -> str:
    """Return the SHA-256 of the file's bytes, in hex."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for bloco in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


def entry_for(score_path: Path, *, score_document: dict[str, Any], surfaces: int = 0) -> ScoreEntry:
    """Build the index line for a published ``scores.json.gz``.

    The counters are derived from the *published document*, not from the
    in-memory score: the line has to describe the file that is on disk, and a
    line that disagreed with the file it indexes would be worse than no line.
    """
    units = score_document.get("units", [])
    contadas = [u for u in units if u.get("outcome") != "skipped"]
    passed = sum(1 for u in contadas if u.get("outcome") == "pass")
    failed = len(contadas) - passed
    skipped = sum(1 for u in units if u.get("outcome") == "skipped")
    total = len(contadas)
    rate = (passed / total * 100.0) if total else 0.0

    servicos = sorted(
        {
            service
            for unit in units
            for service in unit.get("services", [])
            if service.split("#")[0].split(".")[-1]
        }
    )
    provedores = sorted({s.split("#")[0].split(".")[-1] for s in servicos})

    return ScoreEntry(
        commit=str(score_document.get("commit", "")),
        scored_at=str(score_document.get("scoredAt", "")),
        score_path=score_path.name,
        score_sha256=sha256_de(score_path),
        score_bytes=score_path.stat().st_size,
        score_schema_version=int(score_document.get("schemaVersion", 0)),
        rate=round(rate, 2),
        units_total=total,
        units_passed=passed,
        units_failed=failed,
        units_skipped=skipped,
        services=tuple(provedores),
        surfaces=surfaces,
    )


def append_entry(manifest_path: Path, entry: ScoreEntry) -> Path:
    """Append one measurement to the index; return the index path.

    Append is a single ``write`` of one line in ``"a"`` mode: the index is a
    log, and a log that is appended to cannot be left truncated by a crash
    the way a rewritten file can. The file is created if it does not exist.
    """
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(entry.to_line() + "\n")
    return manifest_path


def read_entries(manifest_path: Path) -> list[dict[str, Any]]:
    """Read every line of the index, oldest first.

    A line that is not valid JSON is refused with the line number: an index
    with a broken line in it is a measurement whose origin cannot be
    established, and skipping it silently would hide that.
    """
    if not manifest_path.exists():
        return []
    entradas: list[dict[str, Any]] = []
    with manifest_path.open(encoding="utf-8") as handle:
        for numero, linha in enumerate(handle, start=1):
            texto = linha.strip()
            if not texto:
                continue
            try:
                carregado = json.loads(texto)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{manifest_path}:{numero}: linha inválida: {exc}") from exc
            if not isinstance(carregado, dict):
                raise ValueError(f"{manifest_path}:{numero}: a linha não é um objecto JSON")
            entradas.append(carregado)
    return entradas


def latest_entry(manifest_path: Path) -> dict[str, Any] | None:
    """Return the most recent measurement in the index, or None."""
    entradas = read_entries(manifest_path)
    return entradas[-1] if entradas else None


def verify_entry(manifest_path: Path, entry: dict[str, Any]) -> tuple[bool, str]:
    """Check that the file the index names still hashes to what it says.

    Returns ``(ok, reason)``. The reason is empty when ``ok`` is True. This
    is the check that makes the index worth having: it detects a
    ``scores.json.gz`` that was replaced without the index being updated.
    """
    score = entry.get("score")
    if not isinstance(score, dict):
        return False, "a linha não tem o bloco 'score'"
    path = manifest_path.parent / str(score.get("path", ""))
    if not path.exists():
        return False, f"o ficheiro '{score.get('path')}' não existe ao lado do índice"
    esperado = str(score.get("sha256", ""))
    actual = sha256_de(path)
    if esperado != actual:
        return False, f"checksum diverge: o índice diz {esperado[:12]}…, o ficheiro é {actual[:12]}…"
    tamanho = path.stat().st_size
    if int(score.get("bytes", tamanho)) != tamanho:
        return False, f"tamanho diverge: o índice diz {score.get('bytes')}, o ficheiro tem {tamanho}"
    return True, ""


__all__ = [
    "MANIFEST_KIND",
    "MANIFEST_NAME",
    "MANIFEST_SCHEMA_VERSION",
    "ScoreEntry",
    "append_entry",
    "entry_for",
    "latest_entry",
    "read_entries",
    "sha256_de",
    "verify_entry",
]
