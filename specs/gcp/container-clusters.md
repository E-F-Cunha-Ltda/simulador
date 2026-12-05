# `container-clusters` — Kubernetes Engine `clusters`

## 1. Identificação

- **Superfície:** `Kubernetes Engine` → `locations` → `clusters`
  (`projects.locations.clusters.list`).
- **Documentos oficiais e datas de consulta:**

| Documento | URL | Consultado em | Relido em |
|---|---|---|---|
| Method: `projects.locations.clusters.list` (path, query, envelope da resposta) | <https://docs.cloud.google.com/kubernetes-engine/docs/reference/rest/v1/projects.locations.clusters/list> | 2026-10-27 | 2026-11-27 |
| REST Resource: `projects.locations.clusters` (`Cluster`, `MasterAuth`) | <https://docs.cloud.google.com/kubernetes-engine/docs/reference/rest/v1/projects.locations.clusters> | 2026-10-27 | 2026-11-27 |
| REST Resource: `ListClustersResponse` (`clusters[]`, `missingZones[]`) | <https://docs.cloud.google.com/kubernetes-engine/docs/reference/rest/v1/ListClustersResponse> | 2026-10-27 | 2026-11-27 |

- **Fonte de máquina:** <https://container.googleapis.com/$discovery/rest?version=v1> — a
  mesma API v1 cuja tabela de propriedades a página de `Cluster` renderiza. As duas
  trazem os mesmos nomes para **86 dos 87** membros de `Cluster` (o discovery acrescenta
  `parentProductConfig`, que a página renderizada não traz). O endpoint de discovery
  **não** é `source_url` de nenhuma coluna: a citação de cada coluna é a página de
  documentação, legível por uma pessoa.
- **Versão:** Kubernetes Engine API **v1**, host `container.googleapis.com`.

### 1.1 O que a releitura de 2026-11-27 mudou

A releitura das mesmas três páginas **não achou nada novo** — a página de
`ListClustersResponse` (last updated 2026-04-15) publica exatamente dois membros, e a
página de `projects.locations.clusters` (last updated 2026-09-02) renderiza 86 membros de
`Cluster` no seu JSON representation (87 com o `parentProductConfig` do discovery). A
enumeração de membros foi conferida membro a membro: os 71 nomes que a spec lista como
"the remaining published members" são **exatamente** os 87 publicados menos os 16
nomeados individualmente — nem sobra nem falta.

O que a releitura mudou foi o **estado** desta superfície, e por isso a secção 6.

## 2. Mecanismo

1. `GET https://container.googleapis.com/v1/{parent=projects/*/locations/*}/clusters`
   lista os clusters de um projeto em uma zona ou região.
2. O `parent` é obrigatório, no formato `projects/*/locations/*`. `Location "-"`
   corresponde a todas as zonas e todas as regiões.
3. A requisição **não tem corpo** ("The request body must be empty"), e o método
   **não publica parâmetro de paginação**.
4. A resposta é um `ListClustersResponse`: o array `clusters` e o array `missingZones`.

Os parâmetros de query `projectId` e `zone` são **deprecados** na própria página e
foram substituídos pelo `parent`; por isso a rota aceita apenas a forma do `parent`.

Isso **não é um export de arquivo**: é uma resposta de API do plano de controle. Não há
blob, partição, compressão ou manifesto documentado.

## 3. Envelope e item

Resposta do `list`:

```json
{
  "clusters": [ { "object (Cluster)" } ],
  "missingZones": [ "string" ]
}
```

`Cluster` (os membros que o simulador publica):

```json
{
  "name": "string",
  "selfLink": "string",
  "endpoint": "string",
  "location": "string",
  "masterAuth": { "clusterCaCertificate": "string" }
}
```

| Campo | Tipo | Descrição |
|---|---|---|
| `clusters` | array | lista de clusters do projeto na zona indicada, ou em todas |
| `missingZones` | array | zonas cuja listagem pode estar incompleta |
| `name` | string | nome do cluster |
| `selfLink` | string | URL definida pelo servidor para o recurso — **divergência declarada** (§4.2) |
| `endpoint` | string | endpoint master do cluster — **divergência declarada** (§4.1) |
| `location` | string | zona ou região onde o cluster reside |
| `masterAuth.clusterCaCertificate` | string | certificado público, em base64, que é a raiz de confiança do cluster |

