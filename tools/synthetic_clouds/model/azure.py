"""Azure: o CATALOGO de avaliacoes do Defender for Cloud, e a politica que as desliga.

Este modulo existe porque o debito nomeado "``displayName`` do Defender sai vazio" tinha uma
causa precisa: o estado canonico nao sabia QUAL verificacao o Defender aplicou a uma VNet, e o
renderer nao tinha um CATALOGO de onde tirar o nome. Nao faltava texto -- faltava a FONTE.

A FONTE E OFICIAL, E PUBLICA O NOME
-----------------------------------
A pagina "Assessments Metadata - List" do Defender for Cloud publica a resposta de um GET ao
catalogo de metadados de avaliacao, e o exemplo de resposta traz o NOME de cada avaliacao do
catalogo, com o seu id, a sua descricao, as suas categorias, a sua severidade e a politica que
a liga:

    GET https://management.azure.com/providers/Microsoft.Security/assessmentMetadata
        ?api-version=2021-06-01

O mesmo id de avaliacao (``21300918-b2e3-0346-785f-c77ff57d243b``) aparece no exemplo de
resposta de "Assessments - List" -- ou seja, o nome do catalogo e o NOME DA AVALIACAO que a
resposta por recurso traz. E o que permite fechar o debito: o nome publicado no catalogo e
exatamente o nome que o consumidor do FinOps usa como titulo do achado.

A CORRESPONDENCIA E DECLARADA; O VALOR E OFICIAL
-------------------------------------------------
A chave da postura do estado ("network-exposure", "endpoint-protection") e vocabulario do
SIMULADOR e nao existe em nenhuma pagina oficial. O que existe e o catalogo oficial, com ids
publicados. A ligacao entre os dois e uma DECLARACAO do simulador -- e por isso que mora
aqui, numa tabela nomeada, e nao espalhada pelo renderer. O que a fonte publica e o VALOR (o
nome, a descricao, as categorias, a severidade); o que o simulador declara e a LIGACAO.

A CORRESPONDENCIA, E POR QUE CADA UMA
--------------------------------------
* ``endpoint-protection`` -> ``21300918-b2e3-0346-785f-c77ff57d243b`` ("Install endpoint
  protection solution on virtual machine scale sets"). A propria postura do estado ja diz o
  que ela e: a verificacao de endpoint protection que o exemplo oficial nomeia, que avalia
  Conjuntos de VMs e por isso NAO SE APLICA a uma VNet -- e o estado a marca
  ``NotApplicable`` por essa razao. O catalogo publica o nome dessa avaliacao.
* ``network-exposure`` -> ``bc303248-3d14-44c2-96a0-55f5c326b5fe`` ("Close management ports
  on your virtual machines"). E a avaliacao de categoria ``Networking`` que o catalogo
  publica, e a severidade publicada (``Medium``) e a mesma que a postura do estado declara.
  A semantica do estado e a de um check de exposicao que alterna saude -- e o veredito do
  estate, nao o veredito da Azure.

A POLITICA QUE DESLIGA UMA AVALIACAO
-------------------------------------
``status.cause`` e "Programmatic code for the cause of the assessment status" -- e a pagina de
"Assessments - List" exemplifica ``"cause": "OffByPolicy"`` no assessment ``NotApplicable``,
cuja descricao diz "The effective policy for the assessment was evaluated to off - use
Microsoft.Authorization/policyAssignments to turn this assessment on". Entao o literal tem um
SENTIDO publicado: a politica efetiva da avaliacao foi avaliada como desligada.

:class:`AzurePolicyAssignment` e o estado que justifica esse literal: uma atribuicao de
politica que desliga a calculo de uma avaliacao. A ligacao entre a avaliacao e a politica e o
``policyDefinitionId`` que o CATALOGO publica para cada avaliacao -- o mesmo id que a coluna
``properties.metadata.policyDefinitionId`` da resposta publica ("Azure resource ID of the
policy definition that turns this assessment calculation on").

O ESTADO CANONICO AGORA MODELA A ATRIBUICAO
--------------------------------------------
:class:`~tools.synthetic_clouds.model.estate.CanonicalEstate` tem a colecao
``azure_policy_assignments``. A FORMA dela e a que a pagina "Policy Assignments - Create"
publica para o recurso ``Microsoft.Authorization/policyAssignments``: o ``name`` do recurso, o
``properties.displayName``, o ``properties.policyDefinitionId`` e o ``properties.scope``.

O QUE E PUBLICADO E O QUE E DECLARADO (a distincao e o ponto inteiro)
----------------------------------------------------------------------
* **PUBLICADO** -- o nome do recurso de atribuicao (o ``name`` no id ARM), o
  ``properties.displayName``, o ``properties.policyDefinitionId`` e o ``properties.scope``;
  e o DOMINIO de efeitos da definicao de politica, onde ``disabled`` e um efeito publicado
  ("disabled is checked first to determine whether the policy rule should be evaluated"; e
  "disabled is interchangeable with any effect"). A pagina de "Assessments - List" publica
  ainda a propria SITUACAO: "The effective policy for the assessment was evaluated to off -
  use Microsoft.Authorization/policyAssignments to turn this assessment on".
* **DECLARADO** -- que uma atribuicao com o efeito ``disabled`` sobre a definicao que o
  CATALOGO publica para a avaliacao e o que produz a causa ``OffByPolicy``; e que o
  ``displayName`` da atribuicao fica VAZIO, porque nenhuma pagina consultada publica um valor
  para ele (a unica atribuicao do Security Center cuja ``displayName`` aparece na
  documentacao aponta para a INICIATIVA ``policySetDefinitions/1f3afdf9-...``, nao para a
  definicao que o catalogo publica para esta avaliacao).

O ``displayName`` VAZIO e o ``name`` sintetico sao declarados aqui, e o relatorio de
proveniencia do renderer repete a declaracao com a sua URL e a sua data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

#: A pagina que publica o CATALOGO de avaliacoes (e o nome de cada avaliacao dele).
#: A URL e a data vao para o codigo E para o relatorio de proveniencia: um valor
#: publicado sem fonte datada e um valor inventado com uma data em cima.
AZURE_ASSESSMENT_CATALOGUE_URL = (
    "https://learn.microsoft.com/en-us/rest/api/defenderforcloud-composite/assessments-metadata/list"
    "?view=rest-defenderforcloud-composite-stable"
)

#: A data em que o catalogo foi lido. O valor de um nome publicado e uma FOTO: sem a data,
#: ninguem sabe se o catalogo ainda diz o que o codigo afirma.
AZURE_ASSESSMENT_CATALOGUE_CONSULTED_AT = "2026-11-27"

#: A pagina que publica a resposta por recurso ("Assessments - List"), onde o mesmo id de
#: avaliacao aparece no exemplo de resposta. E o que liga o catalogo a resposta.
AZURE_ASSESSMENTS_LIST_URL = (
    "https://learn.microsoft.com/en-us/rest/api/defenderforcloud-composite/assessments/list"
    "?view=rest-defenderforcloud-composite-stable"
)

#: A data em que a pagina de "Assessments - List" foi lida. O exemplo de resposta -- o
#: unico lugar onde o literal ``OffByPolicy`` aparece -- e uma FOTO: sem a data, ninguem
#: sabe se a pagina ainda diz o que o codigo afirma.
AZURE_ASSESSMENTS_LIST_CONSULTED_AT = "2026-11-27"

#: A pagina que publica a FORMA do recurso ``Microsoft.Authorization/policyAssignments``:
#: o ``name``, o ``properties.displayName``, o ``properties.policyDefinitionId`` e o
#: ``properties.scope``. E a pagina que publica tambem a heranca de escopo ("Policy
#: assignments are inherited by child resources").
AZURE_POLICY_ASSIGNMENT_URL = (
    "https://learn.microsoft.com/en-us/rest/api/policy-authorization/policy-assignments/create"
    "?view=rest-policy-authorization-2022-04-01"
)

#: A data em que a pagina de atribuicoes de politica foi lida.
AZURE_POLICY_ASSIGNMENT_CONSULTED_AT = "2026-11-27"

#: A pagina que publica o DOMINIO de efeitos da definicao de politica -- onde ``disabled``
#: e um efeito publicado ("disabled is checked first to determine whether the policy rule
#: should be evaluated" e "disabled is interchangeable with any effect"). E a fonte do
#: literal do efeito que o estado usa para a atribuicao que desliga o calculo.
AZURE_POLICY_EFFECTS_URL = "https://learn.microsoft.com/en-us/azure/governance/policy/concepts/effects"

#: A data em que a pagina de efeitos foi lida.
AZURE_POLICY_EFFECTS_CONSULTED_AT = "2026-11-27"


@dataclass(frozen=True, slots=True)
class AzureAssessmentMetadata:
    """Uma avaliacao do CATALOGO do Defender, como a pagina de metadados a publica.

    Os campos sao os que a pagina publica no exemplo de resposta do catalogo. Eles NAO sao
    inventados aqui: sao a transcricao do que a fonte publica, e o que o renderer projeta na
    resposta por recurso.

    ``assessment_id`` e o nome do recurso de metadados (``name`` no exemplo) -- e o mesmo id
    que a resposta por recurso traz no ``name`` do assessment.
    """

    assessment_id: str
    display_name: str
    description: str
    categories: tuple[str, ...]
    severity: str
    user_impact: str
    implementation_effort: str
    threats: tuple[str, ...]
    assessment_type: str
    policy_definition_id: str


#: O CATALOGO oficial: as avaliacoes que a pagina "Assessments Metadata - List" publica no
#: exemplo de resposta. Sao TRES no exemplo; as DUAS primeiras sao as que o estado declara
#: usar (ver :data:`ASSESSMENT_BY_POSTURE`) e a terceira e o exemplo de avaliacao gerida
#: pelo cliente ("My organization security assessment"), que nenhuma postura do estado
#: representa.
AZURE_ASSESSMENT_CATALOGUE: tuple[AzureAssessmentMetadata, ...] = (
    AzureAssessmentMetadata(
        assessment_id="21300918-b2e3-0346-785f-c77ff57d243b",
        display_name="Install endpoint protection solution on virtual machine scale sets",
        description=(
            "Install an endpoint protection solution on your virtual machines scale sets, "
            "to protect them from threats and vulnerabilities."
        ),
        categories=("Compute",),
        severity="Medium",
        user_impact="Low",
        implementation_effort="Low",
        threats=("dataExfiltration", "dataSpillage", "maliciousInsider"),
        assessment_type="BuiltIn",
        policy_definition_id=(
            "/providers/Microsoft.Authorization/policyDefinitions/26a828e1-e88f-464e-bbb3-c134a282b9de"
        ),
    ),
    AzureAssessmentMetadata(
        assessment_id="bc303248-3d14-44c2-96a0-55f5c326b5fe",
        display_name="Close management ports on your virtual machines",
        description=(
            "Open remote management ports expose your VM to a high level of risk from "
            "internet-based attacks that attempt to brute force credentials to gain admin "
            "access to the machine."
        ),
        categories=("Networking",),
        severity="Medium",
        user_impact="High",
        implementation_effort="Low",
        threats=("dataExfiltration", "dataSpillage", "maliciousInsider"),
        assessment_type="CustomPolicy",
        policy_definition_id=(
            "/providers/Microsoft.Authorization/policyDefinitions/22730e10-96f6-4aac-ad84-9383d35b5917"
        ),
    ),
    AzureAssessmentMetadata(
        assessment_id="ca039e75-a276-4175-aebc-bcd41e4b14b7",
        display_name="My organization security assessment",
        description=(
            "Assessment that my organization created to view our security assessment in "
            "Azure Security Center"
        ),
        categories=("Compute",),
        severity="Medium",
        user_impact="Low",
        implementation_effort="Low",
        threats=(),
        assessment_type="CustomerManaged",
        policy_definition_id="",
    ),
)

#: O catalogo por id -- a forma como o renderer o consulta.
AZURE_ASSESSMENT_BY_ID: dict[str, AzureAssessmentMetadata] = {
    avaliacao.assessment_id: avaliacao for avaliacao in AZURE_ASSESSMENT_CATALOGUE
}

#: A CORRESPONDENCIA entre a postura do ESTADO e a avaliacao oficial que ela representa.
#:
#: A chave e a postura do simulador (:data:`generate.constants.AZURE_DEFENDER_ASSESSMENT_POSTURES`);
#: o valor e o id de avaliacao que o CATALOGO oficial publica. A ligacao e uma declaracao do
#: simulador -- nenhuma pagina oficial diz que a postura "network-exposure" e a avaliacao
#: "bc303248-..." -- e por isso que ela esta aqui, nomeada, e nao escondida num renderer.
#:
#: O que a fonte publica e o VALOR (o nome oficial da avaliacao). O que o simulador declara e
#: a LIGACAO. As duas coisas ficam escritas, e o relatorio de proveniencia as publica.
ASSESSMENT_BY_POSTURE: dict[str, str] = {
    "endpoint-protection": "21300918-b2e3-0346-785f-c77ff57d243b",
    "network-exposure": "bc303248-3d14-44c2-96a0-55f5c326b5fe",
}


def assessment_of_posture(posture: str) -> AzureAssessmentMetadata | None:
    """A avaliacao oficial que a postura do estado representa, se ela representa uma.

    ``None`` quando a postura nao tem correspondencia declarada: ai o nome fica vazio, que e a
    resposta correta (e nao um valor inventado).
    """
    assessment_id = ASSESSMENT_BY_POSTURE.get(posture)
    if assessment_id is None:
        return None
    return AZURE_ASSESSMENT_BY_ID.get(assessment_id)


#: O efeito PUBLICA que desliga a politica -- "disabled is checked first to determine whether
#: the policy rule should be evaluated" (pagina de efeitos, lida em 2026-11-27). E o efeito
#: que faz a politica efetiva da avaliacao ser avaliada como OFF, que e a situacao que a
#: pagina de assessments exemplifica com a causa ``OffByPolicy``.
POLICY_EFFECT_DISABLED = "disabled"


@dataclass(frozen=True, slots=True)
class AzurePolicyAssignment:
    """Uma atribuicao de politica que pode DESLIGAR o calculo de uma avaliacao.

    A FORMA e a que a pagina "Policy Assignments - Create" publica para o recurso
    ``Microsoft.Authorization/policyAssignments``:

    * ``assignment_id`` -- o ``name`` do recurso de atribuicao (a ultima parte do id ARM
      ``.../providers/Microsoft.Authorization/policyAssignments/<name>``);
    * ``display_name`` -- o ``properties.displayName``;
    * ``policy_definition_id`` -- o ``properties.policyDefinitionId``, o id ARM da definicao
      de politica que a atribuicao aponta;
    * ``scope_id`` -- o ``properties.scope``, o escopo ARM onde a atribuicao vive;
    * ``effect`` -- o efeito a que a definicao atribuida e avaliada.

    O ``policy_definition_id`` e o id ARM da definicao de politica -- o mesmo id que o
    CATALOGO publica para a avaliacao (``policyDefinitionId``). E por ele que a avaliacao e a
    politica se ligam sem nenhum nome inventado dos dois lados.

    ``effect`` e o efeito da DEFINICAO (a pagina de efeitos publica que "Each policy
    definition in Azure Policy has a single effect in its policyRule", e a atribuicao o
    escolhe por parametro/override). O unico efeito que este modelo conhece para esta
    atribuicao e ``disabled`` -- o efeito publicado que faz a politica avaliada como OFF, que
    e a situacao que a propria pagina de assessments descreve ("The effective policy for the
    assessment was evaluated to off").

    ``display_name`` fica VAZIO de proposito: a pagina publica o membro, mas nenhuma pagina
    consultada publica um VALOR para a atribuicao que desliga o calculo desta avaliacao. Um
    rotulo inventado ("desliga a avaliacao de endpoint protection") seria um nome de policy
    que a Azure nao publica.
    """

    assignment_id: str
    scope_id: str
    policy_definition_id: str
    effect: str = POLICY_EFFECT_DISABLED
    display_name: str = ""


#: O literal que a pagina de "Assessments - List" publica para "a politica efetiva da
#: avaliacao foi avaliada como desligada" (``"cause": "OffByPolicy"``, no assessment
#: ``NotApplicable`` do exemplo de resposta).
ASSESSMENT_CAUSE_OFF_BY_POLICY = "OffByPolicy"


def policy_assignments_of(estate: object) -> tuple[AzurePolicyAssignment, ...]:
    """As atribuicoes de politica que o ESTADO carrega.

    O estado canonico tem a colecao ``azure_policy_assignments`` (:class:`CanonicalEstate`),
    e ela e lida aqui de forma OPCIONAL (``getattr``) -- o campo tem default vazio, entao um
    estado construido sem ele devolve uma tupla vazia, que e a resposta correta (e nao uma
    quebra).
    """
    bruto = getattr(estate, "azure_policy_assignments", ())
    return cast(tuple[AzurePolicyAssignment, ...], tuple(bruto))


def _escopo_contem(scope_id: str, recurso_id: str) -> bool:
    """A atribuicao neste escopo abrange o recurso avaliado?

    A heranca e a regra que a pagina de atribuicoes publica: "Policy assignments are
    inherited by child resources. For example, when you assign a policy to a resource group
    that policy applies to all resources in the group." O escopo e comparado por SEGMENTOS de
    caminho (e nao por prefixo de texto), para que ``/subscriptions/abc`` nao corresponda a
    ``/subscriptions/abcd/...``.
    """
    if not scope_id or not recurso_id:
        return False
    if scope_id == recurso_id:
        return True
    return recurso_id.startswith(scope_id.rstrip("/") + "/")


def cause_for_assessment(
    assessment_id: str,
    atribuicoes: tuple[AzurePolicyAssignment, ...],
    recurso_id: str = "",
) -> str | None:
    """A causa do estado da avaliacao, quando o ESTADO a justifica.

    A ligacao e pelo ``policyDefinitionId`` que o CATALOGO publica para a avaliacao: uma
    atribuicao que avalia a definicao dessa politica como ``disabled``, num escopo que
    abrange o recurso avaliado, e o que publica a causa ``OffByPolicy``. Sem isso, ``None``
    -- e o membro sai vazio, que e o que a pagina permite (ela nao publica dominio fechado,
    so o exemplo).
    """
    avaliacao = AZURE_ASSESSMENT_BY_ID.get(assessment_id)
    if avaliacao is None or not avaliacao.policy_definition_id:
        return None
    for atribuicao in atribuicoes:
        if (
            atribuicao.effect == POLICY_EFFECT_DISABLED
            and atribuicao.policy_definition_id == avaliacao.policy_definition_id
            and _escopo_contem(atribuicao.scope_id, recurso_id)
        ):
            return ASSESSMENT_CAUSE_OFF_BY_POLICY
    return None
