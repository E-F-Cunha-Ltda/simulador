# `security-hub-ocsf-export` — o export de findings do Security Hub em OCSF_JSON

> **Achado principal (ver secção 1.1):** o Security Hub **exporta** findings em
> dois formatos, e a superfície ASFF (`aws/security-hub-asff`) **não** é um deles.
> O `FindingsOutput.Format` aceita `CSV | OCSF_JSON`, e o OCSF é o artefato que a
> AWS **entrega**; o ASFF é o formato da **resposta da API**, que a superfície
> ASFF descreve corretamente. São duas superfícies do mesmo dado, com contratos
> distintos — e é por isso que este export existe.
>
> Esta spec descreve o **contrato do artefato exportado**: o formato
> newline-delimited, o destino em S3, e os caminhos de campo OCSF que a própria
> AWS publica na lista de `SelectedFields`.

## 1. Identificação

- **Nome oficial da superfície:** `FindingsOutput` — o export de findings do
  Security Hub para o Amazon S3, no formato `OCSF_JSON`.
- **Documentos oficiais e datas de consulta (2026-10-14, reconfirmado em 2026-11-27):**

| Documento | URL | Consultado em |
|---|---|---|
| "FindingsOutput" (a página da API: formato, `SelectedFields`, `ExportOutput`, `DestinationType`) — **fonte dos campos** | <https://docs.aws.amazon.com/securityhub/1.0/APIReference/API_FindingsOutput.html> | 2026-10-14 |
| "Exporting Security Hub findings to Amazon S3" (a operação de export, do User Guide; slug canônico `securityhub-v2-findings-export.html` — o antigo `securityhub-findings-export.html` redireciona para o índice) | <https://docs.aws.amazon.com/securityhub/latest/userguide/securityhub-v2-findings-export.html> | 2026-10-15 |
| "Security Hub OCSF" (o formato OCSF na perspetiva do Security Hub) | <https://docs.aws.amazon.com/securityhub/latest/userguide/securityhub-ocsf.html> | 2026-10-15 |
| "AWS OCSF extension" (o que a extensão da AWS acrescenta ao OCSF) | <https://docs.aws.amazon.com/securityhub/latest/userguide/ocsf-aws-extension.html> | 2026-10-15 |

- **Versão/schema de referência:** o OCSF. A **última revisão lançada** verificada
  (2026-10-15, via a API de releases do repositório `ocsf/ocsf-schema`) é a
  **1.9.0**. A revisão que o *export* usa **não** é documentada pela AWS — ver
  secção 4.

### 1.1 O mecanismo de export existe — confirmado

| Item | O que a documentação afirma | Fonte |
|---|---|---|
| Formatos aceitos | `FindingsOutput.Format` aceita `CSV` e `OCSF_JSON`. | `API_FindingsOutput.html` |
| Forma do arquivo OCSF | "OCSF_JSON produces **newline-delimited JSON records** in the Open Cybersecurity Schema Framework (OCSF) format used elsewhere in Security Hub". | `API_FindingsOutput.html` |
| Destino | `DestinationType` aceita **apenas** `S3`. | `API_FindingsOutput.html` |
| Tipo de dado | `ExportOutput` — `FINDINGS` é o único membro aceito. | `API_FindingsOutput.html` |
| Principal de serviço | `exportv2.securityhub.amazonaws.com` — o serviço que escreve no bucket. | `API_FindingsOutput.html` |
| Seleção de campos | `SelectedFields` **não** se aplica a `OCSF_JSON`: o formato inclui cada finding por completo. A lista de valores válidos da API é usada aqui como **catálogo de campos** do formato, não como mecanismo de seleção. | `API_FindingsOutput.html` |

### 1.2 Onde este artefato **chega** — e o que falta

| Item | Estado | Fonte |
|---|---|---|
| Loja de destino | **S3** — `DestinationType` só aceita `S3`. | `API_FindingsOutput.html` |
| Caminho do objeto | **NÃO DOCUMENTADO.** A AWS publica apenas `ObjectPrefix` (até 512 caracteres), que é prefixado às chaves dos objetos. Não há template de particionamento, número de partes nem convenção de nome de arquivo publicados para este export. | `API_FindingsOutput.html` |
| Compressão / encoding / manifesto | **Não declarados** para este export. | — |
| **Publicação pela camada de entrega** | **NÃO** — o export existe e é fiel, e nenhum entregador o publica. Esta é uma das **10 lacunas de entrega**. | `fidelity --destinations` |
| Destino alternativo | Nenhum. O `DestinationType` não oferece outra opção. | `API_FindingsOutput.html` |

## 2. Campos

Os nomes de coluna desta spec são **os que a própria AWS publica** na lista de
`SelectedFields` do `FindingsOutput` — por exemplo `metadata.uid`,
`cloud.account.uid`, `finding_info.title`, `compliance.status`. Eles **não** foram
deduzidos do repositório normativo do OCSF: as duas fontes diferem em forma de
caminho (o OCSF usa `resource` singular, com `@deprecated`; a AWS publica
`resources`), e quando a AWS publica o caminho, é a AWS que vale.

### 2.1 O conjunto `ocsf-finding` — 29 campos, no nível de um registro

Uma linha do arquivo newline-delimited carrega um registro OCSF.

