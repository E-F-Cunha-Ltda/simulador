"""Onde cada superficie chega ao consumidor -- e onde ela NAO chega.

Este modulo responde a uma pergunta que a matriz de fidelidade nao responde.
A matriz diz se uma superficie esta **gerada**: existe renderer, existe teste
golden, existe contrato citado. Isso e fidelidade de artefato. Nao e
**disponibilidade**: um artefato fiel, provado contra a documentacao, que
morre no diretorio de saida nao chega a ninguem.

A distincao importa porque as duas se confundem com facilidade. Um leitor que
olha "47 superficies prontas" conclui que a ingestao esta coberta; o
consumidor, que so enxerga o que o emulador publica, esta com uma fracao
dessas. A diferenca nao e um bug do gerador: e o estado do **destino**, e por
isso ela precisa do mesmo tratamento de qualquer outra lacuna -- nomeada,
datada e com o motivo.

Tres fontes decidem o DESTINO, e a ordem delas e deliberada:

1. **A spec decide o destino.** O bloco ``delivery`` de cada
   ``specs/<provedor>/<superficie>.schema.json`` declara o destino nativo, com
   a URL da documentacao que o sustenta. Este modulo **deriva** desse bloco e
   nao repete nada: se a spec muda o destino, o mapa muda junto, sem
   possibility de divergencia.
2. **O consumidor decide o caminho.** A mesma superficie pode ser lida por uma
   rota ao viva (a API real do provedor) ou pelo artefato publicado (o export
   que o provedor deixa no bucket). Qual dos dois vale **nao** esta na spec --
   depende do que o consumidor chama. Por isso e uma tabela DECLARADA aqui
   (``LIVE_API_SURFACES``), e nao uma deducao.
3. **O entregador decide o que existe.** O que ja chega ao consumidor e o que
   ``tools.synthetic_clouds.deliver`` publica. Quem publica e o entregador que
   se declara -- a fonte unica, em ``deliver/core.py``.

E uma quarta fonte, que responde a outra pergunta:

4. **O CONSUMIDOR decide se le.** As tres de cima respondem "onde a **pilha**
   entrega". Esta responde "o **consumidor** le?": o produto final
   (CloudPilot/FinOps) chama a API viva, le o artefacto publicado, ou nao le
   nada? O consumidor vive **noutro repositorio** -- regra no 1, nada de
   escrita fora daqui --, entao o que se declara aqui e uma TABELA DECLARADA
   (``CONSUMER_SURFACES``), como a ``LIVE_API_SURFACES``, e nao uma deducao.
   A diferenca entre as duas tabelas esta na **fonte**: a ``LIVE_API_SURFACES``
   declara o que o emulador (codigo) serve; a ``CONSUMER_SURFACES`` declara o
   que o consumidor le, e cada linha carrega o **documento deste repositorio**
   que sustenta o veredito -- uma linha sem fonte seria uma opiniao.

A combinacao das tres produz o veredito: uma superficie de artefato cujo
destino e uma loja que a pilha emula, e que nenhum entregador publica, e uma
**lacuna de entrega**. Nao e um defeito de geracao: o artefato existe e esta
certo. E nao e um esquecimento silencioso: e nomeada, contada e auditavel.

Tres casos precisam de tratamento proprio, porque conta-los errado e pior do
que nao conta-los:

* **Superficie bloqueada pela documentacao.** Nao ha artefato para publicar, e
  portanto nao ha lacuna de entrega -- ha uma recusa deliberada, que o
  ``--matrix`` ja nomeia. Contar as duas como a mesma coisa faria o numero de
  lacunas dizer mais do que a evidencia sustenta.
* **Destino fora da pilha.** O destino nativo e um servico que o simulador
  nao emula (Cloud Logging, Log Analytics, Event Hubs). Nao e lacuna de
  entrega: a peca que falta ali e o servico inteiro, nao a publicacao.
* **Alternativa ao vivo.** A mesma necessidade do consumidor pode ser atendida
  por outra superficie, servida por rota ao viva. A lacuna continua sendo
  lacuna -- o artefato nao esta publicado -- mas o dono do produto precisa
  saber que ela e discricionaria, e nao bloqueante.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity import matrix
from tools.synthetic_clouds.fidelity.spec import (
    DEFAULT_SPECS_ROOT,
    SpecError,
    SurfaceSpec,
    load_all_specs,
)

#: Caminho de consumo: a superficie e lida por uma rota **ao viva** da API real
#: do provedor.
PATH_LIVE_API = "live-api"

#: Caminho de consumo: a superficie e lida pelo **artefato publicado**, no
#: destino nativo que o provedor documenta.
PATH_ARTIFACT = "artifact"

#: Caminho de consumo: o destino nativo da superficie e um servico que a pilha
#: nao emula (Cloud Logging, Log Analytics, Event Hubs). Nao e lacuna de
#: entrega: e limite declarado da pilha.
PATH_OUT_OF_STACK = "out-of-stack"

#: As superficies que a nossa pilha emula como **loja de artefato** -- o
#: servico que o provedor usa para publicar o export. A chave e o
#: ``delivery.kind`` declarado na spec; o valor e o nome do servico real.
#:
#: Um ``delivery.kind`` fora deste mapa NAO e erro: significa que o destino
#: nativo da superficie e um servico que a pilha nao emula, e por isso a
#: superficie cai em :data:`PATH_OUT_OF_STACK`.
KIND_TO_STORE: dict[str, str] = {
    "s3": "amazon-s3",
    "bigquery": "bigquery",
    "bigquery-table": "bigquery",
    "azure-blob-storage": "azure-blob-storage",
}

#: As superficies lidas por uma rota **ao viva** da API real do provedor.
#:
#: Cada entrada diz a rota que a serve, para que a tabela possa ser conferida
#: contra o codigo do emulador e nao credida. O valor e
#: ``(emulador, rota, nota)``; a nota e vazia quando a rota entrega o que a
#: superficie promete.
#:
#: Esta tabela e DECLARADA, e nao deduzida: o fato de uma superficie ter um
#: bloco ``delivery`` com ``kind`` ``rest-api`` ou ``read_api`` no diz que o
#: emulador a serve -- o emulador e um codigo, e o que ele serve esta no
#: codigo dele. A tabela existe para tornar essa correspondencia conferivel e
#: nomeada, do mesmo modo que ``report.unmapped_renderers`` existe para o
#: renderer sem superficie.
LIVE_API_SURFACES: dict[str, tuple[str, str, str]] = {
    # --- AWS ---------------------------------------------------------------
    "aws/config-describe-compliance-by-config-rule": (
        "aws-sim",
        "POST / (JSON-1.1, X-Amz-Target configservice)",
        "",
    ),
    "aws/ec2-describe-instances": ("aws-sim", "POST / (Query, Action=DescribeInstances)", ""),
    "aws/ec2-describe-security-groups": ("aws-sim", "POST / (Query, Action=DescribeSecurityGroups)", ""),
    "aws/iam-get-account-password-policy": ("aws-sim", "POST / (Query, Action=GetAccountPasswordPolicy)", ""),
    "aws/iam-get-credential-report": ("aws-sim", "POST / (Query, Action=GetCredentialReport)", ""),
    "aws/s3-get-bucket-acl": ("aws-sim", "GET /{bucket}?acl", ""),
    "aws/s3-get-bucket-policy": ("aws-sim", "GET /{bucket}?policy", ""),
    "aws/s3-get-public-access-block": ("aws-sim", "GET /{bucket}?publicAccessBlock", ""),
    "aws/s3-list-buckets": ("aws-sim", "GET / (ListBuckets)", ""),
    "aws/security-hub-asff": ("aws-sim", "POST /findings (REST-JSON, GetFindings)", ""),
    "aws/iam-list-users": ("aws-sim", "POST / (Query, Action=ListUsers)", ""),
    "aws/iam-get-login-profile": ("aws-sim", "POST / (Query, Action=GetLoginProfile)", ""),
    "aws/iam-list-mfa-devices": ("aws-sim", "POST / (Query, Action=ListMFADevices)", ""),
    "aws/eks-describe-nodegroup": ("aws-sim", "GET /clusters/{name}/node-groups/{nodegroupName}", ""),
    "aws/eks-describe-addon": ("aws-sim", "GET /clusters/{name}/addons/{addonName}", ""),
    "aws/savingsplans-describe-savings-plans": ("aws-sim", "POST /DescribeSavingsPlans (REST-JSON)", ""),
    "aws/s3-get-bucket-location": ("aws-sim", "GET /{bucket}?location", ""),
    # --- GCP ---------------------------------------------------------------
    "gcp/asset-search-all-iam-policies": ("gcp-sim", "POST /v1/{scope}:searchAllIamPolicies", ""),
    "gcp/asset-search-all-resources": (
        "gcp-sim",
        "GET /v1/{scope}:searchAllResources",
        "a rota GET projeta o estado (labels + marcador IaC) e pagina por nextPageToken; "
        "a POST serve o fixture estatico",
    ),
    "gcp/billing-budgets": ("gcp-sim", "GET /v1/billingAccounts/{billing_account}/budgets", ""),
    "gcp/catalog-services": ("gcp-sim", "GET /v1/services", ""),
    "gcp/catalog-skus": ("gcp-sim", "GET /v1/services/{service_id}/skus", ""),
    "gcp/compute-disks-aggregated-list": ("gcp-sim", "GET /compute/v1/projects/{project}/aggregated/disks", ""),
    "gcp/compute-firewalls": ("gcp-sim", "GET /compute/v1/projects/{project}/global/firewalls", ""),
    "gcp/compute-instances-rest": ("gcp-sim", "GET /compute/v1/projects/{project}/zones/{zone}/instances", ""),
    "gcp/container-clusters": ("gcp-sim", "GET /container/v1/projects/{project}/locations/{location}/clusters", ""),
    "gcp/infrastructure-manager-resource-drift": (
        "gcp-sim",
        "GET /v1/projects/{project}/locations/{location}/previews/{preview}/resourceDrifts",
        "",
    ),
    "gcp/monitoring-alert-policies": ("gcp-sim", "gRPC monitoring_v3 (porta 8087)", ""),
    "gcp/monitoring-metric-descriptors": ("gcp-sim", "gRPC monitoring_v3 (porta 8087)", ""),
    "gcp/monitoring-time-series": ("gcp-sim", "GET /v3/{name}/timeSeries", ""),
    "gcp/observability-partial": ("gcp-sim", "GET /v3/{name}/timeSeries", ""),
    "gcp/recommender-insights": ("gcp-sim", "GET /v1/{parent}/insightTypes/{insight_type}/insights", ""),
    "gcp/recommender-recommendations": (
        "gcp-sim",
        "GET /v1/{parent}/recommenders/{recommender_id}/recommendations",
        "",
    ),
    "gcp/scc-findings": ("gcp-sim", "gRPC securitycenter.v1 (porta 8088)", ""),
    "gcp/scc-sources": ("gcp-sim", "GET /v1/projects/{project}/sources", ""),
    "gcp/sqladmin-instances-list": ("gcp-sim", "GET /sql/v1beta4/projects/{project}/instances", ""),
    "gcp/vpc-flow-logs-bigquery": (
        "gcp-sim",
        "POST /v2/entries:list + GET /v2/{parent}/logs",
        "",
    ),
    # --- Azure -------------------------------------------------------------
    "azure/arm-network-security-group-rules": (
        "azure-sim",
        "GET /{scope}/providers/Microsoft.Network/networkSecurityGroups",
        "a projecao viva devolve lista vazia por desenho; a postura Azure chega pelo artefato",
    ),
    "azure/arm-resource-representation": ("azure-sim", "ARM (Microsoft.Compute/network/storage)", ""),
    "azure/azure-resource-graph-virtual-machines": (
        "azure-sim",
        "POST /providers/Microsoft.ResourceGraph/resources",
        "api-version 2022-10-01; a continuacao vai no corpo (options.$skipToken)",
    ),
    "azure/deployment-stacks-what-if": ("azure-sim", "Microsoft.Resources/deploymentStacks whatIf", ""),
    "azure/security-assessments-list": ("azure-sim", "GET /providers/Microsoft.Security/assessments", ""),
    "azure/cost-management-query-usage": (
        "azure-sim",
        "POST /{scope}/providers/Microsoft.CostManagement/query (+ GET nextLink)",
        "",
    ),
    "azure/defender-for-cloud-continuous-export": (
        "azure-sim",
        "GET /{scope}/providers/Microsoft.OperationalInsights/workspaces "
        "(+ /tables, POST /v1/workspaces/{id}/query)",
        "",
    ),
}

#: As tres superficies que eram o destino de um servico que a pilha nao emulava
#: ja tem servico. **Emuladas em 2026-11-27**, e por isso saem de
#: ``PENDING_LIVE_ROUTES`` e entram em ``LIVE_API_SURFACES``:
#:
#: ================================ ==========================================
#: Superficie                       Emulador / rota
#: ================================ ==========================================
#: aws/security-hub-asff            aws-sim, POST /findings (GetFindings)
#: gcp/vpc-flow-logs-bigquery       gcp-sim, POST /v2/entries:list
#: azure/defender-for-cloud-...     azure-sim, workspaces + tables + query
#: ================================ ==========================================
#:
#: O veredito do CONSUMIDOR delas e' o que a fonte permitir -- e a fonte
#: continua a ser a medicao do D3 (2026-10-14), que nao encontrou leitura de
#: ASFF nem de OCSF no produto. Uma rota emulada nao e' o mesmo que uma leitura
#: do consumidor: sao coisas diferentes, e a segunda e' a que a coluna mede.
PENDING_LIVE_ROUTES: dict[str, str] = {}

#: Superficies de artefato cuja necessidade do consumidor tambem e atendida por
#: outra superficie, servida por rota ao viva. A lacuna de entrega continua
#: existindo -- o artefato nao e publicado -- mas ela e DISCRICIONARIA: fechar
#: a alternativa ja resolve a demanda.
ALTERNATIVE_LIVE: dict[str, str] = {
    "gcp/cloud-asset-inventory-compute-instance": "gcp/asset-search-all-resources",
}


# ---------------------------------------------------------------------------
# A QUARTA FONTE: o consumidor final (CloudPilot/FinOps).
# ---------------------------------------------------------------------------
#
# As tres fontes de cima respondem "onde a PILHA entrega". Esta responde "o
# CONSUMIDOR le?" -- e a pergunta que o item F7 do registo de decisoes
# deixou em aberto.
#
# O consumidor e codigo, e o que ele le esta no codigo dele -- que vive noutro
# repositorio (regra no 1: nada de escrita fora daqui). Por isso o veredito e
# DECLARADO, e nao deduzido: a mesma disciplina da ``LIVE_API_SURFACES``.
#
# A diferenca entre as duas tabelas esta na fonte, e e ela que torna a tabela
# conferivel:
#
# * ``docs/INGESTAO-D3-SEGURANCA.md`` -- a ponte de seguranca (D3): diz o que
#   o consumidor le nos 4 checks da AWS, o que o Incremento 4 acrescenta (IAM),
#   o que o Incremento 7 e o 8 acrescentam (NSG e Defender), e -- o mais
#   importante -- o que o produto **nao** le (ASFF, OCSF, CSV, Security Hub).
# * ``docs/POSTURA-SEGURANCA.md`` -- o marco provedor x check x superficie dos
#   8 checks que o consumidor corre.
# * ``render/security_hub.py::_fingerprint`` -- a regra da impressao do
#   fingerprint: a chave de dedup do consumidor, e o que fecha a ponte D3.
# * ``docs/INTEGRACAO-CLOUDPILOT-TLS.md`` -- os hostnames que o front publica
#   para o consumidor, e a coluna "o que o cliente chama".
# * ``docs/AGENDAMENTO.md`` e ``deliver/core.py`` -- os conectores de producao
#   que leem o que a entrega publica (S3/CUR, BigQuery billing export, Cost
#   Management) e as tabelas que eles leem.
# * ``docs/DECISOES-PENDENTES.md`` -- as medicoes **negativas**: o que o
#   consumidor nao le, medido por busca no codigo dele (0 ocorrencias).

#: Veredito do consumidor: a superficie e lida por uma chamada a API viva.
CONSUMER_LIVE_API = "live-api"

#: Veredito do consumidor: a superficie e lida pelo artefacto publicado, no
#: destino nativo que o provedor documenta.
CONSUMER_ARTIFACT = "artifact"

#: Veredito do consumidor: nao ha caminho de leitura declarado. Nao e "o
#: consumidor nunca lera" -- e "nenhum caminho de leitura esta declarado neste
#: repositorio". A lista dessas superficies e a pergunta que o dono do produto
#: tem de responder (F7): nao e um fracasso da medicao, e o resultado dela.
CONSUMER_NONE = "none"

#: Veredito do consumidor: o caminho de leitura depende de uma rota que a
#: pilha **ainda nao emula**. O veredito fica deferido -- e dizer isso e mais
#: honesto do que decidir por um lado que ainda nao existe.
CONSUMER_NOT_EMULATED = "not-emulated"

#: Os quatro vereditos, e nada mais: um veredito fora desta lista e um erro de
#: declaracao, nao um caso novo.
CONSUMER_VERDICTS: tuple[str, ...] = (
    CONSUMER_LIVE_API,
    CONSUMER_ARTIFACT,
    CONSUMER_NONE,
    CONSUMER_NOT_EMULATED,
)

#: Como o veredito se mostra na coluna: curto o bastante para caber ao lado
#: do mapa de destinos.
CONSUMER_LABELS: dict[str, str] = {
    CONSUMER_LIVE_API: "live-api",
    CONSUMER_ARTIFACT: "artifact",
    CONSUMER_NONE: "sem leitura",
    CONSUMER_NOT_EMULATED: "ainda nao emulado",
}

#: As fontes citadas nas linhas da tabela. Todas vivem **dentro** deste
#: repositorio: e o que permite a um terceiro conferir a linha sem sair da
#: arvore.
_SRC_D3 = "docs/INGESTAO-D3-SEGURANCA.md"
_SRC_POSTURA = "docs/POSTURA-SEGURANCA.md"
_SRC_FINGERPRINT = "render/security_hub.py::_fingerprint"
_SRC_TLS = "docs/INTEGRACAO-CLOUDPILOT-TLS.md"
_SRC_AGENDAMENTO = "docs/AGENDAMENTO.md"
_SRC_ESTADO = "docs/ESTADO.md"
_SRC_DECISOES = "docs/DECISOES-PENDENTES.md"
_SRC_CONTRATO_GCP = "docs/CONTRATO-APIS-GCP.md"
_SRC_DELIVER = "deliver/core.py"

#: O inventario de leituras do consumidor que este repositorio declara. E a
#: fonte das linhas cujo veredito e "sem leitura": a superficie **nao esta**
#: no inventario, e essa e a informacao -- nao uma deducao sobre o que o
#: consumidor fara.
_SRC_INVENTARIO = (
    "inventario de leituras declarado neste repositorio "
    "(docs/INGESTAO-D3-SEGURANCA.md sec. 2, docs/POSTURA-SEGURANCA.md sec. Marco, "
    "docs/INTEGRACAO-CLOUDPILOT-TLS.md sec. Hostnames, docs/AGENDAMENTO.md sec. Entrega)"
)


@dataclass(frozen=True, slots=True)
class Consumer:
    """O veredito do consumidor final sobre uma superficie, e a fonte dele.

    ``verdict`` e um dos quatro de :data:`CONSUMER_VERDICTS`. ``source`` e a
    citacao, **dentro deste repositorio**, que sustenta o veredito -- e
    obrigatoria: um veredito sem fonte seria uma opiniao, e uma opiniao nao
    sobrevive a uma revisao. ``note`` carrega o porque, e o que mudaria o
    veredito.
    """

    verdict: str
    source: str
    note: str = ""

    @property
    def label(self) -> str:
        """O veredito como se mostra na coluna: curto e legivel."""
        return CONSUMER_LABELS.get(self.verdict, self.verdict)


#: O veredito do consumidor, superficie por superficie.
#:
#: DECLARADO, como a ``LIVE_API_SURFACES``: o consumidor e codigo, e o que ele
#: le esta no codigo dele, que nao esta aqui. O que esta aqui e a **evidencia**
#: de cada linha -- o documento deste repositorio que sustenta o veredito.
CONSUMER_SURFACES: dict[str, Consumer] = {
    # --- AWS ---------------------------------------------------------------
    "aws/aws-config-snapshot-s3": Consumer(
        CONSUMER_NONE,
        f"{_SRC_D3} sec. 4 + {_SRC_POSTURA} sec. Incremento 1",
        "o check de Config do consumidor le a resposta POR REGRA "
        "(DescribeComplianceByConfigRule); o snapshot e a API de snapshot. O "
        "artefacto e publicado no S3, mas publicar nao e ler: nenhum leitor o "
        "nomeia no inventario de leituras.",
    ),
    "aws/bcm-data-exports-cur2": Consumer(
        CONSUMER_NONE,
        f"{_SRC_ESTADO} sec. S4b3-A/S4b3-B + {_SRC_DELIVER}::DEFAULT_AWS_EXPORT_NAME",
        "o leitor de CUR do CloudPilot esta configurado para o export FOCUS 1.2 "
        "(synthetic-focus12-daily-full) e e o que promove as linhas; o prefixo "
        "cur2-full/** nao e o que a conta de homologacao le. Nenhum caminho de "
        "leitura do CUR 2.0 esta declarado.",
    ),
    "aws/cur-legacy": Consumer(
        CONSUMER_ARTIFACT,
        "docs/COBERTURA-CLOUDPILOT.md (linha cost-aws-cur-legacy) + tools/synthetic_clouds/tests/test_cloudpilot_contract_cost_aws.py",
        "o leitor de CUR do CloudPilot (s3_reader.discover + parser._LEGACY_COLUMNS) le o layout "
        "<prefixo>/<nome>/yyyymmdd-yyyymmdd/<assemblyId>/*.csv.gz e detecta o dialeto cur-legacy pelas colunas; "
        "as contas AWS reais usam CUR legado (decisao do usuario) e a conta de HML usa export_format cur-legacy.",
    ),
    "aws/bcm-data-exports-focus12": Consumer(
        CONSUMER_ARTIFACT,
        f"{_SRC_ESTADO} sec. S4b3-A/S4b3-B + {_SRC_AGENDAMENTO} sec. Entrega aos emuladores",
        "o leitor de CUR do CloudPilot busca f'{s3_prefix}/{export_name}/' e "
        "promove as linhas (rows_promoted=54096); e o conector S3/CUR de producao.",
    ),
    "aws/config-describe-compliance-by-config-rule": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (AWS | Config by-rule) + {_SRC_D3} sec. 2 (check 4)",
        "o check de Config chama "
        "config.describe_compliance_by_config_rule(ComplianceTypes=['NON_COMPLIANT']) "
        "e depois GetComplianceDetailsByConfigRule -- essa segunda chamada nao tem "
        "superficie (D3 sec. 4).",
    ),
    "aws/ec2-describe-instances": Consumer(
        CONSUMER_NONE,
        f"{_SRC_D3} sec. 2 (check 2) + {_SRC_INVENTARIO}",
        "o check de Security Groups le ec2.describe_regions e "
        "ec2.describe_security_groups; nenhuma leitura de DescribeInstances esta "
        "nomeada. E uma das superficies a confirmar com o time do consumidor (F7).",
    ),
    "aws/ec2-describe-security-groups": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (AWS | Security Groups) + {_SRC_D3} sec. 2 (check 2)",
        "o check de Security Groups le as regras de entrada e de saida do grupo.",
    ),
    "aws/iam-get-account-password-policy": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_D3} sec. Incremento 4",
        "a regra de Config iam-password-policy le a politica de senha da conta.",
    ),
    "aws/iam-get-credential-report": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (AWS | IAM sem MFA) + {_SRC_D3} sec. 2 (check 3) + "
        f"{_SRC_D3} sec. Incremento 4",
        "o cruzamento de MFA por utilizador le o credential report.",
    ),
    "aws/s3-get-bucket-acl": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (AWS | S3 publico) + {_SRC_D3} sec. 2 (check 1)",
        "o check de S3 publico le a ACL, a policy e o public access block do bucket.",
    ),
    "aws/s3-get-bucket-policy": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (AWS | S3 publico) + {_SRC_D3} sec. 2 (check 1)",
        "idem: a policy do bucket e uma das tres leituras do check de S3 publico.",
    ),
    "aws/s3-get-public-access-block": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (AWS | S3 publico) + {_SRC_D3} sec. 2 (check 1)",
        "idem: o public access block do bucket.",
    ),
    "aws/s3-list-buckets": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (AWS | S3 publico) + {_SRC_D3} sec. 2 (check 1)",
        "idem: a listagem de buckets, por conta.",
    ),
    "aws/iam-list-users": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md",
        "security.py:552 (fallback sem credential report): lista os usuarios IAM.",
    ),
    "aws/iam-get-login-profile": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md",
        "security.py:561: separa usuario com console (login profile) de usuario so de API.",
    ),
    "aws/iam-list-mfa-devices": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md",
        "security.py:568: usuario com console e lista vazia vira finding HIGH.",
    ),
    "aws/eks-describe-nodegroup": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md",
        "resources.py:285: le o node group listado de cada cluster.",
    ),
    "aws/eks-describe-addon": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md",
        "resources.py:330: le versao, role e status de cada add-on.",
    ),
    "aws/savingsplans-describe-savings-plans": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md",
        "commitments.py:201: inventario de commitments AWS.",
    ),
    "aws/s3-get-bucket-location": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md",
        "security.py:311: regiao de cada bucket auditado.",
    ),
    "aws/security-hub-asff": Consumer(
        CONSUMER_NONE,
        f"{_SRC_D3} sec. 1 + {_SRC_DECISOES} sec. D3 + {_SRC_FINGERPRINT}",
        "medido: nada no consumidor consome ASFF (0 ocorrencias, 2026-10-14). A rota "
        "existe (o Security Hub foi emulado no aws-sim em 2026-11-27), mas uma rota "
        "emulada nao e' uma leitura do consumidor: o veredito e' 'sem leitura' ate' "
        "que o consumidor mude. A chave de dedup do consumidor e a impressao do "
        "fingerprint (resource + tipos + severidade, sem o status): se ela mudar, o "
        "deduplicador do consumidor para de deduplicar.",
    ),
    "aws/security-hub-ocsf-export": Consumer(
        CONSUMER_NONE,
        f"{_SRC_D3} sec. 1 + {_SRC_DECISOES} sec. D3",
        "medido: nao existe leitor de OCSF no produto (nem de ASFF, nem de CSV, nem "
        "de Security Hub). O export e publicado no S3, e publica-lo nao e le-lo.",
    ),
    "aws/vpc-flow-logs-s3": Consumer(
        CONSUMER_NONE,
        f"{_SRC_DECISOES} sec. D3 (rede)",
        "medido: nao ha leitor de arquivo para flow log algum (0 leitores, "
        "2026-10-14). O artefacto e publicado; o consumidor nao o le.",
    ),
    # --- GCP ---------------------------------------------------------------
    "gcp/asset-search-all-iam-policies": Consumer(
        CONSUMER_NONE,
        f"{_SRC_DECISOES} sec. E2 + {_SRC_INVENTARIO}",
        "o inventario GCP chega ao plano de API pela familia CAI; nenhum dos 8 "
        "checks le as politicas IAM e nenhuma chamada as nomeia.",
    ),
    "gcp/asset-search-all-resources": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_DECISOES} sec. E2",
        "e o caminho por onde o dado GCP chega ao FinOps: o inventario GCP chega ao "
        "plano de API pela familia CAI.",
    ),
    "gcp/billing-budgets": Consumer(
        CONSUMER_NONE,
        f"{_SRC_INVENTARIO} + {_SRC_CONTRATO_GCP} sec. O que o gcp-sim serve ao vivo",
        "a familia Budgets e servida pelo gcp-sim fora do front TLS; nenhuma "
        "chamada do consumidor a nomeia.",
    ),
    "gcp/billing-export-detailed": Consumer(
        CONSUMER_ARTIFACT,
        f"{_SRC_DELIVER}::_RESOURCE_TABLE + {_SRC_AGENDAMENTO} sec. Entrega aos emuladores",
        "e a tabela de recurso que o conector BigQuery do CloudPilot le "
        "(gcp_billing_export_resource_v1_ba_gcp_1).",
    ),
    "gcp/billing-export-pricing": Consumer(
        CONSUMER_NONE,
        f"{_SRC_DELIVER} + {_SRC_INVENTARIO}",
        "a tabela cloud_pricing_export e publicada no dataset do conector, mas as "
        "tabelas que o conector BigQuery le sao as do billing export "
        "(gcp_billing_export_v1_* e gcp_billing_export_resource_v1_*).",
    ),
    "gcp/billing-export-standard": Consumer(
        CONSUMER_ARTIFACT,
        f"{_SRC_DELIVER}::_STANDARD_TABLE + {_SRC_AGENDAMENTO} sec. Entrega aos emuladores",
        "e a tabela standard que o conector BigQuery do CloudPilot le "
        "(gcp_billing_export_v1_ba_gcp_1).",
    ),
    "gcp/catalog-services": Consumer(
        CONSUMER_NONE,
        f"{_SRC_INVENTARIO} + {_SRC_CONTRATO_GCP} sec. O que o gcp-sim serve ao vivo",
        "a familia Cloud Billing Catalog e servida pelo gcp-sim fora do front TLS; "
        "nenhuma chamada do consumidor a nomeia.",
    ),
    "gcp/catalog-skus": Consumer(
        CONSUMER_NONE,
        f"{_SRC_INVENTARIO} + {_SRC_CONTRATO_GCP} sec. O que o gcp-sim serve ao vivo",
        "idem: a familia e servida, nenhuma chamada do consumidor a nomeia.",
    ),
    "gcp/cloud-asset-inventory-compute-instance": Consumer(
        CONSUMER_NONE,
        f"{_SRC_DECISOES} sec. E2 + ALTERNATIVE_LIVE",
        "a mesma necessidade -- o inventario GCP -- e atendida ao vivo por "
        "gcp/asset-search-all-resources (ver ALTERNATIVE_LIVE); a tabela de assets "
        "nao tem leitura declarada.",
    ),
    "gcp/compute-disks-aggregated-list": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md (linha gcp-disks; consumidor: providers/gcp/resources.py AggregatedListDisks)",
        "o inventario GCP do CloudPilot lista discos por disks.aggregatedList (name, status, "
        "sizeGb, type, users). O estado nao tem capacidade nem anexo: sizeGb e users saem "
        "ausentes (unverified) e o consumidor aplica default; users ausente nao e a afirmacao "
        "de disco nao anexado.",
    ),
    "gcp/compute-firewalls": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (GCP | Firewall) + {_SRC_TLS} sec. Hostnames e destinos",
        "o check de postura GCP le "
        "compute.googleapis.com/.../global/firewalls.",
    ),
    "gcp/compute-instances-rest": Consumer(
        CONSUMER_NONE,
        f"{_SRC_INVENTARIO} + {_SRC_TLS} sec. Hostnames e destinos",
        "o front publica compute.googleapis.com, mas a unica chamada nomeada e a dos "
        "firewalls (check de postura); o inventario GCP chega pelo CAI.",
    ),
    "gcp/container-clusters": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_TLS} sec. Hostnames e destinos + {_SRC_ESTADO} sec. S4b1-E",
        'a descoberta do consumidor keya o cluster pelo id nativo (selfLink do GKE) e '
        'manda filter=cluster:"<id nativo>" ao OpenCost; a lista de clusters e o '
        "projects.locations.clusters.list.",
    ),
    "gcp/infrastructure-manager-resource-drift": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_TLS} sec. Hostnames e destinos",
        "o config.googleapis.com publica o resourceDrifts.list do Infrastructure "
        "Manager.",
    ),
    "gcp/monitoring-alert-policies": Consumer(
        CONSUMER_NONE,
        _SRC_INVENTARIO,
        "a familia Cloud Monitoring e servida pelo gcp-sim (gRPC :8087), fora do "
        "front TLS; nenhuma chamada do consumidor a nomeia.",
    ),
    "gcp/monitoring-metric-descriptors": Consumer(
        CONSUMER_NONE,
        _SRC_INVENTARIO,
        "idem: nenhuma chamada do consumidor a nomeia.",
    ),
    "gcp/monitoring-time-series": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_D3} sec. Incremento 4",
        "a leitura de series de Monitoring; o D3 declara-a como a mesma leitura que "
        "a observability-partial responde em parte.",
    ),
    "gcp/observability-partial": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_D3} sec. Incremento 4",
        "a mesma leitura de Monitoring num escopo de projeto inteiro, respondida em "
        "parte (com missing.json); o 'quem le' declarado no D3 e a leitura de um "
        "subconjunto.",
    ),
    "gcp/recommender-insights": Consumer(
        CONSUMER_NONE,
        _SRC_INVENTARIO,
        "a familia Recommender e servida pelo gcp-sim fora do front TLS; nenhuma "
        "chamada do consumidor a nomeia.",
    ),
    "gcp/recommender-recommendations": Consumer(
        CONSUMER_NONE,
        _SRC_INVENTARIO,
        "idem: nenhuma chamada do consumidor a nomeia.",
    ),
    "gcp/scc-findings": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (GCP | SCC findings) + {_SRC_TLS} sec. Hostnames e destinos",
        "o check de postura GCP fala o SCC por gRPC "
        "(SecurityCenter/ListFindings, :8088) -- o transporte que a biblioteca "
        "escolhe.",
    ),
    "gcp/scc-sources": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (GCP | SCC findings)",
        "as sources do SCC: o check lista as fontes antes das findings.",
    ),
    "gcp/security-command-center-findings-bigquery": Consumer(
        CONSUMER_NONE,
        f"{_SRC_D3} sec. 1 + {_SRC_POSTURA} sec. Incremento 5",
        "a postura GCP chega ao vivo, pelo SCC gRPC; a tabela findings do BigQuery "
        "nao tem leitura declarada.",
    ),
    "gcp/sqladmin-instances-list": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md (linha gcp-sql; consumidor: providers/gcp/resources.py _collect_sql)",
        "o inventario GCP do CloudPilot lista Cloud SQL por sqladmin v1beta4 instances.list "
        "(name, databaseVersion, settings.tier, state, region). O estado nao diz motor nem "
        "tier: esses dois saem ausentes (unverified).",
    ),
    "gcp/vpc-flow-logs-bigquery": Consumer(
        CONSUMER_NONE,
        f"{_SRC_DECISOES} sec. D3 (rede)",
        "medido: nao ha leitor de arquivo para flow log algum (0 leitores, "
        "2026-10-14). A rota existe (o Cloud Logging foi emulado no gcp-sim em "
        "2026-11-27), mas uma rota emulada nao e' uma leitura do consumidor: o "
        "veredito e' 'sem leitura' ate' que o consumidor mude.",
    ),
    # --- Azure -------------------------------------------------------------
    "azure/arm-network-security-group-rules": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (Azure | NSG rules) + {_SRC_D3} sec. Incremento 7",
        "o check _list_open_nsgs le networkSecurityGroups.list_all. A projecao "
        "viva do azure-sim devolve lista vazia por desenho: o check CHAMA a rota e "
        "nao recebe regras; a postura Azure medida no Incremento 7 e o artefacto, "
        "e o artefacto nao e publicado.",
    ),
    "azure/arm-resource-representation": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_TLS} sec. Hostnames e destinos",
        "o cliente do CloudPilot fala o ARM (Cost Management, Resource Graph, "
        "Monitor, Defender); a superficie e a representacao ARM dos recursos.",
    ),
    "azure/azure-resource-graph-virtual-machines": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_TLS} sec. Hostnames e destinos",
        "o Resource Graph e um dos servicos ARM que o cliente chama.",
    ),
    "azure/cost-management-export-cost-details": Consumer(
        CONSUMER_NONE,
        f"{_SRC_DECISOES} sec. D2 + {_SRC_ESTADO} sec. Cobertura atual",
        "o conector de Cost Management le o export FOCUS 1.2 (focus.csv, "
        "focus.parquet, export_run.json); o dataset de cost details e outra "
        "superficie, e esta bloqueada pela documentacao -- nao ha artefacto a ler.",
    ),
    "azure/cost-management-export-focus12": Consumer(
        CONSUMER_ARTIFACT,
        f"{_SRC_DECISOES} sec. D2 + {_SRC_AGENDAMENTO} sec. Entrega aos emuladores",
        "e o export FOCUS 1.2 da Azure: focus.csv, focus.parquet e export_run.json. "
        "O leitor de blob do FinOps ainda exige um manifest.json com "
        "exportType/blobs e o discover() devolve lista vazia (medido em 2026-10-14): "
        "a entrega Azure ainda nao e descoberta.",
    ),
    "azure/cost-management-export-manifest": Consumer(
        CONSUMER_ARTIFACT,
        f"{_SRC_DECISOES} sec. D2",
        "e o manifesto que o leitor de blob usa para descobrir a entrega "
        "(export_run.json, com os 12 campos do ExportRun). A decisao (a) -- "
        "descobrir por export_run.json -- esta pendente do lado de la: enquanto "
        "isso, o discover() devolve lista vazia.",
    ),
    "azure/cost-management-query-usage": Consumer(
        CONSUMER_LIVE_API,
        "docs/COBERTURA-CLOUDPILOT.md (linhas cost-azure-query*; consumidor: azure_ingestion/reader.py query.usage, _QUERY_DIMENSIONS, _fetch_page)",
        "o leitor de custo Azure chama query.usage(scope=/subscriptions/<id>) com agregacao "
        "CostInBillingCurrency e agrupamento diario, le UsageDate (YYYYMMDD) e segue nextLink "
        "por GET. A pagina oficial publica nextLink em properties.nextLink; o _next_link/_fetch_page "
        "do CloudPilot le a chave no topo da pagina de continuacao (recomendacao do lado deles).",
    ),
    "azure/defender-for-cloud-continuous-export": Consumer(
        CONSUMER_NONE,
        f"{_SRC_POSTURA} sec. Marco (Azure | Defender) + {_SRC_D3} sec. Incremento 8",
        "a rota existe (Log Analytics + Event Hubs + Logic Apps foram emulados no "
        "azure-sim em 2026-11-27), mas uma rota emulada nao e' uma leitura do "
        "consumidor. O que o consumidor le hoje do Defender e a superficie "
        "assessments.list.",
    ),
    "azure/deployment-stacks-what-if": Consumer(
        CONSUMER_NONE,
        f"{_SRC_TLS} sec. Hostnames e destinos + {_SRC_INVENTARIO}",
        "o cliente fala o ARM (Cost Management, Resource Graph, Monitor, Defender); "
        "o what-if dos deployment stacks nao esta entre as chamadas nomeadas.",
    ),
    "azure/nsg-flow-logs-v2": Consumer(
        CONSUMER_NONE,
        f"{_SRC_DECISOES} sec. D3 (rede)",
        "medido: nao ha leitor de arquivo para flow log algum (0 leitores, "
        "2026-10-14).",
    ),
    "azure/security-assessments-list": Consumer(
        CONSUMER_LIVE_API,
        f"{_SRC_POSTURA} sec. Marco (Azure | Defender/Assessments) + {_SRC_D3} sec. Incremento 8",
        "o check do Defender le security.assessments.list(scope=...).",
    ),
    "azure/vnet-flow-logs": Consumer(
        CONSUMER_NONE,
        f"{_SRC_DECISOES} sec. D3 (rede)",
        "medido: nao ha leitor de arquivo para flow log algum (0 leitores, "
        "2026-10-14).",
    ),
}


@dataclass(frozen=True, slots=True)
class Destination:
    """O destino nativo de uma superficie, e o estado da entrega dela."""

    surface: str
    provider: str
    kind: str
    path: str
    store: str | None
    path_template: str | None
    format: str | None
    source_url: str | None
    published: bool
    blocked: bool
    note: str
    alternative_live: str | None = None
    consumer: Consumer | None = None
    # Delivered on demand only (core.OPT_IN_SURFACES): not in the daily run,
    # so neither published nor a delivery gap.
    opt_in: bool = False

    @property
    def is_gap(self) -> bool:
        """Verdadeiro quando o destino e uma loja que a pilha TEM e nao publica.

        Uma superficie bloqueada pela documentacao NAO e lacuna: nao ha
        artefato para publicar. Uma superficie fora da pilha tambem nao: a peca
        que falta e o servico inteiro. Uma rota ao viva tambem nao: o
        consumidor ja chega nela.
        """
        return (
            self.path == PATH_ARTIFACT
            and self.store is not None
            and not self.published
            and not self.blocked
            and not self.opt_in
        )

    @property
    def is_out_of_stack(self) -> bool:
        return self.path == PATH_OUT_OF_STACK

    @property
    def is_discretionary(self) -> bool:
        """A lacuna existe, mas ha alternativa ao viva para a mesma demanda."""
        return self.is_gap and self.alternative_live is not None

    def describe(self) -> str:
        if self.path == PATH_LIVE_API:
            emulator, rota, nota = LIVE_API_SURFACES.get(self.surface, ("?", "?", ""))
            texto = f"rota ao viva em {emulator}: {rota}"
            return f"{texto} ({nota})" if nota else texto
        if self.path == PATH_OUT_OF_STACK:
            return self.note
        estado = "publicada" if self.published else "NAO PUBLICADA"
        if self.opt_in:
            estado = "SOB DEMANDA (--include-opt-in), fora da entrega diaria"
        if self.blocked:
            estado = "BLOQUEADA PELA DOC"
        return f"{self.store} ({estado})"


def _delivery_of(spec: SurfaceSpec) -> dict[str, Any]:
    return spec.delivery or {}


def _published_surfaces() -> frozenset[str]:
    """As superficies que os entregadores declaram publicar.

    A fonte unica e ``deliver/core.py``: cada alvo de entrega declara o que
    publica. Importar daqui (e nao re-declarar) e o que impede a lista de
    divergir do que o codigo faz.
    """
    from tools.synthetic_clouds.deliver import core

    return frozenset(core.PUBLISHED_SURFACES)


def _opt_in_surfaces() -> frozenset[str]:
    """As superficies que o entregador so publica sob demanda (fora da entrega diaria)."""
    from tools.synthetic_clouds.deliver import core

    return frozenset(core.OPT_IN_SURFACES)


def load_destinations(
    specs_root: Path | None = None,
    *,
    published: frozenset[str] | None = None,
) -> tuple[Destination, ...]:
    """Deriva o destino de cada superficie a partir da spec e dos entregadores.

    ``published`` e injetavel para que a suite possa exercitar os tres estados
    (publicada, nao publicada, fora da pilha) sem depender do estado do
    entregador.
    """
    root = specs_root or DEFAULT_SPECS_ROOT
    try:
        specs = load_all_specs(root)
    except SpecError as exc:
        raise SpecError(f"nao foi possivel ler as specs: {exc}") from exc

    publicados = _published_surfaces() if published is None else published
    sob_demanda = _opt_in_surfaces() if published is None else frozenset()
    bloqueadas = {
        coverage.surface
        for coverage in matrix.SURFACES
        if coverage.status == matrix.STATUS_BLOCKED
    }
    destinos: list[Destination] = []

    for spec in specs:
        delivery = _delivery_of(spec)
        kind = str(delivery.get("kind") or "")
        store = KIND_TO_STORE.get(kind)
        bloqueada = spec.surface in bloqueadas

        if spec.surface in LIVE_API_SURFACES:
            caminho = PATH_LIVE_API
            store = None
            nota = LIVE_API_SURFACES[spec.surface][2]
        elif store is not None:
            caminho = PATH_ARTIFACT
            nota = ""
        else:
            caminho = PATH_OUT_OF_STACK
            nota = f"destino nativo '{kind or 'nao declarado'}' e um servico que a pilha nao emula"

        destinos.append(
            Destination(
                surface=spec.surface,
                provider=spec.provider,
                kind=kind,
                path=caminho,
                store=store,
                path_template=delivery.get("path_template"),
                format=delivery.get("format"),
                source_url=delivery.get("source_url"),
                published=spec.surface in publicados,
                blocked=bloqueada,
                note=nota,
                alternative_live=ALTERNATIVE_LIVE.get(spec.surface),
                consumer=CONSUMER_SURFACES.get(spec.surface),
                opt_in=spec.surface in sob_demanda,
            )
        )

    return tuple(sorted(destinos, key=lambda item: item.surface))


def gaps(destinations: tuple[Destination, ...]) -> tuple[Destination, ...]:
    """As superficies cujo destino e uma loja que a pilha tem e nao publica."""
    return tuple(item for item in destinations if item.is_gap)


def out_of_stack(destinations: tuple[Destination, ...]) -> tuple[Destination, ...]:
    """As superficies cujo destino nativo e um servico fora da pilha."""
    return tuple(item for item in destinations if item.is_out_of_stack)


def undeclared(destinations: tuple[Destination, ...]) -> tuple[str, ...]:
    """Superficies da matriz sem destino declarado, e entradas sem superficie.

    A matriz e a lista de superficies do projeto; este modulo e a lista de como
    cada uma chega ao consumidor. Uma superficie nova que ninguem declarou e um
    buraco no mapa -- e a verificacao que fecha esse buraco e a mesma que
    ``report.unmapped_renderers`` faz com o renderer sem spec.
    """
    da_matriz = {coverage.surface for coverage in matrix.SURFACES}
    conhecidos = {item.surface for item in destinations}
    problemas: list[str] = []
    for surface in sorted(da_matriz - conhecidos):
        problemas.append(f"{surface}: na matriz, sem destino declarado")
    for surface in sorted(conhecidos - da_matriz):
        problemas.append(f"{surface}: destino declarado, ausente da matriz")
    return tuple(problemas)


def report(destinations: tuple[Destination, ...]) -> list[str]:
    """Linhas do relatorio de destinos, prontas para imprimir.

    A coluna do CONSUMIDOR vem ao lado das outras: o mapa diz onde a pilha
    entrega, e a coluna diz se o consumidor le. Sao duas perguntas diferentes,
    com fontes diferentes -- e e por isso que a coluna **nao** substitui o
    mapa: ela responde ao item F7, o mapa responde ao item F5.
    """
    linhas: list[str] = []
    cabecalho = (
        f"{'superficie':<52} {'caminho':<14} {'loja':<19} {'consumidor':<16} {'destino'}"
    )
    linhas.append(cabecalho)
    linhas.append("-" * len(cabecalho))
    for item in destinations:
        marca = ""
        if item.is_gap:
            marca = "  <-- NAO PUBLICADA"
            if item.is_discretionary:
                marca += f" (alternativa ao viva: {item.alternative_live})"
        elif item.opt_in:
            marca = "  <-- SOB DEMANDA (sem leitor; fora da entrega diaria)"
        elif item.blocked and item.path == PATH_ARTIFACT:
            marca = "  <-- BLOQUEADA PELA DOC (nao ha artefato a publicar)"
        consumidor = item.consumer.label if item.consumer else "?"
        linhas.append(
            f"{item.surface:<52} {item.path:<14} {item.store or '-':<19} "
            f"{consumidor:<16} {item.describe()}{marca}"
        )
    return linhas


def consumer_counts(destinations: tuple[Destination, ...]) -> dict[str, int]:
    """Quantas superficies tem cada veredito do consumidor.

    A contagem e o resultado da medicao -- inclusive a das superficies que
    ninguem le. Um residual declarado nao e divida: e a resposta.
    """
    contagem = {veredito: 0 for veredito in CONSUMER_VERDICTS}
    for item in destinations:
        if item.consumer is None:
            continue
        contagem[item.consumer.verdict] = contagem.get(item.consumer.verdict, 0) + 1
    return contagem


def undeclared_consumers(destinations: tuple[Destination, ...]) -> tuple[str, ...]:
    """Superficies sem veredito de consumidor, e vereditos sem superficie.

    O mesmo buraco que :func:`undeclared` fecha para o destino, fechado para o
    consumidor: uma superficie nova que ninguem declarou nao tem veredito, e um
    veredito sem superficie nao tem a quem se aplicar.
    """
    da_matriz = {coverage.surface for coverage in matrix.SURFACES}
    conhecidos = {item.surface for item in destinations}
    problemas: list[str] = []
    for surface in sorted(da_matriz - conhecidos):
        problemas.append(f"{surface}: na matriz, sem veredito de consumidor")
    for surface in sorted(conhecidos - da_matriz):
        problemas.append(f"{surface}: veredito de consumidor declarado, ausente da matriz")
    for item in destinations:
        if item.consumer is None:
            problemas.append(f"{item.surface}: sem veredito de consumidor declarado")
    for surface in sorted(set(CONSUMER_SURFACES) - da_matriz):
        problemas.append(f"{surface}: veredito de consumidor declarado, ausente da matriz")
    return tuple(problemas)


def consumers_report(destinations: tuple[Destination, ...]) -> list[str]:
    """Linhas do relatorio do consumidor: uma por superficie, com a fonte.

    A fonte vem na propria linha porque um veredito sem fonte nao e conferivel
    -- e o que distingue esta coluna das outras: aqui o veredito nao vem do
    codigo, vem de um documento deste repositorio.
    """
    linhas: list[str] = []
    cabecalho = f"{'superficie':<52} {'veredito':<16} {'fonte'}"
    linhas.append(cabecalho)
    linhas.append("-" * len(cabecalho))
    for item in destinations:
        consumidor = item.consumer
        veredito = consumidor.label if consumidor else "?"
        fonte = consumidor.source if consumidor else "(sem veredito declarado)"
        linhas.append(f"{item.surface:<52} {veredito:<16} {fonte}")

    sem_leitura = [
        item
        for item in destinations
        if item.consumer and item.consumer.verdict == CONSUMER_NONE
    ]
    if sem_leitura:
        linhas.append("")
        linhas.append(
            f"SEM LEITURA DECLARADA ({len(sem_leitura)}) -- nenhuma chamada ou ficheiro "
            "do consumidor as nomeia:"
        )
        for item in sem_leitura:
            linhas.append(f"  - {item.surface}: {item.consumer.note if item.consumer else ''}")

    deferidos = [
        item
        for item in destinations
        if item.consumer and item.consumer.verdict == CONSUMER_NOT_EMULATED
    ]
    if deferidos:
        linhas.append("")
        linhas.append(
            f"AINDA NAO EMULADO ({len(deferidos)}) -- a rota ainda nao existe; o veredito "
            "fica deferido:"
        )
        for item in deferidos:
            linhas.append(f"  - {item.surface}: {item.consumer.note if item.consumer else ''}")

    return linhas


__all__ = [
    "ALTERNATIVE_LIVE",
    "CONSUMER_ARTIFACT",
    "CONSUMER_LABELS",
    "CONSUMER_LIVE_API",
    "CONSUMER_NONE",
    "CONSUMER_NOT_EMULATED",
    "CONSUMER_SURFACES",
    "CONSUMER_VERDICTS",
    "KIND_TO_STORE",
    "LIVE_API_SURFACES",
    "PENDING_LIVE_ROUTES",
    "PATH_ARTIFACT",
    "PATH_LIVE_API",
    "PATH_OUT_OF_STACK",
    "Consumer",
    "Destination",
    "consumer_counts",
    "consumers_report",
    "gaps",
    "load_destinations",
    "out_of_stack",
    "report",
    "undeclared",
    "undeclared_consumers",
]