A **tipagem** de cada membro é publicada: a página de `Cluster` traz a representação JSON
com o tipo de cada campo (`"name": string`, `"masterAuth": { "object (MasterAuth)" }`) e a
página de `MasterAuth` traz `"clusterCaCertificate": string`. É essa tipagem publicada — e
não uma inferência — que permite ao gerador escrever um artefato **tipado**, ao contrário do
dataset clássico de custo da Microsoft (§6).

## 4. O que o simulador projeta

O caminho é `emulators/gcp-sim/gcp_sim/projections/container.py` (a projeção) e
`emulators/gcp-sim/gcp_sim/routers/container.py` (a rota). A rota servida é
`GET /container/v1/projects/{project}/locations/{location}/clusters`.

- `name` = `Resource.resource_name`; `location` = `Resource.region_id` (o estate
  registra uma **região**, e o `location` publicado aceita zona ou região).
- `selfLink` = o **nome canónico do recurso**,
  `projects/<projeto>/locations/<região>/clusters/<nome>`, montado com três campos que o
  estate carrega — ver §4.2.
- `endpoint` = `<uuid>.container.googleapis.com` (um **host**, sem esquema), derivado do
  uuid do próprio recurso: estável entre chamadas e único por cluster.
- `masterAuth.clusterCaCertificate` = um certificado X.509 real (Ed25519), em PEM,
  codificado em base64 como a documentação publica. A chave privada é derivada do uuid,
  usada para assinar e descartada: **nunca** é publicada. A assinatura Ed25519 é
  determinística por construção (RFC 8032), então o mesmo cluster carrega o **mesmo**
  certificado em qualquer processo e qualquer restart; a janela de validade é fixa, para
  que o relógio também não mude o valor.
- `missingZones` é publicado **vazio**: o campo diz "a listagem pode estar faltando
  essas zonas", e o estate não modela nenhuma zona que o emulador deixou de responder.
- Um projeto ou uma localização que o estate não carrega **seleciona nada** (array
  vazio), em vez de 404 — a mesma regra dos routers irmãos.

### 4.1 Divergência declarada: o `endpoint` não é um endereço IP

A tabela de campos publica `endpoint` como *"Output only. The IP address of this cluster's
master endpoint"*. O estate **não** carrega endereço para um cluster, e um IP
inventado seria um número que o estate nunca afirmou. O simulador publica um **host**
no lugar do endereço, sem esquema: a mesma frase da documentação mostra o endpoint sendo
usado em `https://username:password@endpoint/`, ou seja, o esquema é do cliente
(página consultada em 2026-12-04:
https://docs.cloud.google.com/kubernetes-engine/docs/reference/rest/v1/projects.locations.clusters).
O CloudPilot faz exatamente isso (`f"https://{endpoint}"`, `providers/gcp.py`); até
2026-12-04 o simulador publicava `https://<uuid>.container.googleapis.com` e toda leitura
GKE do consumidor discava `https://https://...` (medido pelo contrato A11 da FEAT-006).

A divergência é **declarada**, não silenciosa: está nesta seção, na nota da spec
(`notes`) e na lacuna "the endpoint as an IP address (the published wording of the
member)". Um consumidor que exija um IP precisa saber que o simulador não publica um.

### 4.2 Divergência declarada: o `selfLink` é um nome, não uma URL

A tabela de campos publica `selfLink` como *"Output only. Server-defined URL for the
resource"*. O que o simulador publica é o **nome canónico do recurso**,
`projects/<projeto>/locations/<região>/clusters/<nome>` — que é a forma que o *path
template do próprio método* publica (`{parent=projects/*/locations/*}/clusters/{cluster}`)
e cujos segmentos são todos campos que o estate carrega (o projeto que possui o
cluster, a região em que ele está e o seu próprio nome).