| Caminho | Tipo | Estado | Observação |
|---|---|---|---|
| `metadata` | object | verificado | Continente: a AWS publica caminhos que passam por dentro dele (`metadata.uid`, `metadata.product.name`). |
| `metadata.uid` | string | verificado | — |
| `metadata.product` | object | verificado | Continente. |
| `metadata.product.name` | string | verificado | — |
| `metadata.product.vendor_name` | string | verificado | — |
| `cloud` | object | verificado | Continente: publica `cloud.account.name`, `cloud.account.uid`, `cloud.provider` e `cloud.region`. |
| `cloud.account` | object | verificado | Continente. |
| `cloud.account.name` | string | verificado | — |
| `cloud.account.uid` | string | verificado | — |
| `cloud.provider` | string | verificado | — |
| `cloud.region` | string | verificado | — |
| `compliance` | object | verificado | Continente. |
| `compliance.status` | string | verificado | — |
| `finding_info` | object | verificado | Continente. |
| `finding_info.title` | string | verificado | — |
| `finding_info.desc` | string | verificado | — |
| `finding_info.types` | string[] | verificado | — |
| `finding_info.uid` | string | verificado | — |
| `finding_info.created_time_dt` | string | verificado | — |
| `activity_name` | string | verificado | — |
| `resources` | object[] | verificado | — |
| `resources.name` | string | verificado | — |
| `resources.provider` | string | verificado | — |
| `resources.region` | string | verificado | — |
| `resources.type` | string | verificado | — |
| `severity` | string | verificado | Deixou de ser lacuna em 2026-10-15. |
| `severity_id` | int | verificado | Deixou de ser lacuna em 2026-10-15. |
| `status` | string | verificado | — |
| `status_id` | int | verificado | — |

### 2.2 `severity` e `severity_id` — como foram fechados

O `severity_id` estava declarado como *"a tabela não foi lida nesta execução"* — e
era verdade. `base_event.json` não existe em nenhuma tag do OCSF: os atributos
base vivem no `dictionary.json` da raiz (258 KB na tag 1.6.0), grande demais para
leitura web direta. O enum foi lido no `dictionary.json` da **1.6.0**
(0 Unknown, 1 Informational, 2 Low, 3 Medium, 4 High, 5 Critical, 6 Fatal,
99 Other) e reconferido na **1.9.0**, onde é **idêntico** — o que fecha a lacuna
sem depender da revisão do export, que continua não documentada.

### 2.3 Escopo declarado

Esta spec fixa o contrato dos campos que o **estado sustenta emitir**. A lista de
`SelectedFields` do `FindingsOutput` publica cerca de **120 caminhos OCSF**
válidos (`vulnerabilities.*`, `malware.*`, `databucket.*`, `evidences.*`,
`resources.image.*`, …); os que não são emitidos ficam **fora** deste contrato —
e não como coluna obrigatória vazia. Ampliar o escopo é uma decisão com
evidência própria, não um efeito colateral.

## 3. O que a documentação **não** afirma sobre a classe

O repositório normativo do OCSF foi consultado e **não** confirma qual classe o
export emite: a lista da AWS mistura campos de compliance, de vulnerabilidade, de
malware e de databucket, o que indica que o export **não** usa a classe
`compliance_finding` (uid 3) como envelope. Escrever a spec contra essa classe
por analogia teria posto uma suposição dentro do contrato — foi o que esta
investigação evitou.

## 4. Campos não comprovados

| Item | Estado | Motivo |
|---|---|---|
| `metadata.version` | UNVERIFIED | O OCSF declara `version` como obrigatório no objeto `metadata`, e a AWS **não** afirma qual revisão do schema o export usa. A última revisão **lançada** foi verificada (1.9.0, via a API de releases do repositório) — mas a `main` traz `1.10.0-dev`, que é pré-lançamento e não serve para campo obrigatório. Nenhuma página da AWS consultada afirma qual revisão o export usa, e escrever 1.9.0 seria **afirmar** isso. |
| `class_uid` / `category_uid` / `type_uid` | UNVERIFIED | O OCSF identifica a classe e a categoria por identificadores numéricos no envelope do evento. A lista de campos da AWS **não** publica nenhum deles, e nenhuma página consultada afirma qual classe o export emite. |
| Layout de particionamento dos objetos exportados | UNVERIFIED | A AWS publica apenas `ObjectPrefix` (até 512 caracteres) como prefixo prefixado às chaves dos objetos; não há template de particionamento, número de partes nem convenção de nome de arquivo publicados. |
| `compliance.assessments` / `compliance.control` / `compliance.standards` | UNVERIFIED | Os caminhos **são** publicados pela AWS, e o estado **não** carrega framework, controle nem avaliação: o mapeamento ASFF do mesmo achado também emite `Compliance: None`. Publicar a coluna vazia seria afirmar que o export entrega um campo que o estado não consegue preencher. |

## 5. Divergências conhecidas

- **Esta superfície e a superfície ASFF são o mesmo dado em contratos
  diferentes.** O `FindingsOutput.Format` aceita `CSV | OCSF_JSON` — e o ASFF
  **não** está nessa lista. O ASFF é o formato da resposta da API de findings.
  A distinção importa porque o D3 (consumo pelo CloudPilot) foi construído sobre
  a ASFF, e a AWS **exporta** o OCSF.
- **`SelectedFields` não seleciona nada em `OCSF_JSON`.** A lista de valores
  válidos é usada nesta spec como **catálogo de campos** do formato. Usá-la como
  mecanismo de seleção seria afirmar um comportamento que a documentação não
  descreve para este formato.
- **O caminho no S3 é desconhecido.** A AWS publica o `ObjectPrefix`, e só.
  Qualquer layout de partição que esta spec afirmasse seria dedução.
