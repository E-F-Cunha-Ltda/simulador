# Relatório final: cobertura Kubernetes (EKS, AKS, GKE) com kwokctl + KWOK + Karpenter KWOK

Tarefa `k8s-kwok-coverage`, branch `feat/k8s-kwok-coverage` (base `a5444dcf`, ponta `ccd1d9da`), medido em 2026-12-04.
Veredito da revisão (passo 3): **APROVADO**, sem achados bloqueantes.

## 1. Resultado em uma página

O simulador agora serve um cluster Kubernetes **real** por nuvem (kube-apiserver, etcd, kube-controller-manager,
kube-scheduler, KWOK, metrics-server e Karpenter KWOK), semeado a partir do estate, com a forma dos clusters reais
capturados em 2026-12-03:

| Nuvem | Cluster semeado | Versão do apiserver |
|---|---|---|
| EKS | `eks_cluster-0171` (conta 911368690069, us-east-1) | v1.37.1 |
| AKS | `aks_cluster-0043_FINAL_v2` (sub-01, westeurope) | v1.36.5 |
| GKE | `gke_cluster-0077 (do not delete)` (contoso-prod-01, southamerica-east1) | v1.36.4 |

O alvo é o modo **leitura com provedor da nuvem via `cluster_account_map`**. O modo OpenCost não é alvo. O contrato A11
roda o código **real** do CloudPilot (`D:\Projetos\cloudpilot-deploy`, commit `2c2e4258`, somente leitura) contra os três
clusters e os simuladores: **71 testes, todos passando, 170 s**. Cada aba tem, nas três nuvens, uma célula **OK**,
**LIMITE** (diferença asserida, com motivo) ou **ACHADO** (defeito do CloudPilot asserido). Não há célula sem prova.

"Cobrir completamente" aqui significa: tudo que o código do CloudPilot lê nas oito abas e tudo que ele escreve é servido
com a forma capturada, exceto os limites da seção 4, que não se fecham e estão asseridos por teste. **A HML ainda não conta
como coberta**: as units de podman nunca rodaram (seção 8). Nada foi implantado.

## 2. Matriz de cobertura por aba × nuvem (medida pelo contrato A11)

Fonte: `docs/regression/k8s-cobertura-abas.md`, saída registrada do contrato. Cada célula é a asserção contra os valores
esperados do estate (bundle mais o que o seeder escreve), nunca contra números copiados da saída.