O nome **é** publicado; a **URL** não é: a página consultada não publica nenhuma forma de
URL para este membro, e a forma `https://<host>/v1/<nome>` — que é a convenção das APIs
do Google — não está escrita em lado nenhum da documentação lida. Escrever uma URL aqui
seria inventar a forma que o provedor não publica.

A divergência é **declarada**: está nesta seção, na nota da spec, na descrição da coluna
e na lacuna "the selfLink as a URL (the published wording of the member)".

### 4.3 O artefato

`tools/synthetic_clouds/render/gcp_container_clusters.py` produz a resposta que o método
devolve, em quatro arquivos que são **uma** resposta partida por conjunto:

| Ficheiro | Conjunto da spec |
|---|---|
| `clusters-response.json` | `list-clusters-response` — o envelope |
| `clusters.json` | `cluster` — um registo por cluster |
| `master-auth.json` | `master-auth` — o objeto `MasterAuth`, achatado |
| `request-parameters.json` | `request-parameters` — o `parent` que cada envelope responde |

A granularidade é o **projeto**, com a localização `"-"` — o curinga que o método
publica ("Location '-' matches all zones and all regions"): um envelope carrega todos os
clusters do projeto, e cada registo diz em que localização está. Os três ficheiros
chatos são **derivados do envelope**, nunca montados em paralelo, para que não possam
divergir.

## 5. Não comprovado

| Item | Motivo |
|---|---|
| o envelope `clusters[]`/`missingZones[]` do `ListClustersResponse` | documentado na página do `ListClustersResponse` (consultada em 2026-10-27, relida em 2026-11-27) e servido pela rota; o valor canônico é o da lista que o estate carrega |
| o membro `name` de `Cluster` | documentado na página de `Cluster` (2026-10-27, relida em 2026-11-27); a rota serve o `resource_name` do estate, canônico para este simulador |
| o membro `endpoint` de `Cluster` | documentado como *"The IP address of this cluster's master endpoint"*; a rota serve um host derivado do uuid, sem esquema — ver §4.1: o **valor canônico** (o endereço do provedor) é o que não existe aqui |
| o membro `location` de `Cluster` | documentado na página de `Cluster` (2026-10-27, relida em 2026-11-27); a rota serve a região do estate |
| o membro `masterAuth.clusterCaCertificate` de `Cluster` | documentado como *"Base64-encoded public certificate that is the root of trust for the cluster"*; a rota serve um certificado sintético derivado do uuid, **não** emitido pelo provedor — falta o valor canônico |
| `selfLink` como URL (a redação publicada do membro) | ver §4.2: o publicado é o nome canónico do recurso, e a página não publica forma de URL |
| `currentMasterVersion`, `currentNodeVersion` | o estate não modela versão de Kubernetes: o `sku_id` nomeia o SKU de **node** que ele cobra, que não é a versão do master nem a do node |
| `nodePools`, `nodeConfig`, `nodePoolDefaults`, `initialNodeCount`, `currentNodeCount` | o estate carrega uma linha por cluster, e nenhum pool dentro dele |
| `network`, `subnetwork`, `networkConfig`, `ipAllocationPolicy`, `clusterIpv4Cidr`, `servicesIpv4Cidr` | o estate não modela plano de endereçamento nem VPC de um cluster |
| `status`, `statusMessage` | o estate é uma linha de base de custo, não uma máquina de estado do plano de controle |
| `createTime`, `expireTime`, `id` | o estate afirma nenhum instante de criação e não carrega o id do provedor |
| `zone` | o estate registra uma região e nada mais fino; `location` carrega a região. O próprio campo está deprecado em favor de `location` |
| `addonsConfig`, `privateClusterConfig`, `databaseEncryption`, `releaseChannel`, `loggingService`, `monitoringService`, `resourceLabels`, `labelFingerprint`, `workloadIdentityConfig`, `securityPostureConfig`, `notificationConfig`, `maintenancePolicy`, `autoscaling`, `verticalPodAutoscaling`, `autopilot` | o estate não modela nenhum deles |
| `masterAuth.clientKey` | é uma **chave privada**: o simulador deriva uma para assinar o certificado da CA e nunca a publica |
| `masterAuth.clientCertificate`, `masterAuth.clientCertificateConfig` | o estate não modela configuração de certificado de cliente |
| `masterAuth.username`, `masterAuth.password` | o estate não modela conta de autenticação básica; a própria página marca a autenticação básica como deprecada |
| os demais membros publicados de `Cluster` (71 nomes listados na spec) | o estate não modela nenhum deles; estão listados um a um na spec para que nenhum membro publicado desapareça da contabilidade — e a enumeração foi conferida membro a membro em 2026-11-27 |
| `endpoint` como endereço IP (a redação publicada do campo) | ver §4.1: a divergência é declarada, e a lacuna registra o que a documentação publica e o que o simulador entrega |
| as variantes zonal (`projects.zones.clusters.list`) e agregada (`projects.aggregated.clusters.list`) da mesma listagem | ambas existem na mesma versão da API e devolvem o mesmo `ListClustersResponse`; só a forma regional é servida. É limite de escopo desta superfície, não afirmação de que não existam |
| os parâmetros de query deprecados `projectId` e `zone` | a própria página os marca como substituídos pelo `parent` |
| a alcançabilidade do `endpoint` publicado | ele nomeia o endpoint master do cluster e é derivado do uuid; o emulador não hospeda nenhum API server do Kubernetes atrás dele |

