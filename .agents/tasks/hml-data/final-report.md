# HML do CloudPilot na vps-02 — relatório final (2026-12-04)

Continuação da tarefa interrompida: estabilizar a HML, fechar a reentrega do GCP, levar a correção da Azure,
rodar as varreduras, criar a configuração de custo, rodar **um** gate e classificar o que sobrou.
Todos os números abaixo foram medidos nesta execução; nada é estimativa.

## 1. Estabilização: `hml-worker` unhealthy

**Causa (medida).** Duas tarefas **duplicadas** `app.tasks.gcp_ingestion_sync.sync_gcp_focus_for_account`
(21:18 e 21:19, enviadas pela sessão anterior) rodavam ao mesmo tempo nos dois pool workers, cada uma com uma
página de 47 MB do BigQuery em memória (`sim-front`: `GET .../queries/... 200 46993903`), paradas em
`idle in transaction` por mais de 20 min. O container chegou a **2,72 GB do teto de 3 GiB**, com
`memory.pressure full avg10=13.56` e `memory.high=max` (o controlador de memória do cgroup não é delegado ao
`deploy`, então `MemoryHigh` é inerte e só o `--memory` vale). Nesse estado, `podman exec hml-worker true`
**travava** (rc 124) enquanto `podman exec` em `hml-backend` e `hml-beat` retornava 0: o healthcheck do unit
(`grep -aq celery /proc/1/cmdline`) falhava com exit 125 e o unit ia para `unhealthy` **com o worker vivo**.

**Correção (lado da HML).** `deploy/vps02/quadlet/hml-worker.container`: `--memory=4g`, `MemoryHigh=3400M`,
com a causa escrita no arquivo (commit `c0705e52`). Units re-renderizados com
`-SimTag 387ede3d -CpTag f8ac5a1c-costfix-azfix-hml` (o `-SimTag` tem de ser o que está rodando, senão as
units do simulador passariam a apontar para uma tag que não existe). Depois: worker **healthy**, exec
funcionando, 623 MB / 4 GiB, MemAvailable 11,7 GiB.

## 2. GCP de 2026-11-01 a 2026-12-03

| Onde | Resultado |
|---|---|
| BigQuery (`gcp_billing_export_v1_...`) | **78 dias / 51 420 linhas** = 45 dias do estate (2026-01-01..02-14, 14 110) + **33 dias 2026-11-01..12-03** (37 310) — sem buraco |
| Ingestão na HML (1 tarefa) | 207 s; `rows_acquired=37 310`, `records_processed=36 636`, `failed=0`, `duplicate_natural_keys=674`, `records_replaced=20 477` |
| `focus_cost_records` (GCP) | **33 dias distintos, 36 636 linhas, 2026-11-01..2026-12-03** |

Os 674 duplicados são a prova de idempotência da ingestão: a leitura cobre a janela inteira e a escrita só
acrescenta o que falta. A execução anterior não terminou porque as duas cópias disputavam 3 GiB.

## 3. Idempotência do BigQuery (reinício único, exigido pelo pedido)

`systemctl --user restart sim-bq` (cascata: `sim-gcp-provision` recarrega, `sim-gcp`, `sim-front`,
`hml-backend`; `hml-worker`/`hml-beat` param). O provisionador registrou `keep: ... already holds 51420 rows`
e `provisioning complete`. Contagens antes **e** depois, idênticas:

```
asset_inventory 111 · cud 3 · findings 322 · focus 0 · pricing 340 · resource 51420 · standard 51420
```

Arquivo: `tmp/bq-idempotency.txt`. (Nota: um unit transitório que consulta `is-active` de um oneshot com
`RemainAfterExit` nunca vê sair de `active`; o certo é olhar `ActiveState`/`SubState` = `active (exited)`.)

## 4. Correção da Azure na HML

Imagem `ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c-costfix-azfix-hml` (criada 2026-12-04 22:40 UTC), construída
do worktree `fix-cost-window` = `d2fa0612` (as duas correções), levada por `docker save | ssh | podman load`
(sem GHCR). **Verificado dentro da imagem em execução:** `end_excl` em `cost_insights.py` (10 ocorrências,
leituras em 680/1039/1541/1648) e o ramo `properties.nextLink` em `azure_ingestion/reader.py:514`.
Backup pré-migração `~/backups/hml-db-20261204-195523.sql.gz` (11 217 310 bytes, modo 600), alembic
`179_v179_plane_sync_plugin (head)`, backend/worker/beat/migrate na tag nova.

Reingestão da Azure sobre a janela (292 s): `rows_acquired=29 626`, `records_processed=29 626`, `failed=0`,
`window_start=2026-08-02` (`fresh`), `truncated=false`.

| | linhas em `focus_cost_records` | dias distintos |
|---|---|---|
| antes | 2 475 | 2 |
| depois | **29 627** | **125** (2026-08-02..2026-12-04) |

## 5. Varreduras (endpoints do produto; nenhuma linha inserida à mão)

| Varredura | Resultado | Como |
|---|---|---|
| Segurança — Azure | 52 findings (2 NSG CRITICAL + 50 Defender MEDIUM) | `POST /security/scan` |
| Segurança — GCP | **67 findings** (SCC 65 + firewall 2), `coverage_percent=100`, `outcomes={'scc': 'evaluated', 'firewall': 'evaluated'}` | depois de corrigir o CA do gRPC (abaixo) |
| Segurança — AWS | **falha**: `security_scan_account_failed ... InvalidParameterValueException` na chamada de Config/Describe | ver classificação |
| Drift | **240 resources com drift** (78/75/87), 0 unmanaged, 0 missing, cobertura 79,3/80,1/76,9 % | 3 stacks descobertos (`GET /drift/discover-stacks`), registrados por `POST /drift/stacks` (caminho do produto), `POST /drift/scan` em 10 s |
| Compliance | CIS_AWS_1.5 **77,8** (7/9), SOC2 **100,0** (7/7), PCI_DSS_4.0 **71,4** (5/7) | `POST /compliance/check/{framework}` |

