"""Configuracao de servicos gerenciados: o que o estado afirma sobre o motor e o tier de um banco.

O consumidor do lado do FinOps le ``databaseVersion`` e ``settings.tier`` do Cloud SQL como
VALOR (default vazio quando ausente), entao a ausencia do dado nao e neutra.

**Derivacao, nunca invencao.** O estado nao tinha motor nem tier, e o SKU do catalogo
(``gcp-sql-db-n1-2``) nao e um tier publicado. A escolha sai de um conjunto FECHADO de valores
que a documentacao oficial publica (``SqlDatabaseVersion`` e o exemplo de ``settings.tier``) e do
hash do uuid da instancia -- deterministica, sem sorteio de stream, e acrescentar um recurso nao
desloca a escolha dos outros.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class EksNodegroupProfile:
    """O que o estado afirma sobre o node group de um cluster EKS.

    O estado nao tem node groups como recurso; o node group de um cluster roda nas instancias EC2
    da MESMA conta e regiao do cluster (a relacao que o consumidor ja le em ``aws-eks-nodes-ec2``).
    Os tipos e o tamanho saem dessas instancias, e o grupo tem tamanho fixo (o estado nao modela
    autoscaling: min = max = desired).
    """

    resource_uuid: str  # FK -> ResourceIdentity.uuid (eks_cluster)
    instance_types: tuple[str, ...]  # tipos distintos das instancias EC2 da conta/regiao, ordenados
    size: int  # numero dessas instancias


@dataclass(slots=True, frozen=True)
class SqlInstanceProfile:
    """Motor/versao e tier de uma instancia Cloud SQL do estado."""

    resource_uuid: str  # FK -> ResourceIdentity.uuid (cloud_sql)
    provider: str  # gcp
    database_version: str  # enum SqlDatabaseVersion, ex.: MYSQL_8_0
    tier: str  # settings.tier, ex.: db-custom-1-3840
