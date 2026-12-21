# Clusters Kubernetes simulados (kwokctl + KWOK + Karpenter KWOK)

> Medido em 2026-12-04 (tarefa `k8s-kwok-coverage`, FEAT-001..006). Nada deste documento foi executado na vps-02: o
> deploy de HML está pronto e **aguarda autorização** (seção 8). Valores medidos citam a execução; o que não foi
> medido está dito como tal. Fonte do contrato por aba e nuvem: `docs/regression/k8s-cobertura-abas.md`.

## 1. O que existe

Um cluster Kubernetes por nuvem, com a **API real do Kubernetes** (kube-apiserver, etcd, kube-controller-manager,
kube-scheduler, KWOK, metrics-server) e o conteúdo gerado do estate, para que o código **real** do CloudPilot
(`k8s_finops`) leia EKS, AKS e GKE sem tocar numa nuvem de verdade.

| Cloud | Cluster semeado (estate seed 123, `as_of` 2026-02-10) | Versão do apiserver | Porta local |
|---|---|---|---|
| EKS | `eks-cluster-0171` (conta 911368690069, us-east-1) | v1.37.1 | 127.0.0.1:16443 |
| AKS | `aks-cluster-0043` (sub-01, westeurope) | v1.36.5 | 127.0.0.1:16444 |
| GKE | `gke-cluster-0077` (contoso-prod-01, southamerica-east1) | v1.36.4 | 127.0.0.1:16445 |

- Versões: `registry.k8s.io` publica `v1.37.1`, `v1.36.5` e `v1.36.4`, o mesmo patch dos clusters reais capturados em
  2026-12-03. O sufixo de fornecedor (`-eks-91f89a9`, `-gke.2377000`) **não pode** vir de um binário upstream: o
  `/version` mostra a versão simples; o `DescribeCluster` do aws-sim publica `1.37` (major.minor, como a AWS) e o
  gcp-sim publica `currentMasterVersion` `1.36.4-gke.2377000` (a string capturada).
- Imagens fixadas por digest em `deploy/k8s-kwok/VERSIONS.md` (kwokctl `v0.8.0`, etcd `3.6.10-0`, KWOK `v0.8.0`,
  metrics-server `v0.8.1`, Karpenter KWOK `v1.15.1` construído com Go 1.26.10, imagem `localhost/karpenter-kwok:v1.15.1`,
  id `sha256:76be9226…1bf01b`, 14,9 MB, reprodutível: duas construções deram o mesmo id).
- Conteúdo: pelo gerador, `python -m tools.synthetic_clouds.k8s_content --cloud aws|azure|gcp --as-of <iso> --out <dir>`
  escreve `bundle.json` (72–88 KB) + `manifest.json` (sha256), byte a byte igual entre processos. O seeder
  (`python -m tools.synthetic_clouds.k8s_seed`, stdlib) aplica o bundle por Server-Side Apply (field manager
  `sim-seed`). Contrato do conteúdo: `specs/k8s-cluster/cluster-content.<cloud>.contract.json` (extensão
  `.contract.json`, **fora** do glob `specs/*/*.schema.json`: as superfícies de export continuam 60 no `--ready`).

## 2. Arquitetura

```
CloudPilot (HML)  --TLS, hostname real-->  sim-front / sim-k8s-front (nginx)  --token estático-->  kube-apiserver do cluster
                                                                                                        |
        etcd, kube-controller-manager (allowlist D3), kube-scheduler, kwok, metrics-server, Karpenter KWOK
        shim /metrics do Karpenter (EKS, GKE) <-- proxy Service/Pod do apiserver
aws-sim / azure-sim / gcp-sim : descoberta (DescribeCluster, listClusterUserCredential, clusters.get), STS/AAD/OAuth, custo
k8s-sim                       : OpenCost/Prometheus/Kubecost do cluster semeado (fixtures do bundle)
```

- **Token e front.** O front (`deploy/k8s-kwok/front.py` local; `nginx/k8s-front.conf` na vps-02) aceita qualquer
  bearer do cliente (token EKS presigned STS, token AAD, token Google) e **troca** pelo token estático do cluster.
  Na vps-02 o token é o do usuário `cloudpilot` (grupo `cloudpilot-hml`), com o ClusterRole `cloudpilot-hml`
  (leitura `*/*`; patch/update só em deployments, statefulsets, `/scale`, cronjobs e grupos Karpenter; sem
  create/delete). Localmente o harness usa `sim-seed` em `system:masters`. Roteia pelo `Host`: os três hostnames reais
  (`ff27be19366b1597.gr7.us-east-1.eks.amazonaws.com`, `aks-cluster-0043-3d216905be.westeurope.azmk8s.io`,
  `7d60cd54-8c70-5ec0-b90f-5a716f946b3f.container.googleapis.com`) têm alias **só** no `sim-k8s-front`. `kubectl`
  com `--server https://127.0.0.1` não alcança a nuvem certa (o nginx roteia por `Host`): use o hostname real ou
  `curl --resolve`.
- **Allowlist do kube-controller-manager (D3).** `--controllers=deployment,replicaset,statefulset,daemonset,job,cronjob,endpointslice,endpoint,namespace,serviceaccount,disruption`.
  Motivo medido: sem a lista o HPA controller muda réplicas, o garbage collector e o `podgc` apagam pods semeados e o
  `nodelifecycle` marca os nós KWOK. Gate de 15 min nas três nuvens: nenhum pod semeado mudou de uid, nome ou nó, nenhum
  ReplicaSet novo, nenhuma réplica alterada; `kubectl scale deployment/catalog-api --replicas=2` cria um pod que roda
  num nó KWOK (RS adotado, sem RS novo). O plano B não foi necessário.
  O apiserver também leva `--disable-admission-plugins=TaintNodesByCondition`: sem isso todo nó novo (inclusive os do
  Karpenter) fica com `node.kubernetes.io/not-ready:NoSchedule` para sempre, porque quem remove o taint é o
  `nodelifecycle`, desligado.