**Correção de HML necessária para o GCP:** o gRPC do google-cloud não lê `REQUESTS_CA_BUNDLE` e a varredura
falhava com `Handshake failed ... CERTIFICATE_VERIFY_FAILED`. Acrescentado
`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH=/certs/ca-bundle.pem` em `hml-backend/worker/beat` (commit `b99b41aa`);
com isso a varredura GCP completa com 100 % de cobertura.

## 6. Configuração de HML (orçamentos e dimensões de custo)

Script idempotente `deploy/vps02/scripts/seed-hml-config.ps1` + `bin/seed_hml_config.py` (commit `1592b424`),
tudo pela API, com o login vindo do env do próprio container. Limite = custo mensal medido
(`POST /costs/analyze`, últimos 30 dias completos) arredondado para cima em múltiplos de 500 USD; provedor sem
dado é pulado e reportado.

| Objeto | Valor |
|---|---|
| Orçamento AWS | custo 74 929,61 → limite **75 000** |
| Orçamento Azure | custo 119 106,53 → limite **119 500** |
| Orçamento GCP | custo 365 754,73 → limite **366 000** |
| Regras de dimensão | 5: `provider` (aws/gcp/azure, por conta), `environment` e `cost_center` (tags reais do estate) |

Segunda execução: `3 already present`, `5 already present`, nada criado.

## 7. Gate (uma execução) — `.agents/tasks/hml-data/gate.log`

```
api-data: FAIL | GATE: FAIL (5 regression(s), 33/38 passed) | retried once after a failed first run
nav-hml : FAIL | 7 passed (35.8s) | /finops falhou
DELIVERY-GATE: FAIL (api-data, nav-hml failed - delivery NOT proven)
```

### Classificação das 6 falhas

| # | Falha | Classificação | Evidência |
|---|---|---|---|
| 1 | `security/summary follows the selected cloud` (gcp_total_open=67, espera 0) | **não se aplica à HML** | a regra assume o fixture de uma nuvem só, sem findings GCP. O contrato que ela protege (não vazar o agregado) está cumprido: `summary?provider=gcp` = 67 = linhas GCP de `/security/findings?provider=gcp` |
| 2 | `analyze honors cloud on total/top_10` (gcp=40 220,20) | **não se aplica à HML** | mesma premissa: a HML tem GCP agora. O filtro funciona: aws 10 496,72 + azure 18 043,47 + gcp 40 220,20 = 68 760,39 = total do workspace |
| 3 | `analyze honors cloud on daily_series` (3 pontos) | **não se aplica à HML** | idem; a série é a do GCP |
| 4 | `analyze reports missing cloud honestly` (available=True) | **não se aplica à HML** | idem: o GCP não está mais ausente |
| 5 | `budgets provider=aws keeps attributed budgets` (all=3, aws=1, total_aws=1) | **não se aplica à HML** | a regra exige `total_aws >= all`, que só vale num workspace de uma nuvem; o orçamento AWS é devolvido e o total filtrado (1) é o do filtro |
| 6 | `nav /finops`: a página mostra "Data unavailable" | **defeito do CloudPilot** | `budget_actuals_sync`: `budget_sync_completed success=True` (AWS, `spent_usd=3 524,56`) e `budget_sync_no_data` para **azure e gcp** — *"Both API and internal sources returned no data for account … in period 2026-12-01..2026-12-05"* — embora `/costs/analyze` responda 18 043,47 (azure) e 40 220,20 (gcp) no mesmo período e `focus_cost_records` tenha as linhas. `/finops/budgets` devolve `spentUsd` só para o AWS |

Nenhuma das 6 é regressão das duas correções: as duas mexem em leitura de custo (janela) e paginação Azure, e
as duas foram provadas por teste e por medição. As 5 primeiras são regras com fixture desatualizada; a 6ª é um
caminho de *actuals* de orçamento que não lê `focus_cost_records` de GCP/Azure.

## 8. Fora do gate, registrado

- O `POST /compliance/check/{framework}` (legacy) casa findings **por categoria**, não por provedor: controles
  "AWS" falham por NSG da Azure e por firewall do GCP (`compliance_operational.py::check_compliance_legacy`),
  com `provider: aws` no `resource_context` e `account_id` da Azure. Achado, não corrigido (fora das duas
  correções aprovadas).
- A varredura de segurança da AWS não completa: `InvalidParameterValueException` numa chamada de
  Describe/Config do scanner (`app/services/providers/aws/security.py`, ramo de AWS Config) — a superfície de
  Config do `aws-sim` não aceita o parâmetro.
- `alert_evaluator` registra `RuntimeError ... attached to a different loop` no worker (tarefa devolve
  `status=error`), intermitente e anterior a esta execução.

## 9. Estado final da HML

`hml-backend`, `hml-worker`, `hml-beat`, `hml-frontend`, `sim-*` e `k8s-*`: **healthy/active**;
MemAvailable **12 088 MiB** (piso 6 GiB respeitado); nenhum `oom_kill`.