## 6. Fidelidade

- Spec de máquina: `specs/gcp/container-clusters.schema.json` — **quatro conjuntos**
  (`list-clusters-response`, `cluster`, `master-auth`, `request-parameters`), com **9
  colunas**, todas tipadas pela documentação.
- Renderer: `tools/synthetic_clouds/render/gcp_container_clusters.py`
  (`gcp_container_clusters`) — produz os quatro artefatos de §4.3.
- Teste golden: `tools/synthetic_clouds/tests/test_gcp_container_clusters.py` (27 casos) —
  confronta cada artefato com o seu conjunto da spec, arquivo a arquivo.
- Teste do emulador: `emulators/gcp-sim/tests/test_container.py` (12 casos: o contrato
  publicado é conferido em execução).

### 6.1 Porque esta superfície deixou de estar bloqueada

`fidelity --matrix` separa as superfícies em três estados, e esta passou de `blocked` para
`implemented` porque as três condições passaram a fechar:

- **a documentação sustenta a geração** — a página de `Cluster` publica o **tipo** de cada
  membro servido, e o `ListClustersResponse` publica o envelope. Sem tipo publicado, uma
  coluna não pode receber valor (é a regra que ainda segura o dataset clássico de custo da
  Microsoft, §6.2);
- **existe renderer registado** — `gcp_container_clusters`, que produz a resposta que a
  rota devolve;
- **existe teste golden que confronta o artefato com a spec** — 27 casos, arquivo a arquivo.

A versão anterior desta spec declarava `columns: []` e cinco "temas" como `unverified`, com
o motivo *"falta o artefato contra o qual provar o valor"*. Esse motivo era circular: a
falta do artefato era a razão de não haver renderer, e a falta de renderer era a razão de
não haver artefato. Um sibling da mesma família (`gcp/compute-instances-rest`, que também
é uma resposta de API) já tinha renderer e teste golden — a ausência aqui era um
**registo desatualizado**, não uma impossibilidade. O registo corrigido é o que §4.3 e o
renderer descrevem.

### 6.2 O que a outra superfície bloqueada ensaya aqui

O dataset clássico de custo da Microsoft (`azure/cost-management-export-cost-details`) está
bloqueado pelo motivo oposto: a Microsoft publica **nomes de coluna sem tipos**, e em
cinco conjuntos disjuntos (EA, MCA, MPA, CSP, PayG), de modo que não há coluna tipada nem
lista única contra a qual um renderer pudesse ser conferido. Aqui a documentação publica o
**tipo**; lá não publica. É a diferença entre "a documentação não sustenta" e "a
documentação sustenta" — e é por isso que uma superfície tem renderer e a outra, não.
