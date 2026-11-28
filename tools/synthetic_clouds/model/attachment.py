"""Anexo de disco: a capacidade e qual instancia usa cada disco.

O estado tinha os recursos ``ebs_volume`` / ``managed_disk`` / ``persistent_disk`` mas nenhuma
RELACAO entre eles e a instancia. O consumidor do lado do FinOps le essa relacao como VALOR --
``Attachments`` ausente = volume ocioso, ``diskState`` ausente = disco desanexado -- entao a
ausencia do dado nao e neutra.

Duas regras governam este modulo (as mesmas de ``model/compute.py``):

**Derivacao, nunca invencao.** A relacao e uma funcao deterministica de identidades que o estado
ja tem: um disco so se liga a uma instancia da MESMA conta/assinatura/projeto e da MESMA regiao
(a nuvem exige a mesma zona, e a zona sai da regiao).

**So ha perfil onde o estado pode afirmar.** O catalogo reparte as regioes por rotacao, e na AWS
(15 servicos) e na Azure (9) isso fixava cada TIPO numa regiao so, longe do tipo que ele usa.
``generate/estate_builder.py::REGION_ALIGNED_WITH`` poe o volume/disco/IP publico na regiao das
instancias do mesmo escopo -- so assim o anexo e possivel -- e a ausencia de perfil continua a ser
silencio do modelo (sem instancia candidata), nao um disco ocioso. ``instance_uuid=None`` num
perfil existente, ao contrario, e uma afirmacao: este disco, que tinha onde se ligar, nao esta
ligado a nada.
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


@dataclass(slots=True, frozen=True)
class PublicIpProfile:
    """O endereco publico (Azure) e a VM em cuja interface ele esta ligado.

    Mesma regra do disco: o IP so se liga a uma VM da MESMA assinatura e regiao, e
    ``instance_uuid=None`` num perfil existente afirma "alocado e sem ligacao" (o que o
    consumidor le como IP ocioso).
    """

    resource_uuid: str  # FK -> ResourceIdentity.uuid (public_ip)
    provider: str  # azure
    #: IPv4 do endereco, derivado do uuid no bloco 198.18.0.0/15 (RFC 2544: nunca roteavel).
    address: str
    #: FK -> a VM cuja interface (``NetworkInterface``) usa o endereco; ``None`` = sem ligacao.
    instance_uuid: str | None