| Aba | EKS | AKS | GKE |
|---|---|---|---|
| Overview: cluster em `clusters` e `cluster_account_map` | OK | OK | OK |
| Overview: custo do dia = estate | OK (tag `aws:eks:cluster-name`, tier RESOURCE_TAG) | OK com ACHADO 10 (`UsageDate` somado ao custo) | OK (`goog-k8s-cluster-name`, via proxy de BigQuery) |
| Overview: rateio por namespace | OK (0,5/0,5) | OK (0,6/0,4) | OK (0,6/0,4) |
| Overview: uso vivo `k8s_metrics_api` | OK | OK | OK |
| Overview: storage/network | LIMITE (0) | LIMITE (0) | LIMITE (0) |
| Overview: `estimated` | OK | ACHADO 13 | OK |
| Allocation: namespaces, % = 100, modelos `request` e `actual_usage` | OK | OK | OK |
| Allocation: workload | OK (`replicaset/<rs>`) | OK | OK |
| Allocation: team/environment/product | OK com ACHADO 12 | OK com ACHADO 12 | OK com ACHADO 12 |
| Allocation/Chargeback: `cpu_cost + memory_cost` = total | ACHADO 11 | OK | OK |
| Chargeback: `actual_usage`, `request`, `showback` por team | OK | OK | OK |
| Chargeback: `department` | OK com ACHADO 8 | OK com ACHADO 8 | OK com ACHADO 8 |
| Rightsizing: 7 dias `k8s_metrics_api` → `ready` | OK | OK | OK |
| Governance: compliance e tagging | OK | OK | OK |
| Nodes: detector de add-ons | OK (`karpenter_aws`) | OK (`aks_nap`) | OK (`karpenter_gcp`) |
| Nodes: NodePool/NodeClaim/NodeClass com kinds e versões reais | OK (EC2NodeClass v1) | OK (AKSNodeClass v1beta1) | OK (GCENodeClass v1alpha1) |
| Nodes: `kwok-lab` | LIMITE | LIMITE | LIMITE |
| Nodes: métricas do Karpenter por `service_proxy` | ACHADO 9; leitura direta do apiserver = estate | LIMITE (NAP gerenciado, 404) | ACHADO 9; leitura direta = estate |
| Nodes: modo `prometheus` | LIMITE (anti-SSRF recusa IP privado) | n/a | n/a |
| Nodes: inventário por nodepool/capacity/instance/zona/`providerID` | OK | OK | OK |
| Nodes: preço do nó (Price List) | LIMITE (decisão 7) | n/a | n/a |
| Nodes: NAP | n/a | OK | OK |
| Operations: nodes, pods, Deployments, eventos (dedupe, janela de 1 h) | OK | OK | OK |
| Operations: SSM readSets ops/nodes/metrics/consolidation | OK | n/a | n/a |
| Config: discover-clusters | OK (ARN) | OK (id ARM) | OK (selfLink) |
| Config: test-connection do provedor | OK (STS) | OK (Resource Groups) | OK |
| Config: cliente READ do apiserver com CA verificada | OK | OK | OK |
| Escritas: NodePool, SSA `cloudpilot`, `dryRun`, rollback, goldilocks, `apply_requests`, power schedule | OK | recusado `unsupported_provider` (OK) | recusado `unsupported_provider` (OK) |
| Escritas: conflito de `managedFields`, revalidação de `resourceVersion` | OK; ACHADO 15 | n/a | n/a |
| CUR legado (decisão 4) | OK; ACHADO 14 (tag `aws:*` descartada) | n/a | n/a |
| Logs e exec de pod | OK: nenhum uso em `backend/app` | idem | idem |

"n/a" é célula que o produto não tem para aquela nuvem (por exemplo, escrita só existe no EKS no CloudPilot). A lista
completa, com a justificativa de cada célula, está em `docs/regression/k8s-cobertura-abas.md`.

## 3. Recursos medidos (Docker 27.5.1 / Kiri, 2026-12-04T18:04Z, 5 amostras por fase)

| Cluster | Pico MiB (4 fases) | CPU média típica |
|---|---|---|
| EKS | 641,9 | 2,6 a 3,6 % de 1 núcleo |
| AKS | 501,7 | 2,7 a 7,8 % |
| GKE | 593,6 | 2,3 a 3,3 % |

Pico por componente (MiB): kube-apiserver 318,8 (EKS), etcd 56,1, shim do Karpenter 103,1, Karpenter KWOK 53,6,
kube-controller-manager 35,8, kube-scheduler 34,4, KWOK 36,6, metrics-server 27,5. Semeadura dos três clusters: 28,6 s.
`kubectl top pods -A`: 169 a 187 ms. Limites das units (pico + 30 %): apiserver 420m, etcd 75m, shim 136m; soma
**2 549 MiB** (EKS 895, AKS 759, GKE 895), dentro de 4 GiB. **Podman rootless na vps-02 não foi medido.** O pico do
one-shot `sim-k8s-bundle` (limite 1 536m) também não.

## 4. Limites que não se fecham (asseridos por teste)

1. Nós do `kwok-lab` têm `providerID` `kwok://…` e capacidade aproximada: o KWOK não emula o tipo de instância real.
2. `price_estimate`, `interruption_received` e `interruption_deleted` do EKS são séries **sintéticas**, marcadas
   `(synthetic: simulador)` no HELP e `simulador_synthetic_series{family}=1`. O GKE não as tem.