- **`metrics.k8s.io` (A4).** Opção A (spike de ~1 h, **passou**): o KWOK serve `/metrics/nodes/<n>/metrics/resource`
  e o metrics-server v0.8.1 faz o scrape, registrando o `APIService v1beta1.metrics.k8s.io`. Armadilhas medidas: (1) o
  KWOK ignora objetos `ClusterResourceUsage`/`ResourceUsage` se a config tem algum, então o `kwokctl.yaml` carrega a regra
  `sim-usage-from-annotation` (anotação `usage.synthetic-clouds.test/cpu.<container>` e `memory.<container>`); (2) o
  metrics-server usa `--kubelet-preferred-address-types=Hostname` e o hostname de cada nó é alias do controller KWOK (na
  vps-02, `AddHost=<hostname>:127.0.0.1` no pod). O uso é função de `usage_at(t)` do bundle (determinístico, sem
  `datetime.now` no gerador): `kubectl top` bate com o `expected` do bundle (EKS 33/33, AKS 42/42, GKE 42/42; CPU tol.
  max(2m, 2 %), memória 1 MiB).
- **D1, métricas do Karpenter.** Tentativa A **passou** e ficou: o Pod do add-on `karpenter` (EKS: `kube-system`, GKE:
  `karpenter-system`) recebe `status.podIP` = IP do **shim** (escrito uma vez pelo seeder, field manager `sim-karpenter`);
  o `endpointslice` controller (na allowlist) monta a EndpointSlice; `GET /api/v1/namespaces/<ns>/services/karpenter:http-metrics/proxy/metrics`
  respondeu 20/20 em 10 min nas duas. O plano B (nginx) **não foi necessário**. O shim é o `k8s-sim`
  (`GET /karpenter/<aws|gcp>/metrics`, família e rótulos como capturados; `docs/k8s-sim-karpenter-metrics.md`).
  No AKS não há Service nem Pod `karpenter` (NAP gerenciado): o proxy dá `NotFound`, como o real.
- **D2, NodePool → NodeClass.** O Karpenter KWOK só gerencia `KWOKNodeClass`. Spike de 10 min por cluster com o
  Karpenter ligado: `resourceVersion` e uid de NodeClass/NodePool/NodeClaim **fiéis** (EC2NodeClass, AKSNodeClass,
  GCENodeClass) ficaram inalterados, nenhum foi apagado (o `ListManaged` só trata `KWOKNodeClass`). O plano B **não foi
  necessário**. O NodePool extra `kwok-lab` (`KWOKNodeClass`, on-demand, limite 4 cpu, `WhenEmptyOrUnderutilized` em 30 s)
  prova o ciclo vivo: 2 pods de 1 cpu criaram 2 NodeClaims `Ready` em ~5 s; com 0 réplicas, consolidaram em 75 s e
  `karpenter_nodeclaims_disrupted_total{reason="empty"}` = 2. **Desde a SIM-K8S-F1 o `kwok-lab` é só do harness local:**
  a HML semeia com `--no-lab --prune` (`deploy/vps02/bin/k8s-seed.sh`) e os objetos do lab (NodePool, KWOKNodeClass,
  NodeClaims/nós `kwok://`) não existem nos apiserveres da vps-02; os testes de escrita governada continuam usando o lab.
- **Frota e custo.** Nós = `max(2, ceil(horas faturadas/dia ÷ 24))`; as horas por dia dos clusters escolhidos são 14–33,
  então a frota é 2 nós (nó 0 do pool gerenciado, nó 1 NodeClaim `default`). Fee do control plane: 0 (o estate não
  tem linha própria). Preço unitário: **AWS = o Price List público on-demand** do `t3.medium` Linux us-east-1
  `0,0416 USD/h` (SKU `NN4EGUUQRWVYP98C`, `capacitystatus=Used`; fonte e data em
  `specs/k8s-cluster/cluster-content.aws.contract.json`, SIM-K8S-F1). Azure e GCP seguem o SKU contratado do estate
  (0,1632 USD/h Azure, 0,1139 GCP), não o preço real do tipo capturado.
- **Tick.** `cluster.ps1 -Action tick [-At <iso>]` (e `sim-k8s-tick.timer` por hora na vps-02) reaplica `usage_at(now)` e
  redata os eventos semeados (`event_stamp = at - (as_of - created_at)`, field manager `sim-tick`). O relógio é lido pela
  CLI, nunca pelo gerador. O CronJob `nightly-aggregate` do cluster cria **um Job por dia** (0 2 * * * UTC, `successfulJobsHistoryLimit=3`):
  as contagens de Job/Pod do `verify` derivam depois de 3 dias.

## 3. Como rodar (local, Docker)

