"""Anexo de disco: a capacidade e qual instancia usa cada disco.

O estado tinha os recursos ``ebs_volume`` / ``managed_disk`` / ``persistent_disk`` mas nenhuma
RELACAO entre eles e a instancia. O consumidor do lado do FinOps le essa relacao como VALOR --
``Attachments`` ausente = volume ocioso, ``diskState`` ausente = disco desanexado -- entao a
ausencia do dado nao e neutra.

Duas regras governam este modulo (as mesmas de ``model/compute.py``):

**Derivacao, nunca invencao.** A relacao e uma funcao deterministica de identidades que o estado
ja tem: um disco so se liga a uma instancia da MESMA conta/assinatura/projeto e da MESMA regiao
(a nuvem exige a mesma zona, e a zona sai da regiao).

**So ha perfil onde o estado pode afirmar.** O estado reparte as regioes por TIPO de recurso:
na AWS e na Azure os volumes/discos e as instancias vivem em regioes diferentes de cada escopo,
entao nenhum disco tem instancia candidata e NAO existe perfil para eles -- ausencia de perfil
e silencio do modelo, nao um disco ocioso. ``instance_uuid=None`` num perfil existente, ao
contrario, e uma afirmacao: este disco, que tinha onde se ligar, nao esta ligado a nada.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class DiskProfile:
    """O que o estado afirma sobre um disco: capacidade e a instancia que o usa."""

    resource_uuid: str  # FK -> ResourceIdentity.uuid (ebs_volume | managed_disk | persistent_disk)
    provider: str  # aws | azure | gcp
    #: Capacidade em GiB. ``None`` onde o SKU a fixa (Azure: o nome do SKU e a faixa de tamanho).
    size_gb: int | None
    #: FK -> o recurso de computo ao qual o disco esta ligado; ``None`` = disco desanexado.
    instance_uuid: str | None