3. AKS NAP é gerenciado pela Azure: sem Service nem Pod `karpenter`; o produto lê só CRDs e `nodeProvisioningProfile`.
4. Sem logs do kubelet e sem `exec` de pod. O CloudPilot não usa (`read_namespaced_pod_log`,
   `connect_get_namespaced_pod_exec`, `pods/log`, `pods/exec` ausentes em `backend/app`).
5. Preço de nó: o filtro `capacitystatus=Used` não tem página oficial; o tipo tem preço sem ele (provado); o atributo
   não é emitido (`unverified`).
6. storage e network = 0 no modo nativo do CloudPilot; escritas só no EKS (comportamento do produto); modo Prometheus
   recusado pelo anti-SSRF na HML.
7. Um apiserver servido por nuvem; os nós criados pelo Karpenter (`kwok-lab`) não têm uso `metrics.k8s.io` na HML.
8. Rótulos capturados sem fonte oficial não são emitidos: `topology.k8s.aws/zone-id`, `karpenter.azure.com/sku-*`,
   `kubernetes.azure.com/scalesetpriority`, nome de nó do NAP.
9. Ficam **fora da cobertura provada**: ciclo de vida de add-on do EKS (flag desligada na HML), exportação de chargeback e
   ações de decisão (flags ligadas na HML, sem teste de contrato; a revisão sugere desligá-las até haver cobertura),
   divergência 0,6/0,4 do OpenCost no EKS (o produto usa 0,5/0,5 no modo nativo) e as chaves de podman nunca executadas.

## 5. Decisões abertas e o que as evidências mostraram

**D1. Como as métricas do Karpenter chegam ao CloudPilot.** Modo `prometheus` é inviável em HML: o
`validate_outbound_endpoint` recusa todo IP privado e a rede `cloudpilot-hml` só tem IPs privados. Decisão: `service_proxy`
em EKS e GKE. A tentativa A **passou**: o Pod `karpenter` recebe `status.podIP` do shim (`k8s-sim`), o EndpointSlice é
montado pelo controller e `GET …/services/karpenter:http-metrics/proxy/metrics` respondeu **20/20 em 10 min** nas duas.
O plano B (reescrita no nginx) não foi necessário. No AKS não há objeto, e o proxy devolve `NotFound` como o real.
Efeito colateral: o cliente kubernetes 37 recusa o `_preload_content` que o produto passa (ACHADO 9), então o modo falha
em qualquer cluster; a leitura pelo caminho do apiserver, parseada pelo produto, bate com o estate.

**D2. NodePool → NodeClass.** O Karpenter KWOK só gerencia `KWOKNodeClass`. Decisão híbrida: NodePools fiéis
(EC2NodeClass, AKSNodeClass, GCENodeClass, com `status`) mais um pool vivo `kwok-lab`. Spike de 10 min por cluster:
`resourceVersion` e uid dos objetos fiéis ficaram inalterados e nenhum foi apagado. O plano B não foi necessário. O
`kwok-lab` provou o ciclo vivo: 2 pods de 1 cpu criaram 2 NodeClaims `Ready` em cerca de 5 s; com 0 réplicas consolidaram
em 75 s e `karpenter_nodeclaims_disrupted_total{reason="empty"}` = 2.

**D3. kube-controller-manager e kube-scheduler ligados.** Necessários para o subresource `scale` das power schedules mexer
em pods. Contenção: `--controllers=deployment,replicaset,statefulset,daemonset,job,cronjob,endpointslice,endpoint,namespace,serviceaccount,disruption`
(sem HPA, `nodelifecycle`, `podgc`, garbage collector) e `--disable-admission-plugins=TaintNodesByCondition` no apiserver
(senão todo nó novo fica `not-ready` para sempre). Portão de 15 min nas três nuvens: nenhum pod semeado mudou de uid, nome
ou nó, nenhum ReplicaSet novo, nenhuma réplica alterada. O plano B não foi necessário.