Pré-requisito: `kwokctl` v0.8.0 (`$env:KWOKCTL`, padrão `D:\Projetos\_scratch\bin\`), Docker.

```powershell
pwsh -File deploy\k8s-kwok\cluster.ps1 -Action up -Cloud all        # cria os clusters (kwokctl + config por nuvem)
pwsh -File deploy\k8s-kwok\cluster.ps1 -Action seed -Cloud all -At 2026-02-10T12:00:00Z   # bundle + seeder (idempotente: changes=0)
pwsh -File deploy\k8s-kwok\cluster.ps1 -Action karpenter -Cloud all # Karpenter KWOK por cluster + shim
pwsh -File deploy\k8s-kwok\cluster.ps1 -Action verify -Cloud all    # contagens == bundle, kubectl top == usage_at
pwsh -File deploy\k8s-kwok\cluster.ps1 -Action tick -Cloud all -At 2026-02-10T12:00:00Z
pwsh -File deploy\k8s-kwok\cluster.ps1 -Action gate -Cloud all      # gate D3 (15 min)
pwsh -File deploy\k8s-kwok\cluster.ps1 -Action status|karpenter-down|down -Cloud all
pwsh -File deploy\k8s-kwok\measure.ps1                              # recursos em 4 fases
```

`seed` sem `-At` faz o tick no relógio de parede; passe sempre `-At 2026-02-10T12:00:00Z` quando o teste de contrato
lê `tick.txt`. O estado local (tokens, kubeconfigs, bundles) mora em `deploy/k8s-kwok/.state/`, git-ignorado e em
todo `.dockerignore`; nenhum segredo entra em imagem ou no repositório.

Contrato contra o código real do CloudPilot (somente leitura; não grava `pycache` nem cache de pytest lá):

```powershell
# antes: clusters up/seed/karpenter e export_billing.py (venv do gerador)
$env:K8S_CONTRACT='1'; $env:PYTHONDONTWRITEBYTECODE='1'
D:\Projetos\cloudpilot-deploy\backend\.venv\Scripts\python.exe -m pytest tests\contract_cloudpilot -p no:cacheprovider -q   # 71 passed em 170 s
```

## 4. O que cada nuvem entrega ao CloudPilot (resumo; matriz completa em `docs/regression/k8s-cobertura-abas.md`)

- **Todas as abas** (Overview, Allocation, Chargeback, Rightsizing, Governance, Nodes, Operations, Config) têm célula
  OK, LIMITE (diferença asserida com motivo) ou ACHADO (defeito do CloudPilot asserido) para EKS, AKS e GKE.
- Custo: EKS por tag `aws:eks:cluster-name` (documentada em `eks-using-tags`, lida em 2026-12-04) nas linhas do
  `eks_cluster`; AKS pelo scope `resourceGroups/MC_*` do Cost Management do azure-sim; GKE por `goog-k8s-cluster-name`
  nas linhas detalhadas do export do BigQuery, via o proxy do gcp-sim (contorno do `bqemulator`, não do contrato).
- Escritas governadas: só EKS (NodePool, `workload.apply_requests`, power schedule, goldilocks), com SSA `cloudpilot`.

## 5. Limites que não se fecham (decididos, asseridos por teste)

1. Os nós `kwok-lab` (só no harness local; a HML não semeia o lab) têm `providerID` `kwok://…` e capacidade
   aproximada (KWOK não emula o instance type de verdade).
2. `price_estimate`, `interruption_received`, `interruption_deleted` do EKS são séries **sintéticas** com o sufixo
   `(synthetic: simulador)` no HELP e `simulador_synthetic_series{family}=1`; o GKE não as tem.
3. AKS NAP é um controller **não observável**: sem Service/Pod `karpenter`; o produto lê só CRDs e `nodeProvisioningProfile`.
4. Preço de nó (Price List): o filtro `capacitystatus=Used` do CloudPilot **é** documentado (dicionário do CUR,
   coluna `product/capacitystatus`, valores de amostra `UnusedCapacityReservation`/`AllocatedCapacityReservation`/`Used`,
   serviço Amazon EC2 — e a coluna já estava `verified` em `specs/aws/cur-legacy.schema.json`). O catálogo do `aws-sim`
   passou a emitir o atributo em 2026-12-07, então o tipo do nó do EKS resolve preço (`t3.medium`, o preço do bundle).
   **AKS e GKE continuam sem preço**: o produto não tem caminho de preço fora do Price List da AWS (dono: produto).
5. storage e network: 0 no modo nativo do CloudPilot (asserido), pvCost/networkCost 0 no k8s-sim.
6. Escritas: só EKS; AKS e GKE recusam com `unsupported_provider` (comportamento do produto).
7. Modo Prometheus: `validate_outbound_endpoint` recusa IP privado (anti-SSRF); só o teste substitui o guard.
8. Sem logs e sem `exec` de pod: o CloudPilot não usa (`read_namespaced_pod_log`, `connect_get_namespaced_pod_exec` ausentes em `backend/app`).
9. O front serve **um** apiserver por nuvem: outros clusters da mesma família de hostname mostrariam o cluster semeado
   (o CloudPilot de HML só tem o semeado configurado).
10. Os nós que o Karpenter cria (`kwok-lab`) não têm entrada `AddHost` no pod da vps-02, então o uso `metrics.k8s.io`
    deles fica ausente (igual ao local); a HML não semeia o lab (SIM-K8S-F1), então esses nós não existem lá.
11. Capturado, não documentado: rótulos `observed` do contrato (`official_url_missing_reason`); não emitidos por falta
    de fonte: `topology.k8s.aws/zone-id`, `karpenter.azure.com/sku-*`, `kubernetes.azure.com/scalesetpriority`,
    nome de nó do NAP.

12. **Ciclo de vida de add-on do EKS** (`K8S_FINOPS_ADDON_LIFECYCLE_*`): o `aws-sim` não serve `DescribeAddonVersions`,
    `CreateAddon` nem `UpdateAddon` (páginas oficiais não lidas nesta entrega) e nenhum teste de contrato os toca. A flag fica
    **desligada** na HML (`init-env.sh`); a leitura de add-ons (`K8S_FINOPS_ADDONS_ENABLED`) é coberta.
13. **Exportação de chargeback e ações de decisão** (`K8S_FINOPS_CHARGEBACK_EXPORT_ENABLED`, `K8S_FINOPS_DECISION_ACTIONS_ENABLED`):
    ligadas na HML, mas **não exercitadas** pela suíte de contrato (ela só lê os totais de chargeback). Não contam como cobertas.
14. **Rateio do EKS no OpenCost**: `expected.by_namespace` e o allocation do k8s-sim usam 0,6/0,4 também no EKS, cujo produto usa
    0,5/0,5 (ver seção 6); os números do modo OpenCost do EKS divergem do modo nativo.
15. **A HML não conta como coberta** até as chaves de podman nunca executadas (`IP=`, `AddHost=`, `Entrypoint=` do pod, etcd rootless,
    caminho ExternalName→localhost das métricas) e a memória dos one-shots passarem na primeira implantação (README de `deploy/vps02`).
    *(Resolvido em 2026-12-04/05: as chaves funcionaram e os one-shots foram medidos. Ver `deploy/vps02/README.md`.)*
16. **Custo do AKS fora da janela de wall-clock** (medido em 2026-12-05 na vps-02). O `azure.py::get_cluster_costs` do produto
    consulta o Cost Management no escopo do *node resource group* (`…/resourceGroups/MC_sub-01_aks-cluster-0043_westeurope`).
    O `azure-sim` casa esse escopo com `seeded_for_node_resource_group` e responde as linhas de
    `bundle.content.cost_days` — que vão de **2026-01-01 a 2026-02-10** (o `as_of` do bundle, seed 123). O produto pede a janela do
    relógio (2026-12-01..05), então `POST …/CostManagement/query` responde **200 com 0 linhas**, `get_cluster_costs` cai em
    `if cluster_total_cost <= 0: return []` e o sync termina `success` com `records_synced=0`. A matriz acima mediu
    2026-02-04..10, que **cabe** no bundle — a célula AKS era OK no contrato e não é na HML. EKS e GKE não sofrem disso: o EKS lê
    o CUR/FOCUS entregue e o GKE lê o BigQuery, ambos com datas de relógio. Fechar exige redatar `cost_rows` para a janela pedida
    com a mesma regra determinística do `tick` (`event_stamp = at - (as_of - created_at)`) ou regerar o bundle com `K8S_AS_OF` no
    relógio e re-semear. **RESOLVIDO em 2026-12-05** pela primeira opção, no emulador (`azure_sim/k8s_bundle.py`):
    `cost_rows_for_window` responde a janela pedida — um dia que o bundle cobra é servido **verbatim**, um dia fora do
    horizonte é servido **enrolando o perfil no próprio comprimento** (`day.toordinal() % len(profile)`), sem relógio e sem
    aleatório. Medido: `2026-12-04` → 1 linha de US$ 5,0614; a janela `12-01..12-05` → 5 linhas, US$ 20,0555; e
    `2026-02-09` continua **verbatim** (US$ 5,0635), que é o que o contrato de cobertura mede. Com isso o sync do AKS passou
    de **0 para 13 registros**. Cuidado que ficou registrado: o `to` do `timePeriod` é **exclusivo** (o produto manda
    `end_date + 1`), então a projeção devolve `[start, end)`.
17. **O Allocation/Chargeback do EKS mostra ~23 % do custo do cluster** (medido em 2026-12-05 na vps-02, com número fechado).
    `aws.py:1338` (produto) faz, por namespace, `weight = (cpu_pct + mem_pct) / 2`, `namespace_cost = daily_total × weight`,
    e depois **`cpu_cost = namespace_cost × cpu_pct` e `memory_cost = namespace_cost × mem_pct`** — ou seja, aplica a fatia
    duas vezes. O `total_cost_usd` da linha soma certo (`Σ weight = 1`), mas `cpu + mem` soma `2 × Σ weight²`, que com
    13 namespaces desiguais cai para **23,38 %**. O Allocation e o Chargeback do produto somam `cpu_cost + memory_cost`
    (`allocation.py:212-222`), então o EKS aparece com **US$ 1,5998** onde o Overview — que lê `total_cost_usd` — mostra
    **US$ 6,8436**; o GKE fecha 100,00 % porque `gcp.py` reparte de forma complementar. Consequência visível: com o GKE em
    US$ 162,65, a tela "Todos" parece só GCP (o EKS entra com 1 % do total). É o **ACHADO A13 nº 6** com a fórmula fechada,
    não um defeito do simulador: o custo do cluster que o simulador entrega está correto (`sum(total_cost_usd)` = o custo do
    dia). **RESOLVIDO em 2026-12-05** no produto (branch `fix/k8s-cost-attribution` do `cloudpilot-deploy`, commit
    `d52d078f`): `cpu_cost` fica com a fração de cpu **do par** (`cpu_pct / (cpu_pct + mem_pct)`) e `memory_cost` leva o
    resto, de modo que `cpu + memory == total_cost_usd` sem inventar outro rateio. Junto foi o `_sum_query_rows` do Azure,
    que somava o `UsageDate` (inteiro `YYYYMMDD`) ao custo: com o AKS agora respondendo, o cluster mostrava
    **US$ 40 522 418,81** em vez de US$ 4,75. A HML roda `cloudpilot-backend:524bdcfe-k8scost`, uma imagem derivada de
    `524bdcfe` que copia só esses dois arquivos (`backend/Dockerfile.k8s-costattr`); o rollback é apontar as units de
    volta para `524bdcfe`. Medido depois: AWS, Azure e GCP com `overview == allocation == chargeback` (US$ 2,70, US$ 4,75
    e US$ 162,65), e as 13 linhas do AKS somando o mesmo que o custo do cluster. Suíte do produto: 1390 passed.

## 5b. Histórico diário: quantos dias existem, de onde vêm e como chegar a sete meses (2026-12-06)

A tela precisa de série diária longa (tendência, forecast, rightsizing). Medido na HML em 2026-12-06, **antes** do
backfill, o produto tinha `k8s_cost_snapshots` com **31 dias no GKE, 2 no AKS e 1 no EKS**, e as fontes também não
eram profundas:

| Fonte | Profundidade medida | Por quê |
|---|---|---|
| `gcp_billing_export` no BigQuery | **80 dias** | cresce um dia por execução diária; a HML entrega desde ~2026-09 |
| FOCUS/CUR no S3 (EKS) | **5 dias** | a exportação publica o período corrente; o bucket tinha `billing_period=2026-12` |
| `cost_days` do bundle (AKS) | **41 dias** | janela do estado (perfil `small`, 45 dias) cortada pelo `as-of` |
| `k8s_cost_snapshots` | 31 / 2 / 1 | `MAX_BACKFILL_DAYS = 30` no produto + fontes curtas |

**Três peças destravam sete meses, e cada uma é de um dono diferente:**

1. **Gerador (esta entrega):** `schedule tick --date <D>` gera um dia passado (medido: 386 MB e ~3,5 min por dia na
   VPS). Hoje o script é `bin/backfill-days.sh <de> <até>` (substituiu o `bin/backfill.sh` medido em 2026-12-06):
   gera → entrega → marca o ledger (`_state/delivered.txt`) só quando a entrega dá certo. A entrega **não** é
   repetida dentro da execução: o dia fica fora do ledger e a próxima execução o refaz (o `sim-bq` reiniciou em
   2026-12-06 e o dia 2026-09-13 falhou com *Name or service not known*). Rode **em série**: dois backfills no mesmo
   volume `sim-out` disputaram o diretório do dia e o `sim-backfill-f2c` morreu com 127/EXEC (SIM-K8S-F2,
   2026-12-17); `SUBDIR` isola estado e diretório de uma fatia disjunta, mas não remove essa disputa.
2. **Bundle (esta entrega):** `k8s_content --sim-start --window-days` faz o bundle carregar um `cost_days` por dia
   da janela pedida (medido: 213 dias em 10 s, 106 KB) em vez dos 41 do perfil. Sem isso, o AKS responde sete meses
   **enrolando** o perfil de 45 dias — repetição, não histórico.
3. **Produto (autorizado pelo dono em 2026-12-05):** `K8S_MAX_BACKFILL_DAYS` (setting, padrão 30) substitui a
   constante `MAX_BACKFILL_DAYS` de `k8s_finops_sync.py`. A HML precisa do valor no `Environment=` da unit — e
   **atenção**: um `deploy.ps1 -Action SyncProd` reescreve as units e devolve o teto a 30.

**O número do EKS é `effective_cost` escopado pela conta, não a soma de tudo que tem a tag.** Medido em 2026-12-05:
o mesmo snapshot de US$ 2,6977 contra US$ 5,7082 se somadas as duas linhas tagueadas — porque a segunda linha
(`176ce33b…`, US$ 3,0105) pertence ao `sub_account_id 969191373337` e não à conta do cluster
(`911368690069`). O `cur_cluster_cost.py` filtra por `sub_account_id` de propósito (recurso mal-tagueado em outra
conta linked não pode entrar), e soma `effective_cost` e não `billed_cost` (Savings Plan amortizado). Não é
divergência: é a regra.

## 6. Achados do CloudPilot (A13, só registrados; nada foi alterado no repositório do CloudPilot)

Quinze achados (1–8 herdados da análise de cobertura, 9–15 novos). Lista completa no `docs/regression/k8s-cobertura-abas.md`.
Os que mudam o resultado: `_read_service_proxy` passa `_preload_content` ao `call_api`, recusado pelo cliente
kubernetes 37 (o modo `service_proxy` falha em qualquer cluster); `_sum_query_rows` soma o `UsageDate` ao custo do AKS;
o EKS reparte `cpu_cost` e `memory_cost` em fatias do cluster (cpu + mem ≠ total); labels de Deployment não chegam aos
snapshots; o parser do CUR legado descarta `resourceTags/aws:*` (a atribuição por tag do EKS só funciona com FOCUS);
a revalidação estrita de `resourceVersion` falha se um controller escreve o status entre dry-run e apply.
A fórmula de rateio difere por nuvem (EKS 0,5/0,5, AKS/GKE 0,6/0,4); o `expected.by_namespace` do bundle e o allocation do
k8s-sim usam 0,6/0,4 para as três, o que **não** é o do EKS (registrado, não alterado).

## 7. Recursos medidos (Docker local, 2026-12-04)

Pico por cluster nas quatro fases: EKS 642, AKS 502, GKE 594 MiB; apiserver 318,8, etcd 56,1, shim 103,1, Karpenter 53,6,
kcm 35,8, scheduler 34,4, KWOK 36,6, metrics-server 27,5 MiB. Semeadura dos três clusters: 28,6 s. `kubectl top pods -A`:
169–187 ms. Limites das units (pico + 30 %): 2549 MiB no total (EKS 895, AKS 759, GKE 895). Nada disso foi medido
sob podman rootless na vps-02.

## 8. Deploy na vps-02 (executado e medido desde 2026-12-04)

Pré-condições: a vps-02 tem ≈13–14 GiB de `MemAvailable` (o deploy aborta abaixo de 6 GiB); o deploy de HML do simulador de 2026-12-03 está de pé;
a vps-01 (produção) **não** é tocada e nenhum alias de hostname real entra nela (exceção: STS/EKS só no `sim-front` da rede `cloudpilot-hml`).

```powershell
pwsh -File deploy\vps02\scripts\gen-tls.ps1                 # local: CA do front + PKI dos clusters (%LOCALAPPDATA%\simulador-vps02\k8s); ca.key nunca sobe
pwsh -File deploy\vps02\scripts\build-push.ps1               # imagens próprias no commit atual
# construir localhost/karpenter-kwok:v1.15.1 (cabeçalho de deploy/k8s-kwok/karpenter-kwok/Containerfile)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Images
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Certs     # sobe também os segredos dos clusters (allow-list, nunca ca.key)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Env       # acrescenta K8S_FINOPS_* e CUR_RESOURCE_LEVEL_ENABLED ao hml-app.env
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8s       # imagens registry.k8s.io por digest na VPS, units, ordem de subida, seed
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8sStatus
# depois: systemctl --user restart hml-backend hml-worker hml-beat, e seed-hml-accounts.ps1
```

Ordem do `-Action K8s`: bundle → etcd/apiserver/kwok/metrics-server/scheduler (+ shim) → seed estágio 1 → kcm → seed
estágio 2 → Karpenter → `sim-k8s-front` → reinício dos três simuladores → `sim-k8s-tick.timer`. O seeder é
idempotente (segunda execução: `changes=0`).

Não verificado (podman rootless 6.1.4 nunca rodou estas units): chaves `[Pod]` `IP=`/`AddHost=`/`NetworkAlias=`,
`Entrypoint=`, `DropCapability=ALL` com `Pod=`, etcd/apiserver como root rootless com os volumes, resolução
`k8s-<c>` pelo aardvark-dns em 10.90.0.1, apiserver → metrics-server por ExternalName `localhost`, variáveis
`METRICS_PORT`/`HEALTH_PROBE_PORT` do Karpenter (portas 8082/8083), scrape do hostname KWOK por `AddHost`. O pico real do
one-shot `sim-k8s-bundle` (limite 1536m) não foi medido.

Cascata: reiniciar `k8s-<c>-apiserver` reinicia kcm, scheduler, kwok, metrics-server e Karpenter do pod; reiniciar `sim-k8s-bundle`
reinicia `sim-aws`, `sim-azure`, `sim-gcp` (e `sim-front`). `hml-worker` e `hml-beat` não voltam sozinhos:
`systemctl --user start hml-worker hml-beat`.

**Rollback** (tudo é aditivo): `systemctl --user disable --now sim-k8s-tick.timer; systemctl --user stop 'k8s-*' sim-k8s-front`,
remover os arquivos `k8s-*` e `sim-k8s-*` de `~/.config/containers/systemd`, reinstalar as units dos três simuladores do commit
anterior (`-Action Units` com a tag anterior) para que deixem de exigir o bundle. Os volumes (`k8s-<c>-etcd`, `sim-k8s-state`) são
regeneráveis; só remova depois de confirmar. As flags acrescentadas ao `hml-app.env` são inofensivas desligadas: ponha `false` e reinicie as três units do CloudPilot.

### A janela maior troca o cluster do bundle — e por isso o bundle agora aceita `--cluster`

O `select_cluster` escolhe o cluster de cada nuvem pela regra *"maior custo na janela, desempate por uuid"*. Medido em
2026-12-06: ao passar a janela de 41 para **213 dias**, o vencedor mudou nos três clouds — `eks_cluster-0171` virou
`0036`, `aks_cluster-0043_FINAL_v2` virou `0016`, `gke_cluster-0077` virou `0057`. Consequência medida no AKS: o
CloudPilot consulta `MC_sub-01_aks_cluster-0043_FINAL_v2_westeurope`, e o bundle passou a descrever outro node
resource group, então **toda** `CostManagement/query` respondia **0 linhas** — a janela que devia tornar o histórico
real quebrava a aba que já funcionava.

`select_cluster` aceita um pin (nome ou uuid), propagado por `build_bundle` → `--cluster` → `K8S_CLUSTER_<CLOUD>` no
`k8s-bundle.sh`. Sem pin, a regra é a de antes. Duas armadilhas medidas no caminho:

* o `Resource` não tem `identity.name` — o nome público é `resource_name` (o `identity` só carrega uuid,
  `logical_path` e provider);
* o nome do cluster GKE **tem espaço** (`gke_cluster-0077 (do not delete)`), e montar `--cluster $pinned` sem quotes
  quebra em três argumentos (`unrecognized arguments: (do not delete)`). O pin vai como argumento próprio.

Depois do pin, os três bundles ficaram com **213 `cost_days` reais** (2026-05-08..12-06) e a projeção do AKS responde
dias espalhados por sete meses: `2026-06-15` → US$ 4,432289, `2026-08-20` → US$ 6,254590, `2026-09-10` →
US$ 6,355972, `2026-11-10` → US$ 7,894911. Sem o pin, esses dias voltavam vazios.

**A imagem do gerador precisa ser reconstruída a cada mudança do `k8s_content`.** As flags vivem no código, não na
unit: o `387ede3d` que os `.container` referenciam não tinha `--sim-start`/`--window-days` nem `--cluster`, então o
bundle falhava com `unrecognized arguments` até a imagem nova (`387ede3d-win2`) ser construída e carregada.

## 9. Cenário de EKS privado (SIM-AG-1)

O agente outbound de coleta (ADR-K8S-01) existe para o cluster cujo API server **não tem rota** a partir do CloudPilot.
Para provar isso de ponta a ponta é preciso um cluster **privado**: sem ele não há como mostrar que o produto classifica
`private_no_route`, que **não** tenta conexão direta e que só o agente entrega o dado.

**A alternância (padrão desligada).** O `aws-sim` publica o acesso do endpoint de cada cluster nos três membros que a EKS
documenta (`resourcesVpcConfig`). O cenário público — o que o simulador sempre publicou — é `endpointPublicAccess: true`,
`endpointPrivateAccess: false` e o conjunto de CIDRs aberto; o cenário privado é o **mesmo documento com os outros
valores**: sem acesso público, o acesso privado ligado e nenhum CIDR (não há endpoint público para restringir). A lista
vem de `AWS_SIM_EKS_PRIVATE_CLUSTERS` (nomes separados por vírgula) e **vazia** = todos os clusters seguem públicos, com
o documento publicado byte a byte igual ao de antes da flag (congelado por teste:
`emulators/aws-sim/aws_sim/tests/test_eks_private_cluster.py`).

- A lista segue o **nome**, e o estate reutiliza um nome entre as três contas: um nome listado torna privado o cluster
  desse nome em cada conta (um por conta, como o nome endereça dentro de uma conta). Na HML há um cluster por nuvem, então
  a lista nomeia exatamente um cluster.
- O `endpoint` **não muda**: é o mesmo hostname. Na HML o front continua servindo o nome e passa a **recusá-lo**.

**O front recusa e conta.** Com o cenário ligado, o bloco EKS do `nginx/k8s-front.conf` gerado responde `444` em vez de
fazer proxy para o apiserver do kwok — não há rota para um apiserver privado. Cada tentativa fica no log de acesso do front
(`access_log /dev/stdout eks_host`, com o host e o status): **o contador do front é a prova** de que o produto não tentou
conectar direto (o contador fica em zero). O bloco privado é gerado sob demanda (`gen-k8s-units.ps1 -EksPrivate`); o
arquivo versionado continua sendo o público.

**O interruptor na vps-02.** `deploy/vps02/scripts/deploy.ps1 -Action K8sPrivate -Mode On|Off`:

```powershell
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8sPrivate -Mode On    # o cenário privado
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8sPrivate -Mode Off   # rollback: o cenário público
```

A ação é idempotente, imprime o estado (a variável de ambiente, o bloco que recusa e o contador de tentativas) e
**reinicia só `sim-aws` e `sim-k8s-front`** — os `hml-*` e os clusters kwok não são tocados. O restart usa
`systemctl --user --job-mode=ignore-requirements`: o `sim-front.service` tem `Requires=sim-aws.service` e um restart
comum do `sim-aws` arrastaria o `sim-front` junto. O estado do cenário é o arquivo
`~/.config/cloudpilot-hml/sim-aws-private-env`: no `On` o deploy escreve o arquivo e acrescenta
`EnvironmentFile=<caminho absoluto>` à unit do `sim-aws` no host; no `Off` remove os dois. Não há prefixo `-` de
arquivo opcional: o Quadlet 6.1.4 resolve o valor como caminho relativo (junta o diretório da unit) e o
`podman --env-file` falha ao abrir. A unit versionada **não** é alterada, porque o cenário é uma decisão da HML e não
do repositório. O `-Action Env` e o `-Action Units` reenviam o conf e a unit versionados, então a ação os restaura no
fim (mesma unit, mesmo rollback).

**O contrato no host local (medido, 2026-12-19).** O contrato contra o código real do CloudPilot roda com 60 falhas
pré-existentes **neste host**, todas pela mesma causa: o harness (`tests/contract_cloudpilot/_product.py`) cifra a
credencial da conta no formato Fernet legado, e o produto (INFISICAL-F5, `a655795b`, 2026-12-16) só aceita o envelope
`infisical:v` — `CredentialEncryptionError: Unsupported credential ciphertext format`. Dos 3 testes deste cenário, 2 passam
(o simulador privado publica o endpoint privado; o classificador real responde `private_no_route`/`cloud_api` sem tocar o
front) e o 3º — a coleta completa, que precisa do cliente AWS da conta — cai nessa causa ambiental. O harness não é da
allowlist da fase: corrigi-lo é tarefa do repositório, não deste cenário.

**Estado (medido na vps-02, 2026-12-21):** o cenário privado do EKS está **ligado** na HML, com a decisão autorizada
do dono: a unit `sim-aws` carrega o ficheiro de ambiente `sim-aws-private-env` (`AWS_SIM_EKS_PRIVATE_CLUSTERS=
eks-cluster-0171`) e o front `sim-k8s-front` recusa o hostname do apiserver do EKS com **444**. A descoberta do EKS cai
em `private_no_route`, e a leitura direta e as escritas governadas do EKS ficam fora enquanto o cenário estiver ligado.
O rollback é `-Action K8sPrivate -Mode Off`.


## 10. Cenário de AKS e GKE privados (SIM-AG-1b)

O mesmo desenho da SIM-AG-1, agora nas outras duas nuvens: o cluster semeado de cada uma
(`aks-cluster-0043` na `sub-01`, `gke-cluster-0077` no `contoso-prod-01`) pode ser publicado
como **privado**, e o front da vps-02 passa a recusar o hostname do apiserver daquela nuvem.

**AKS.** O `azure-sim` publica, no cluster listado, os três membros que a referência do AKS
documenta para um cluster privado:

- `properties.apiServerAccessProfile.enablePrivateCluster` = `true` ("Whether to create the cluster as a private cluster or not");
- `properties.apiServerAccessProfile.enablePrivateClusterPublicFQDN` = `false` ("Whether to create additional public FQDN for private cluster or not");
- `properties.privateFQDN` = o FQDN privado ("The FQDN of private cluster").

Fonte (consultada em 2026-12-20): *Managed Clusters - Get*,
https://learn.microsoft.com/en-us/rest/api/aks/managed-clusters/get?view=rest-aks-2025-09-01 —
o membro é publicado ali com o nome `privateFQDN`, que é o nome emitido aqui. O wire real do
ARM usa `privateFqdn` (captura real de um cluster público, 2026-12-03:
`cloudpilot-deploy/docs/cloud-100-operational/evidence/p34/up-p34-attempt2-rbac-appid-forbidden.txt`):
a divergência entre o nome publicado e o nome do wire fica registrada aqui e no docstring da
projeção — **o nome publicado pela documentação é o que o simulador emite**.

O FQDN privado é o **rótulo do próprio FQDN do cluster** sob a zona privada que o AKS publica
(`privatelink.<region>.azmk8s.io`, *Private AKS clusters*, consultado em 2026-12-20). O FQDN
público (`properties.fqdn`) **continua publicado**: a referência não diz que ele desaparece num
cluster sem FQDN público, e o que a página não publica fica fora do artefato.

**GKE.** O `gcp-sim` publica, no cluster listado, `controlPlaneEndpointsConfig` com os membros
que a referência do Kubernetes Engine publica:

- `ipEndpointsConfig.enabled` = `true` ("Controls whether to allow direct IP access");
- `ipEndpointsConfig.enablePublicEndpoint` = `false` ("Controls whether the control plane allows access through a public IP");
- `ipEndpointsConfig.privateEndpoint` = o endereço interno do control plane (RFC 1918, derivado da identidade do cluster, como o estate deriva o seu);
- `dnsEndpointConfig.endpoint` = `uid.<location>.gke.goog` ("A DNS format address ... Ex: uid.us-central1.gke.goog");
- `dnsEndpointConfig.allowExternalTraffic` = `false` ("Controls whether user traffic is allowed over this endpoint").

Fonte (consultada em 2026-12-20): *Cluster* (v1),
https://docs.cloud.google.com/kubernetes-engine/docs/reference/rest/v1/projects.locations.clusters

O espelho **deprecated** `privateClusterConfig.enablePrivateEndpoint` **não é publicado**: a
mesma página diz que ele e `enablePublicEndpoint` "cannot be specified at the same time", e o
próprio membro está marcado como deprecated.

**A alternância (padrão desligada).** Uma lista por emulador: `AZURE_SIM_AKS_PRIVATE_CLUSTERS` e
`GCP_SIM_GKE_PRIVATE_CLUSTERS` (nomes separados por vírgula). **Vazias** = todos os clusters
seguem públicos, com o documento publicado byte a byte igual ao de antes da flag (congelado por
teste: `emulators/azure-sim/azure_sim/tests/test_aks_private_cluster.py` e
`emulators/gcp-sim/tests/test_gke_private_cluster.py`). A lista segue o **nome**, e o estate
reutiliza o nome entre as subscrições (Azure) e entre os projetos (GCP): um nome listado torna
privado o cluster desse nome em cada um deles.

**A variante DNS do GKE.** A segunda lista, `GCP_SIM_GKE_DNS_ONLY_CLUSTERS`, publica o cluster
com o IP público **desligado** e o endpoint DNS **aberto** (`allowExternalTraffic: true`): o
cluster **tem rota** (pelo DNS) e a classificação não pode chamá-lo de privado. O front serve o
endpoint DNS do cluster (`uid.southamerica-east1.gke.goog`, o endereço que o simulador publica)
e, no cenário privado, recusa-o junto com a família do hostname.

**O front recusa e conta.** Com o cenário ligado, o bloco da nuvem em `nginx/k8s-front.conf`
gerado responde `444` em vez de fazer proxy para o apiserver do kwok — não há rota para um
apiserver privado. Cada tentativa fica no log de acesso do front (`access_log /dev/stdout
aks_host` / `gke_host`, com o host e o status): **o contador do front é a prova** de que o
produto não tentou conectar direto (o contador fica em zero). Os blocos privados são gerados sob
demanda (`gen-k8s-units.ps1 -AksPrivate` / `-GkePrivate`); o arquivo versionado continua sendo o
público.

**O interruptor na vps-02.** `deploy/vps02/scripts/deploy.ps1 -Action K8sPrivate -Mode On|Off
-Cloud eks|aks|gke|all` (padrão `eks`, o da SIM-AG-1):

```powershell
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8sPrivate -Mode On -Cloud aks   # o cenário privado do AKS
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8sPrivate -Mode On -Cloud gke   # o cenário privado do GKE
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8sPrivate -Mode Off -Cloud all  # rollback: o cenário público
```

A ação escreve o arquivo de ambiente do cenário da nuvem escolhida
(`~/.config/cloudpilot-hml/sim-azure-private-env`, `sim-gcp-private-env`), acrescenta
`EnvironmentFile=<caminho absoluto>` à unit do emulador no host, gera a conf do front com a
recusa de **todas** as nuvens cujo cenário está ligado e **reinicia só o emulador da nuvem e o
`sim-k8s-front`** — os `hml-*` e os clusters kwok não são tocados. O rollback é o mesmo comando
com `-Mode Off`, e o estado do cenário é o arquivo no host, então o `-Action Env` e o
`-Action Units` o restauram no fim.

**O teste de contrato da classificação é da SIM-AG-2.** A classificação do produto para AKS e
GKE (`classify_aks_reachability` / `classify_gke_reachability`) vive na AG-1b do CloudPilot, que
**não está mergeada** na `main`: sem ela não há o que chamar, e o teste que a prova é da SIM-AG-2.
O que esta fase fecha é o lado do simulador (os membros publicados e o congelamento do cenário
público) e o lado do front (a recusa e a contagem).

## 11. Agente outbound (SIM-AG-2)

O `cloudpilot-cluster-agent` (AG-2, repositório `efcunha/cloudpilot-cluster-agent`) lê os três clusters
KWOK da HML e **empurra** o inventário para o CloudPilot de HML. Ele nunca escuta uma porta e a HML nunca
alça uma conexão para ele: o caminho é só de saída, do agente para o produto.

### As units

| Unit | O que é | Rede | Memória | Porta |
|---|---|---|---|---|
| `sim-agent-eks` / `sim-agent-aks` / `sim-agent-gke` | o agente de cada cluster (`gen-k8s-units.ps1 -AgentImage`) | `hml.network` | 160 MiB | nenhuma |
| `sim-agent-ingest` | o front TLS do ingest (`agent-ingest.synthetic-clouds.test`) | `hml.network` | 192 MiB | nenhuma |

A unit do agente referencia a imagem **por digest** (`ghcr.io/efcunha/cloudpilot-cluster-agent@sha256:<digest>`),
nunca por tag. O digest é um **parâmetro** do gerador (`-AgentImage`): o repositório não guarda uma digest que
ninguém publicou ainda, e a unit é renderizada no host pela ação `AgentUnits` com a digest recebida.
A imagem é verificada com `cosign verify` **antes** do uso — sem cosign na vps-02 a ação aborta e a imagem
não é puxada.

O front do ingest é uma unit **à parte** (`sim-agent-ingest`), não o `sim-front`: o hostname
`agent-ingest.synthetic-clouds.test` carrega **uma** rota (`/api/v1/k8s/agent/`) e nada mais — o resto é
404. O `nginx/agent-ingest.conf` é gerado por `gen-k8s-units.ps1` e o certificado do front ganha o nome novo
pelo alias da unit (`front_leaf.py` deriva o SAN das linhas `NetworkAlias=`).

### A leitura do cluster

O agente lê cada cluster com um usuário estático novo, `cloudpilot-agent` (grupo `cloudpilot-agent`), cujo
token fica em `~/.config/cloudpilot-hml/k8s/agent/<cloud>.token` (0600). O `ClusterRole` é **renderizado do
chart** do agente (`helm template charts/cloudpilot-cluster-agent -s templates/clusterrole.yaml`) e o
`ClusterRoleBinding` liga o **grupo** (o chart liga um ServiceAccount; o agente da HML se autentica com token
estático). O verbo é só `get`, `list` e `watch`: o agente nunca escreve no cluster.

### A saída

`--cloudpilot-url https://agent-ingest.synthetic-clouds.test`, com a CA da HML em `--ca-bundle`. O `--cluster-id`
é **o id que o CloudPilot registrou** (ARN do EKS, ARM resource id do AKS, id do container API do GKE): o
`seed-hml-agent.ps1` lê o id da própria API e o grava em `~/.config/cloudpilot-hml/agent/<cloud>.cluster-id`; o
agente nunca o reconstrói.

### O que foi medido e o que não foi

* **Medido (local, 2026-12-20):** o contrato local (`tests/contract_cloudpilot/test_agent_contract.py`) — o agente
  real com `--once --dry-run` contra os três clusters, o payload contra o esquema v2 do CloudPilot, as contagens
  contra o `expected` do bundle e a visão do seeder (`live-<cloud>.json`), os objetos de Karpenter por nuvem e a
  allowlist de labels. **38 passaram** (com o agente corrigido na v0.1.3; antes eram 35 e 3 xfailed).
* **Medido (vps-02, 2026-12-20):** a imagem `sha256:286532cf...dbd526` (release v0.1.3) verificada com `cosign`
  (identidade do workflow de release) e puxada por digest; as três credenciais no host em 0600 (as obsoletas foram
  revogadas pela API, o segredo só sai uma vez); a identidade estática `cloudpilot-agent` e o RBAC aplicados nos
  três clusters; as quatro units de pé; o **CA reemitido com a mesma chave** (o SKI que o OpenSSL 3.x exige) e o
  **leaf do front reemitido** com o SAN `agent-ingest.synthetic-clouds.test`, que não chegava ao certificado.
* **Defeito do agente (medido, 2026-12-20):** `collectors.py::_collect_usage` lê o uso no topo da medição; o
  `NodeMetrics` traz o uso no topo e o `PodMetrics` não (o uso de um pod vive em `containers[].usage`). Efeito:
  `usage_pods` chega ao produto com o uso de **nenhum** pod (`cpu_usage_m` nulo), enquanto `usage_nodes` está
  certo. A correção é no repositório do agente; o teste de contrato marcava a falha como esperada (xfail strict).
  **Corrigido pelo dono no release v0.1.3** (PR #4 do agente), com a imagem medida acima: o marcador estrito saiu
  e o teste passa a medir o uso dos pods (38 passed). O marcador revelou um defeito do próprio teste — a soma
  esperada incluía os pods de add-on que o harness deixa no cluster e o filtro somava só os pods do bundle — e a
  comparação passou a ser feita sobre o mesmo conjunto dos dois lados.
* **Medido na HML (2026-12-21, SIM-AG-2F):** o ingest do agente funciona com o **contrato v2** — o backend da HML corria
  `ghcr.io/efcunha/cloudpilot-backend:c7998587-hml` (com o PR #613 do CloudPilot mergeado), e o payload v2 do agente
  é ingerido pelo produto (sem `422 agent_schema_invalid`). A corrida final do marco M7 passou com `FAILURES: 0` e o
  item `0 environment` PASS (o fingerprint do runtime — contentor, imagem, `StartedAt` e revisão do Alembic — é igual
  antes e depois), o que prova que a medição não misturou dois ambientes. A tabela final está no README de
  `deploy/vps02` e no relatório AFFiNE do SIM-AG-2F. **A imagem em uso foi actualizada pela SIM-AG-2G — ver o addendum no fim.**

## Addendum SIM-AG-2G (2026-12-21) — imagem canónica

* **A HML corre a release `8e129a1b-hml`:** depois do merge do PR #632, o backend foi construído pelo
  `backend/Dockerfile` com `APP_COMMIT=8e129a1b` (label `org.opencontainers.image.revision=8e129a1b`, id
  `00b38ead5551…`) e o frontend pelo `build-frontend-hml.ps1` com `-CpTag 8e129a1b` (`8e129a1b-hml`, id
  `8db41f60ded7…`). Os pins do `main` (PR #635) e as sete units vivas coincidem:
  `HML_ARTEX_ALIGNMENT: PASS (9 units, pins=main/manifest, healths=200)`. A corrida M7 mutante repetida nessa
  imagem deu `FAILURES: 0` (`0 environment` PASS, billing `318.8419` antes = depois, `MemAvailable=26110 MiB`).
  Os detalhes de proveniência estão no addendum do README de `deploy/vps02`.
