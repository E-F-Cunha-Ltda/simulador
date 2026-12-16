# Karpenter no cluster simulado: objetos, métricas e o que é sintético

Escopo: FEAT-003 do plano `k8s-kwok-coverage`. O CloudPilot lê o Karpenter de cada cluster por dois caminhos: os CRDs
(`NodePool`, `NodeClaim`, NodeClass) e as métricas do controller. Este documento diz de onde vem cada dado nos clusters
simulados (EKS, AKS e GKE), o que é real e o que é sintético.

## Objetos (decisão D2: os dois lados convivem)

| Objeto | Origem | Quem escreve |
|---|---|---|
| `EC2NodeClass` / `AKSNodeClass` / `GCENodeClass` `default`, `NodePool` `default`, `NodeClaim` do nó do Karpenter | bundle do cluster (FEAT-001), com `status` pelo subrecurso | semeador (`k8s_seed/karpenter.py`), field manager `sim-seed` |
| `NodePool` `kwok-lab` + `KWOKNodeClass` `default` | laboratório **local** (harness; desligável com `K8S_SEED_KARPENTER_LAB=0` ou `--no-lab`) | semeador cria; o Karpenter KWOK real opera. A HML não semeia (`deploy/vps02/bin/k8s-seed.sh --no-lab --prune`, SIM-K8S-F1) |

O Karpenter KWOK só administra `KWOKNodeClass` (`GetSupportedNodeClasses`; `nodeclaimutils.ListManaged`). Os objetos
fiéis (NodeClass da nuvem) ficam fora da gestão dele: medido por 10 minutos em cada cluster, `resourceVersion` e `uid`
não mudam. O `kwok-lab` dá o comportamento real: NodeClaims, nós `Ready`, consolidação e o contador
`karpenter_nodeclaims_disrupted_total{reason="empty"}`.

Divergências visíveis do `kwok-lab`: `nodeClassRef.kind=KWOKNodeClass`, `providerID` `kwok://…`, `capacity` do nó igual
à soma dos requests. O NodeClass fiel carrega só o `spec` necessário ao CRD servido e as `conditions` de `status`
(sem ids de imagem, sub-rede ou security group: esses valores pertencem à conta de captura).

## Métricas (decisão D1)

O CloudPilot (modo `service_proxy`) chama
`GET /api/v1/namespaces/<ns>/services/karpenter:http-metrics/proxy/metrics` no apiserver do cluster.

| Cluster | Namespace | Resposta |
|---|---|---|
| EKS | `kube-system` | texto Prometheus do shim (`/karpenter/aws/metrics`) |
| GKE | `karpenter-system` | texto Prometheus do shim (`/karpenter/gcp/metrics`) |
| AKS | — | `NotFound` (`services "karpenter" not found`). NAP é gerenciado: não existe Service, Pod nem Deployment `karpenter`. O CloudPilot degrada com `service_proxy_unreachable` |

Como o caminho chega ao shim: o Pod add-on `karpenter` (semeado) tem `status.podIP` igual ao IP do container do shim, o
Service `karpenter` tem a porta nomeada `http-metrics` (8080) e o controller de EndpointSlice do kube-controller-manager
gera o slice com `targetRef` para o Pod. O shim também atende `/metrics` (é o caminho que o apiserver pede ao Pod).

### Famílias servidas

`karpenter_build_info`, `karpenter_cluster_state_node_count`, `karpenter_cluster_state_synced`,
`karpenter_nodepools_limit`, `karpenter_nodepools_usage`, `karpenter_nodepools_allowed_disruptions`,
`karpenter_nodepools_nodes_consuming_budgets`, `karpenter_nodes_allocatable`, `karpenter_nodes_current_lifetime_seconds`,
`karpenter_nodeclaims_disrupted_total`, `karpenter_cloudprovider_errors_total`.

Nomes, chaves de rótulo e grafia das unidades são os capturados nos clusters reais (2026-12-03): `resource_type` com
sublinhado (`ephemeral_storage`, `hugepages_1gi`), `reason="underutilized"` na AWS e `"Underutilized"` no GCP,
`nodes_allocatable` em cores (cpu) e bytes (memória), `managed="false"` e `nodepool=""` para nós fora do Karpenter.
Os valores vêm do bundle, os mesmos dos objetos semeados. Um contador sem evento observado não tem amostra (o controller
real também não expõe nenhuma até o evento acontecer).

Desvio declarado: as séries `nodes_allocatable` e `nodes_current_lifetime_seconds` reais têm cerca de 40 rótulos, quase
todos vazios. O shim emite as chaves que o CloudPilot lê mais os rótulos do provedor dos nós do cluster.

### Famílias sintéticas (somente EKS)

O provedor AWS real emite duas famílias cujo valor não tem fonte no estate. Elas existem no EKS simulado, marcadas:

| Família | Valor | Marca |
|---|---|---|
| `karpenter_cloudprovider_instance_type_offering_price_estimate{capacity_type,instance_type,zone}` | preço do SKU do nó no estate | HELP termina com `(synthetic: simulador)` |
| `karpenter_interruption_received_messages_total{message_type}` | 0 | idem |
| `karpenter_interruption_deleted_messages_total` | 0 | idem |

Cada uma tem também uma série informativa `simulador_synthetic_series{family="<nome>"} 1`. No GKE nenhuma das duas
famílias existe (ausentes no provedor real). No AKS não há rota.

### Série real do laboratório

Com `KARPENTER_SCRAPE_URL` apontando para o Karpenter KWOK do cluster, o shim acrescenta as amostras do pool `kwok-lab`
(`nodepool="kwok-lab"`) e soma os nós dele em `cluster_state_node_count`. Isso é **só do harness local**
(`deploy/k8s-kwok/cluster.ps1`): as units da HML não definem `KARPENTER_SCRAPE_URL` e a HML não semeia o lab
(`--no-lab --prune`), então nenhuma série `nodepool="kwok-lab"` chega ao CloudPilot.