Decisões menores do plano de execução, todas com evidência no `docs/regression/k8s-cobertura-abas.md`: endpoint do GKE só
com o host (1); `goog-k8s-cluster-name` nas linhas detalhadas (2); SA GCP em `contoso-prod-01` (3); CUR publicado no S3 do
aws-sim (4); aliases de STS/EKS só no `sim-front` (5); programa SSM do CloudPilot executado num nó gerenciado simulado (6);
preço sem `capacitystatus` (7); proxy de BigQuery contornando o conflito de alias `UNNEST(labels) AS labels` do
`bqemulator` (A); eventos redatados pelo tick (B).

## 6. Números de fidelidade e testes

Medidos em 2026-12-04 na revisão `24561ebb`. Os commits seguintes (`a3867a52`, `ccd1d9da`) mexeram só em
`ssm_node`, deploy, docs e testes, e a revisão reconferiu a igualdade com a linha de base.

| Medida | Linha de base (`a5444dcf`) | Final | Diferença |
|---|---|---|---|
| `--ready` | 60 PRONTO | **60 PRONTO** | nenhuma (AGENTS.md citava 49, defasado) |
| `--matrix` | gerado 60, falta 0, bloqueado 0 | **gerado 60, falta 0, bloqueado 0** | nenhuma |
| `--destinations` | 11 publicadas, 5 sob demanda, 44 rotas ao vivo, 0 lacunas | **11 / 5 / 44 / 0** | nenhuma |
| `--scores` | 415/415 contadas, 5 puladas, 100,00 % (aws 161, azure 84, gcp 175) | **415/415, 5 puladas, 100,00 %** | nenhuma |
| ruff `--config` | 4 erros nomeados | 4 erros nomeados | nenhuma |
| mypy | 9 | **9** (6 novos erros do trabalho foram limpos em `ccd1d9da`) | nenhuma |
| Suíte do gerador | 1568 passed, 4 failed, 20 skipped | **1875 passed, 4 failed, 20 skipped** (1029 s no registro do final) | +307 passando |
| Contrato A11 | n/a | **71 passed** (170 s) | novo |

As 4 falhas são as mesmas da linha de base: deriva do pino do repositório do CloudPilot
(`test_cloudpilot_contract_cost_aws.py` 2, `test_cloudpilot_reads.py` 2). O contrato novo mora em
`specs/k8s-cluster/*.contract.json`, fora do glob das superfícies, por isso as 60 superfícies não se moveram.
A duração da suíte final aparece como 818 s no `AGENTS.md` e como 1029 s em `final-pytest.txt`; o registro do arquivo
é o que este relatório cita.

## 7. Achados do produto (A13, somente registrados; nada foi alterado no CloudPilot)

O CloudPilot é somente leitura nesta tarefa. Quinze achados: 1 a 8 herdados da análise de cobertura, 9 a 15 novos.

1. `_parse_nodepool` trata `status.conditions` como dict; o real é lista.
2. `NodeClaim.node_name` vem do label `kubernetes.io/hostname`, não de `status.nodeName`.
3. Requisitos do NodePool só lidos de `node.kubernetes.io/instance-type`.
4. `providers/azure.py` depende de `properties` na listagem de recursos.
5. `provider_type=opencost` marca `opencost_prometheus`, inelegível para rightsizing.
6. Escritas só AWS (`unsupported_provider`).
7. storage/network = 0 no modo nativo.
8. `department` não tem autotag (sempre `unassigned`).
9. `_read_service_proxy` passa `_preload_content=False` ao `call_api`, recusado pelo cliente kubernetes 37: o modo
   `service_proxy` devolve `service_proxy_unreachable` em qualquer cluster.
10. `_sum_query_rows` (AKS) soma o `UsageDate` numérico (YYYYMMDD) ao custo diário.
11. O EKS reparte `cpu_cost`/`memory_cost` como fatias do cluster (`custo × cpu_pct`): `cpu + memory ≠ total`.
12. Labels de Deployment nunca chegam aos snapshots (o workload é `<kind>/<rs>` ou o nome do ReplicaSet).
13. O AKS grava `estimated` só em `metadata`; o campo tipado fica `False`.
14. O parser do CUR legado descarta `resourceTags/aws:*` (só `user:`); a atribuição por tag do EKS só funciona com FOCUS.
15. A revalidação estrita de `resourceVersion` entre dry-run e apply falha quando um controller escreve o status no meio.

