# Cobertura Kubernetes por aba e nuvem (contrato A11, medido)

> Medido em 2026-12-04 com o código **real** do CloudPilot (`D:\Projetos\cloudpilot-deploy`, commit `2c2e4258`,
> somente leitura) contra os três clusters kwok locais (`deploy/k8s-kwok`) e os simuladores. Contrato:
> `tests/contract_cloudpilot/` (71 testes, todos passando, 170 s), rodado com o interpretador do CloudPilot:
>
> ```powershell
> $env:K8S_CONTRACT='1'; $env:PYTHONDONTWRITEBYTECODE='1'
> D:\Projetos\cloudpilot-deploy\backend\.venv\Scripts\python.exe -m pytest tests\contract_cloudpilot -p no:cacheprovider -q
> ```
>
> Pré-requisitos: `cluster.ps1 -Action up|seed|karpenter -Cloud all` e `tests/contract_cloudpilot/export_billing.py`
> (venv do gerador). Os simuladores, o front dos apiservers, um PostgreSQL descartável e o emulador de BigQuery sobem
> pelo próprio harness (`_stack.py`), só em loopback.

Cada célula diz o que o teste **prova** contra os valores esperados do estate (bundle + o que o seeder escreve), nunca
contra números copiados da saída. **OK** = asserção passando contra o esperado. **LIMITE** = diferença asserida com o
motivo (o teste falha se o comportamento mudar). **ACHADO** = defeito do CloudPilot observado e asserido, registrado em
A13; nada foi alterado no repositório do CloudPilot.

## Como o produto é chamado

- **Rede:** os hostnames reais (`*.eks.amazonaws.com`, `*.azmk8s.io`, `<uuid>.container.googleapis.com`,
  `management.azure.com`, `login.microsoftonline.com`, `container.googleapis.com`, `oauth2.googleapis.com`,
  `bigquery.googleapis.com`, `sts.*`, `eks.us-east-1.amazonaws.com`) resolvem para relays em `127.77.0.N:443`
  (`_net.py`, que corrige `getaddrinfo` **e** `socket.connect`: o httplib2 do `googleapiclient` conecta por nome).
  Qualquer nome de nuvem real **sem rota é recusado**. TLS verificado com a CA do front; SNI e `Host` reais.
- **Banco:** PostgreSQL 16 descartável, tabelas criadas pelo `Base.metadata` do próprio CloudPilot (`k8s_*`,
  `cloud_accounts`, `workspaces`, `audit_logs` e o fecho de FKs) e um `focus_cost_records` com as colunas da migração
  048 que `cur_cluster_cost` lê. Linhas semeadas iguais às que `deploy/vps02/bin/seed_hml_accounts.py` escreve pela API.
- **Credenciais:** cifradas com o Fernet legado que `app.core.security.decrypt_credential` lê, com chave gerada por
  execução (nunca gravada).
- **Sync:** `tasks/k8s_finops_sync._sync_cluster` real, 7 dias consecutivos (2026-02-04..10) por nuvem.

## Matriz aba × nuvem