Também registrado: a fórmula de rateio difere por nuvem (EKS 0,5/0,5; AKS e GKE 0,6/0,4), enquanto o bundle e o k8s-sim
usam 0,6/0,4 nas três.

## 8. Deploy na vps-02: pronto, não executado, aguarda autorização do usuário

Pré-condições: `MemAvailable` ≈ 13 a 14 GiB (o deploy aborta abaixo de 6 GiB); o deploy de HML do simulador de 2026-12-03
está de pé; a vps-01 (produção) não é tocada.

```powershell
pwsh -File deploy\vps02\scripts\gen-tls.ps1                 # local: CA do front + PKI dos clusters; ca.key nunca sobe
pwsh -File deploy\vps02\scripts\build-push.ps1               # imagens próprias no commit atual
# construir localhost/karpenter-kwok:v1.15.1 (cabeçalho de deploy/k8s-kwok/karpenter-kwok/Containerfile)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Images
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Certs     # sobe os segredos dos clusters (allow-list, nunca ca.key)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Env       # acrescenta K8S_FINOPS_* e CUR_RESOURCE_LEVEL_ENABLED ao hml-app.env
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8s       # imagens por digest, units, ordem de subida, seed
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8sStatus
# depois: systemctl --user restart hml-backend hml-worker hml-beat, e seed-hml-accounts.ps1
```

Ordem do `-Action K8s`: bundle, etcd/apiserver/kwok/metrics-server/scheduler (e shim), seed estágio 1, kcm, seed estágio 2,
Karpenter, `sim-k8s-front`, reinício dos três simuladores, `sim-k8s-tick.timer`. O seeder é idempotente (`changes=0`).

Riscos declarados: chaves de podman nunca executadas (`IP=`, `AddHost=`, `Entrypoint=`, `DropCapability=ALL` com `Pod=`,
etcd rootless, ExternalName→localhost nas métricas, portas 8082/8083 do Karpenter). Reiniciar um apiserver reinicia o pod
inteiro; reiniciar `sim-k8s-bundle` reinicia `sim-aws`, `sim-azure`, `sim-gcp`, e `hml-worker` e `hml-beat` precisam de
`systemctl --user start hml-worker hml-beat`. **Rollback** (tudo aditivo): desabilitar `sim-k8s-tick.timer`, parar
`k8s-*` e `sim-k8s-front`, remover as units `k8s-*` e `sim-k8s-*`, reinstalar as units dos três simuladores do commit
anterior e pôr as flags `K8S_FINOPS_*` em `false`.

Sugestão para decidir junto: ligar ou não `K8S_FINOPS_CHARGEBACK_EXPORT_ENABLED` e `K8S_FINOPS_DECISION_ACTIONS_ENABLED`
na HML (hoje ligadas, sem prova de contrato).

## 9. Onde está o material

- Matriz e achados: `docs/regression/k8s-cobertura-abas.md`; arquitetura, limites e deploy: `docs/k8s-kwok-clusters.md`;
  shim do Karpenter: `docs/k8s-sim-karpenter-metrics.md`; runbook: `deploy/vps02/README.md`; resumo operacional: `AGENTS.md`.
- Harness local: `deploy/k8s-kwok/` (`cluster.ps1`, `measure.ps1`); contrato: `tests/contract_cloudpilot/`.
- Plano e revisão da tarefa: `.agents/tasks/k8s-kwok-coverage/plan.md` e `review.md`.
- Nenhum segredo está neste relatório. Tokens e chaves vivem em `deploy/k8s-kwok/.state/` (git-ignorado) e fora do
  repositório (`%LOCALAPPDATA%\simulador-vps02\k8s`).