| Aba | Dado | EKS | AKS | GKE |
|---|---|---|---|---|
| Overview | cluster registrado em `clusters` e `cluster_account_map` | OK | OK | OK |
| Overview | custo do dia = estate | OK (CUR/FOCUS por tag `aws:eks:cluster-name`, tier RESOURCE_TAG) | OK com **ACHADO**: `_sum_query_rows` soma o `UsageDate` (20260210) ao custo | OK (export detalhado por `goog-k8s-cluster-name`, custo líquido de créditos; via o proxy de BigQuery do gcp-sim, ver abaixo) |
| Overview | rateio por namespace (requests) | OK (fórmula EKS 0,5/0,5, aws.py:1311) | OK (0,6/0,4, azure.py:1129) | OK (0,6/0,4) |
| Overview | uso vivo (metrics.k8s.io), `collection_method=k8s_metrics_api` | OK | OK | OK |
| Overview | storage/network | LIMITE: 0 no modo nativo | LIMITE: 0 | LIMITE: 0 |
| Overview | `estimated` | OK | **ACHADO**: só em `metadata`, o campo tipado fica `False` | OK |
| Allocation | namespaces, % somando 100, modelos `request` e `actual_usage` | OK | OK | OK |
| Allocation | workload | OK (`replicaset/<rs>`, aws.py:422) | OK (nome do dono do 1º pod) | OK (nome do dono do 1º pod) |
| Allocation | team/environment/product | OK com **ACHADO**: labels do Deployment nunca chegam (o workload é `<kind>/<rs>`), autotag preenche | OK com **ACHADO**: só StatefulSet/DaemonSet acham o objeto; Deployment cai no autotag | OK com o mesmo ACHADO do AKS |
| Allocation/Chargeback | `cpu_cost + memory_cost` = total da linha | **ACHADO**: `cpu = custo × cpu_pct`, `mem = custo × mem_pct` (fatias do cluster); modelo `request` reporta fração | OK | OK |
| Chargeback | `actual_usage`, `request`, `showback` por team | OK | OK | OK |
| Chargeback | `department` | OK com **ACHADO**: sem autotag, sempre `unassigned` | OK com o mesmo ACHADO | OK com o mesmo ACHADO |
| Rightsizing | 7 dias consecutivos `k8s_metrics_api` → recomendações `ready` | OK | OK | OK |
| Governance | compliance e tagging (violações = namespaces sem team/environment/product) | OK | OK | OK |
| Nodes | detector de add-ons (karpenter, provider NodeClass, vpa, goldilocks, metrics-server; sem cluster-autoscaler/prometheus) | OK (`karpenter_aws`) | OK (`aks_nap`) | OK (`karpenter_gcp`) |
| Nodes | NodePool/NodeClaim/NodeClass com kinds e versões reais | OK (EC2NodeClass v1) | OK (AKSNodeClass v1beta1) | OK (GCENodeClass v1alpha1) |
| Nodes | `kwok-lab` (D2) | LIMITE: `KWOKNodeClass`, `providerID kwok://` | LIMITE | LIMITE |
| Nodes | métricas do Karpenter por `service_proxy` | **ACHADO**: `_read_service_proxy` usa `call_api(..., _preload_content=False)`, recusado pelo cliente kubernetes 37 (venv 37.0.1, lock 37.0.3) → `service_proxy_unreachable`; o mesmo caminho do apiserver lido pelo cliente e parseado pelo `build_metrics` do produto = estate: OK | LIMITE: AKS sem Service `karpenter` (NAP gerenciado), 404 | igual ao EKS: ACHADO + OK pelo caminho do apiserver |
| Nodes | modo `prometheus` | LIMITE: `validate_outbound_endpoint` recusa IP privado; com o guard substituído só nesse teste, o scrape real do produto lê o shim: OK | — | — |
| Nodes | inventário por nodepool/capacity_type/instance_type/zona, `providerID` real dos nós semeados | OK | OK | OK |
| Nodes | preço do nó (Price List) | OK desde 2026-12-07: o `capacitystatus=Used` que o produto filtra é documentado (dicionário do CUR, `product/capacitystatus`) e o catálogo do `aws-sim` passou a emiti-lo — `t3.medium` resolve o preço do bundle. Sem preço em AKS/GKE (o produto só precifica pelo Price List da AWS) | — | — |
| Nodes | NAP | — | OK (`nodeProvisioningProfile.mode=Auto`) | OK (`enableNodeAutoprovisioning`, pool `nap-default`) |
| Operations | nodes, pods, Deployments | OK | OK | OK |
| Operations | eventos: dedupe por motivo + objeto | OK (janela aberta até o evento mais antigo do estate) | OK | OK |
| Operations | eventos na janela do produto (1 h de relógio real) | OK: o tick redata os eventos semeados para o seu relógio, mantendo a idade de cada um (`event_stamp = at - (as_of - created_at)`, field manager `sim-tick`); dedupe e contagens iguais ao bundle | OK | OK |
| Operations | caminho privado SSM (Karpenter) | OK (`collect_karpenter_crds` = leitura direta) | — | — |
| Operations | SSM readSets ops/nodes/metrics/consolidation | OK: o `ssm_node` do aws-sim roda o programa do próprio documento SSM do CloudPilot contra o apiserver do cluster (relay em loopback com o token estático); o nó é escolhido pelo `amiType` do node group (`AL2023_x86_64_STANDARD`) | — | — |
| Config | discover-clusters | OK (ARN) | OK (id ARM) | OK (selfLink completo) |
| Config | test-connection do provedor | OK (STS) | OK (Resource Groups-List, rota nova no azure-sim) | OK |
| Config | cliente READ do apiserver (EKS presigned STS, AKS listClusterUserCredential + AAD, GKE token Google), CA verificada | OK | OK | OK |
| Config | kubeconfig com token estático (`ConnectionTester`) | OK | — | — |
| Ações (escritas) | NodePool set_limits/consolidation/disruption_budgets/weight (fidelidade e `kwok-lab`), SSA `cloudpilot`, `dryRun=All`, rollback | OK | recusado `unsupported_provider` (OK) | recusado `unsupported_provider` (OK) |
| Ações | conflito de `managedFields` (campo do `sim-seed`) recusado com o dono | OK | — | — |
| Ações | goldilocks enable/disable (label do namespace) | OK | — | — |
| Ações | `workload.apply_requests` em Deployment e StatefulSet, pods seguem por kcm + KWOK | OK | — | — |
| Ações | power schedule: proteções (opt-in, HPA), scale-to-zero e restore pelo subresource `scale`, CronJob suspend/resume | OK | — | — |
| Ações | revalidação de `resourceVersion` entre dry-run e apply | **ACHADO**: controllers que escrevem status (Karpenter, rollout) movem a versão; o chamador precisa redesenhar a mudança (até 3 tentativas no teste) | — | — |
| Ações | logs/exec de pod | OK: nenhum uso em `backend/app` (`read_namespaced_pod_log`, `connect_get_namespaced_pod_exec`, `pods/log`, `pods/exec`) | — | — |
| CUR (decisão 4) | CUR legado publicado pelo entregador real no S3 do aws-sim e lido pelo `CurS3Reader` + parser do produto pela conta | OK (custo do dia do cluster = estate) | — | — |
| CUR | tag do cluster no CUR legado | **ACHADO**: o parser só lê `resourceTags/user:*`; `resourceTags/aws:eks:cluster-name` é descartada e o tier RESOURCE_TAG não casa (cai no tier da conta inteira). O FOCUS 1.2 preserva | — | — |
| Cenário | AKS e GKE privados (endpoint sem rota) | — | OK (SIM-AG-1b): o `azure-sim` publica `apiServerAccessProfile` (`enablePrivateCluster: true`, `enablePrivateClusterPublicFQDN: false`) e `privateFQDN` no cluster listado, e o `gcp-sim` publica `controlPlaneEndpointsConfig` (IP público desligado, endereço interno, endpoint DNS). O congelamento do cenário público é garantido por teste em cada emulador. O **teste da classificação** (`private_no_route` / `public_restricted` na variante DNS) dependia da AG-1b do CloudPilot, **mergeada** (PR #613) e verificada na HML: a corrida final do marco M7 (2026-12-21) mediu `reachability=private_no_route` nos três clusters (EKS, AKS e GKE) com o cenário privado ligado | OK (SIM-AG-1b): o `gcp-sim` publica `controlPlaneEndpointsConfig` (`enablePublicEndpoint: false`, `privateEndpoint` RFC 1918, `dnsEndpointConfig.endpoint` = `uid.<location>.gke.goog`, `allowExternalTraffic: false`); a variante `GCP_SIM_GKE_DNS_ONLY_CLUSTERS` publica o cluster **com rota** (DNS aberto, IP público desligado), que o front aceita |

## Achados A13 (CloudPilot, só registrados)

Observados em 2026-12-04. Nada foi alterado no CloudPilot.

1. `addons/karpenter/reader.py::_parse_nodepool` trata `status.conditions` como dict; o objeto real é uma lista
   (registro herdado da análise de cobertura).
2. `NodeClaim.node_name` vem do label `kubernetes.io/hostname` e não de `status.nodeName` (herdado).
3. Os requisitos do NodePool só são lidos de `node.kubernetes.io/instance-type` (herdado).
4. `providers/azure.py` depende de `properties` na listagem de recursos (herdado; o azure-sim continua a emiti-lo).
5. `provider_type=opencost` marca `collection_method=opencost_prometheus`, que não é elegível para rightsizing (herdado).
6. Escritas só AWS (`cluster_api._resolve_write_connection`, `unsupported_provider`) (herdado, asserido).
7. storage/network = 0 no modo nativo (herdado, asserido).
8. `department` não tem autotag (herdado, asserido).
9. **Novo:** `metrics_source._read_service_proxy` passa `_preload_content=False` a `ApiClient.call_api`, que o cliente
   kubernetes 37 não aceita: o modo `service_proxy` devolve `service_proxy_unreachable` em qualquer cluster.
10. **Novo:** `providers/azure.py::_sum_query_rows` soma o `UsageDate` numérico (YYYYMMDD) ao custo diário do AKS.
11. **Novo:** o EKS reparte `cpu_cost`/`memory_cost` como fatias do cluster (`custo × cpu_pct`), então
    `cpu + memory ≠ total`; o allocation/chargeback `request` reporta uma fração do custo do EKS.
12. **Novo:** as labels de Deployment nunca chegam aos snapshots (o workload da linha é `<kind>/<rs>` no EKS e o nome do
    ReplicaSet no AKS/GKE; `get_resource_labels` procura um Deployment com esse nome).
13. **Novo:** o AKS grava `estimated` só em `metadata`; o campo tipado `ClusterCostData.estimated` fica `False`.
14. **Novo:** o parser do CUR legado descarta as tags `resourceTags/aws:*` (só `user:`), então a atribuição por tag do
    EKS só funciona com a ingestão FOCUS.
15. **Novo:** a revalidação estrita de `resourceVersion` entre dry-run e apply falha quando um controller escreve o
    status no meio (NodePool sob Karpenter, Deployment em rollout).

## Correções feitas no simulador por este contrato

- **gcp-sim**: `Cluster.endpoint` publica só o host (decisão 1; spec `gcp/container-clusters` atualizada) e o GKE é
  servido também em `/v1/...`, o caminho que o cliente Google chama.
- **azure-sim**: `Resource Groups - List` (`/subscriptions/{id}/resourcegroups`), que o test-connection do Azure lê.
- **gcp_bigquery_topology**: `goog-k8s-cluster-name` nas linhas detalhadas de um recurso `gke_cluster` (decisão 2,
  página GKE cost allocation lida em 2026-12-04); a tabela padrão não carrega.
- **aws-sim**: `PutObject` opcional (`AWS_SIM_S3_WRITABLE=1`) para a entrega publicar o CUR na loja que a conta lê
  (decisão 4).
- **k8s_seed**: PVC e PV com `pv.kubernetes.io/bind-completed` / `bound-by-controller` (página oficial lida em
  2026-12-04); sem elas, o pod recriado de um StatefulSet nunca agendava.
- **gcp-sim (decisão A)**: proxy de BigQuery (`gcp_sim/routers/bigquery_proxy.py`, ativo com
  `GCP_SIM_BIGQUERY_UPSTREAM`) na frente do bqemulator. É **contorno de uma limitação do emulador de terceiros**, não
  do contrato do BigQuery: o BigQuery liga `FROM t, UNNEST(labels) AS labels WHERE labels.key ...` (a forma que a página
  GKE cost allocation publica e a que `providers/gcp.py` envia), o bqemulator responde
  `Binder Error: Ambiguous reference to column name "labels"`. O proxy renomeia **só** o alias igual à coluna
  (`labels__unnest`) e as referências pontilhadas a ele; o SQL do produto não muda, qualquer outra requisição passa
  byte a byte. `test_bigquery_proxy_contract.py` prova que as queries publicadas respondem pelo proxy igual ao
  emulador com o alias renomeado à mão.
- **aws-sim (decisão 6)**: `ssm_node` executa o programa do documento SSM do CloudPilot (`AWS_SIM_K8S_SSM_DOCUMENT`)
  num nó gerenciado simulado; o cluster semeado lista o node group com o `amiType` capturado.
- **k8s_seed (decisão B)**: o tick redata os eventos semeados de forma determinística (sem `datetime.now`).
- **vps02**: aliases de STS/EKS só no `sim-front` (decisão 5); conta AWS → aws-sim e volume S3 gravável (decisão 4); SA
  GCP em `contoso-prod-01` (decisão 3); memória do apiserver, etcd e shim elevada pela medição abaixo; `sim-gcp` com `GCP_SIM_BIGQUERY_UPSTREAM` e o `server` de `bigquery.googleapis.com` do `tls-front/nginx.conf` apontado ao gcp-sim (decisão A); documento SSM montado no `sim-aws` (decisão 6).

## Recursos medidos

<!-- measure:begin -->
Medido em 2026-12-04T18:04:17Z (Docker 27.5.1 / Kiri, 5 amostras `docker stats --no-stream` por fase; MiB e % de CPU de 1 núcleo).

Semeadura dos três clusters (`cluster.ps1 -Action seed -Cloud all`): **28.6 s** (saída 0). Rajada de leitura do contrato: saída 0.
Latência de `kubectl top pods -A`: EKS 187 ms, AKS 169 ms, GKE 171 ms.

| Cluster | Fase | N | Pico MiB | Média MiB | Pico CPU % | Média CPU % |
|---|---|---|---|---|---|---|
| aks | burst | 5 | 500.1 | 495.1 | 29.05 | 7.78 |
| aks | idle | 5 | 475.1 | 474.7 | 3.36 | 2.69 |
| aks | scale | 5 | 501.7 | 500.7 | 4.76 | 3.03 |
| aks | seed | 5 | 474.9 | 473.2 | 3.45 | 2.7 |
| eks | burst | 5 | 641.9 | 641.1 | 4.09 | 2.74 |
| eks | idle | 5 | 629.8 | 629.1 | 5.07 | 3.62 |
| eks | scale | 5 | 630 | 629 | 3.72 | 2.57 |
| eks | seed | 5 | 630.1 | 629.8 | 3.41 | 2.76 |
| gke | burst | 5 | 593.6 | 592.4 | 4.35 | 3.29 |
| gke | idle | 5 | 564.1 | 563.4 | 4 | 2.77 |
| gke | scale | 5 | 572.5 | 571.4 | 3.81 | 2.45 |
| gke | seed | 5 | 564.5 | 563.9 | 2.94 | 2.33 |

| Cluster | Componente | N | Pico MiB | Média MiB | Pico CPU % | Média CPU % |
|---|---|---|---|---|---|---|
| aks | etcd | 20 | 44.5 | 44 | 1.41 | 0.67 |
| aks | karpenter-kwok | 20 | 50.2 | 49.8 | 0.87 | 0.21 |
| aks | kube-apiserver | 20 | 299.1 | 283.8 | 23.97 | 2.44 |
| aks | kube-controller-manager | 20 | 30.2 | 29.8 | 0.46 | 0.25 |
| aks | kube-scheduler | 20 | 23.3 | 23 | 0.33 | 0.14 |
| aks | kwok-controller | 20 | 32.8 | 31.2 | 2.9 | 0.19 |
| aks | metrics-server | 20 | 24.7 | 24.2 | 0.59 | 0.14 |
| eks | etcd | 20 | 56.1 | 55.4 | 1.02 | 0.57 |
| eks | karpenter-kwok | 20 | 53.6 | 53.3 | 3.07 | 0.37 |
| eks | karpenter-shim | 20 | 103.1 | 102.7 | 0.14 | 0.12 |
| eks | kube-apiserver | 20 | 318.8 | 309.3 | 2.23 | 1.27 |
| eks | kube-controller-manager | 20 | 24 | 21.1 | 0.36 | 0.23 |
| eks | kube-scheduler | 20 | 34.4 | 34.1 | 0.3 | 0.14 |
| eks | kwok-controller | 20 | 29.6 | 29.3 | 0.79 | 0.06 |
| eks | metrics-server | 20 | 27.5 | 27.1 | 0.95 | 0.15 |
| gke | etcd | 20 | 44.4 | 43.5 | 1.49 | 0.63 |
| gke | karpenter-kwok | 20 | 50.1 | 49.8 | 0.52 | 0.19 |
| gke | karpenter-shim | 20 | 85.3 | 85 | 0.14 | 0.12 |
| gke | kube-apiserver | 20 | 283.6 | 264.8 | 2.29 | 1.23 |
| gke | kube-controller-manager | 20 | 35.8 | 35.4 | 0.36 | 0.25 |
| gke | kube-scheduler | 20 | 32.7 | 32.3 | 0.29 | 0.13 |
| gke | kwok-controller | 20 | 36.6 | 35.1 | 0.69 | 0.05 |
| gke | metrics-server | 20 | 27.2 | 26.8 | 0.34 | 0.11 |
<!-- measure:end -->

Retorno ao dimensionamento da FEAT-005 (limite = pico + 30 %): apiserver 330 → **420m** (pico 318,8), etcd 64 → **75m** (pico 56,1), shim 96 → **136m** (pico 103,1); os demais cabiam. Units regeneradas (`gen-k8s-units.ps1 -Check` = 0). Limites somados: EKS 895 + AKS 759 + GKE 895 = **2 549 MiB** ≤ 4 GiB. Podman rootless na vps-02 continua **não medido**.

## O agente outbound por nuvem (SIM-AG-2, medido no contrato local)

O agente lê o cluster e **empurra** o inventário; o caminho direto do produto continua existindo, e quem
manda é o agente. A tabela é o que o agente real (`--once --dry-run`) entregou contra os três clusters
KWOK locais, e o `expected` do bundle:

| Kind | EKS | AKS (NAP gerenciado) | GKE |
|---|---|---|---|
| `nodes` | nós do bundle | nós do bundle | nós do bundle |
| `pods` / `namespaces` | do bundle | do bundle | do bundle |
| `karpenter` | `NodePool` + `NodeClaim` + `EC2NodeClass` (`karpenter.k8s.aws`) | `NodePool` + `NodeClaim` + `AKSNodeClass` (`karpenter.azure.com`) | `NodePool` + `NodeClaim` + `GCENodeClass` (`karpenter.k8s.gcp`) |
| `usage_nodes` / `usage_pods` | `usage_at(t)` do tick | idem | idem |
| `compute_classes` | — | — | os **objetos** do bundle (zero quando o bundle não semeia nenhum; a presença do CRD não conta) |
| `vpa` / `addons` | do cluster | do cluster | do cluster |

Regras que o contrato local fixa:

* o `pool_source` de cada nó é o que o `pool_resolver` do produto dá (a mesma precedência de labels);
* o `kwok-lab` (só do harness local) fica fora da comparação com o bundle — a HML não semeia o lab;
* só saem do cluster os labels da allowlist de governança, e nenhum segredo viaja no payload;
* o `ClusterRole` do agente concede `get`, `list` e `watch`: o agente não escreve no cluster.

**Limite medido (2026-12-20):** o log do apiserver KWOK local não registra as requisições (o apiserver roda sem
`-v`), então a contagem de "só `get`/`list`/`watch`" não pôde ser feita pelo log: a prova é o verbo do
`ClusterRole` renderizado do chart, mais o fato de o payload não traz nada de escrita.

**O AKS tem `NodeClaim` no harness local** (o `cluster.ps1 -Action karpenter` semeia um em cada nuvem, e o
bundle do AKS o declara): a afirmação de que o AKS é um NAP gerenciado sem `NodeClaim` vale para o cenário
privado da SIM-AG-1b, não para o harness local. O contrato confronta o payload com o **bundle**, que é a
verdade do cluster semeado.

**Defeito medido do agente (2026-12-20):** o `usage_pods` chega vazio. O agente lê o uso no topo da medição
(`collectors.py::_collect_usage`): o `NodeMetrics` traz o uso no topo, o `PodMetrics` não (o uso de um pod
vive em `containers[].usage`). O `usage_nodes` está certo; o `usage_pods` vem com o uso de nenhum pod. O teste
de contrato marcava esse caso como falha esperada (`xfail`, estrito) e a razão apontava o arquivo e a linha.
**Corrigido pelo dono no release v0.1.3 do agente** (PR #4): com a imagem nova (`sha256:286532cf...dbd526`) o
marcador estrito saiu e o contrato passa inteiro (**38 passed**). O marcador revelou um defeito do próprio
teste: a soma esperada do uso includia os pods de add-on que o harness deixa no cluster, enquanto o filtro do
payload somava só os pods do bundle — a comparação passa a ser feita sobre o mesmo conjunto.

**Medido na HML (vps-02, 2026-12-20):** o agente real, com a v0.1.3, **fala** com o produto — o TLS do cluster
(CA com SKI), o TLS do front de ingestão (SAN `agent-ingest.synthetic-clouds.test`) e a credencial (0600 no
host) estão resolvidos. O que o produto responde é o que decide o resto: **HTTP 422 `agent_schema_invalid`**, o
backend da HML rodando o contrato v1. O item online e os que dependem dele (stale, revogação, precedência)
ficam **dependência da AG-1b**, não defeito do agente.
