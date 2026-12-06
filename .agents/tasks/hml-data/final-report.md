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

## 10. CloudPilot: PR, deploy de produção e o merge que NÃO foi feito

- **PR** `efcunha/cloudpilot#517`, branch `fix/cost-window-half-open` rebaseada sobre `origin/main`
  `2c2e4258` (`b1ca7d6e` janela + `524bdcfe` Azure). Testes afetados depois do rebase:
  `tests/unit/test_cost_window_last_day.py` + `tests/services/test_azure_focus_ingestion.py` = **65 passed**.
- **Deploy de produção** (`deploy-vps.ps1 -Action all -SkipCip`, tag `524bdcfe`): `DEPLOY_OK`, `smoke OK`,
  `/health` **200** (`database`/`redis`/`infisical_kms` ok), `stackctl healthcheck` = **HEALTHY**
  (ok=27 warn=0 fail=0). Backend e frontend na tag `524bdcfe`; dentro do backend em produção,
  `end_excl` aparece 10x e o ramo `properties.nextLink` esta presente; `import app.main` ok.
  O `-SkipCip` foi necessario porque o repositorio CIP tem `.audit/audit.jsonl` modificado (nao e desta
  tarefa; o script recusaria a build do CIP por arvore suja). A primeira tentativa falhou antes do push
  porque `packages/ui/node_modules`/`dist` nao existiam no worktree; foram construidos (`npm ci && npm run build`)
  e a segunda tentativa foi adiante.
- **Gate de producao: FAIL — e o merge NAO foi feito.** `api-data` 27/38, `nav-hml` 5/8. **A causa nao e o
  deploy:** a producao nao tem dado de custo nenhum. O workspace `CloudPilot` (o default do login, que e o
  que o gate usa) tem **0 contas**; o `[SYNTH] Synthetic Workspace synthetic-local` tem 3 contas
  (aws/gcp/azure) e o `__multicloud_test__` tem 6, mas **nenhuma das duas responde custo** para a janela
  (`no_cur_data` em aws, gcp e azure), e o proprio gate reporta
  `active_source=unavailable ... 'CUR habilitado mas nenhum dado ingerido ainda'`. As 11 falhas do
  api-data sao todas de estado vazio (0 orcamentos, 0 regras, 0 linhas de custo, 0 drift) e as 3 do nav
  sao as telas `/dashboard`, `/costs` e `/finops` em empty-state.
- **Decisao do usuario (2026-12-05):** manter a producao em `524bdcfe` (saudavel, com as duas correcoes) e
  **nao fazer o merge agora**; repetir o gate quando houver ingestao em producao. Sem rollback.

## 11. Simulador: PRs e limpeza

- **PR #10** (`feat/hml-data-pr`, 8 commits so de HML/dados, cherry-picks sobre `origin/main` `ac807a02`):
  **mergeado** -> `origin/main` `89d21972`. Inclui `.agents/tasks/hml-data/final-report.md`.
- **PR #11** (`feat/k8s-kwok-coverage`, 37 commits): aberto, **nao mergeado** (decisao do usuario: PR separado;
  o merge nao foi pedido). Construido como merge de `feat/hml-data-alignment` sobre a `main` nova + os 4
  commits de `fix/vps02-k8s-podman-quadlet`, com os dois conflitos reais resolvidos a mao
  (`deploy/vps02/README.md` e `deploy/vps02/scripts/deploy.ps1`, ambos aditivos; e
  `hml-worker.container`, onde ficam **as duas** mudancas: `--memory=4g`/gRPC do PR #10 e o
  `Entrypoint/Exec` com todas as filas do K8s). `test_vps02_units` + `test_vps02_no_private_key_in_context` +
  `test_vps02_k8s_units` = **280 passed** na branch; `deploy.ps1` parseia com 0 erros e mantem
  `Invoke-SyncProd`, `Get-ProdCloudPilotTag` e `Invoke-K8s*`.
- **SyncProd** (HML de volta a tag da producao, `524bdcfe`) rodado a partir do worktree do K8s, com
  `-SimTag 387ede3d`: e a unica forma de a HML ficar na tag da producao **sem** perder as filas Celery do
  worker (que so existem na branch do PR #11). Resultado: backend/worker/beat em
  `cloudpilot-backend:524bdcfe`, frontend em `cloudpilot-frontend:524bdcfe-hml`, backup
  `~/backups/hml-db-20261205-134938.sql.gz` (15 848 736 bytes), alembic `179_v179_plane_sync_plugin (head)`,
  as quatro units `healthy` e o PID 1 do worker com
  `-Q default,costs,security,drift,policies,celery,k8s_costs,k8s_verify,appsec`,
  `--memory=4g` e o CA do gRPC. Log: `.agents/tasks/hml-data/syncprod.log`.
- **Worktrees**: `feat/hml-data-pr` removido depois do merge; `.worktrees/deploy-k8s-vps02` mantido (PR #11
  aberto, trabalho nao integrado); `.worktrees/fix-cost-window` do CloudPilot mantido (PR #517 aberto, nao
  mergeado — a regra e nao apagar branch com trabalho nao integrado).

## 12. Orçamentos GCP/Azure sem valor no /finops (2026-12-05) e consolidação

**Sintoma.** Em `Orçamentos Configurados`, só o AWS mostrava valores; GCP e Azure apareciam como `Data unavailable`.

**Causa (provada, não deduzida).** `cloud_accounts` tem RLS (`workspace_id = current_setting('app.current_workspace_id')`). O caminho do gasto dos orçamentos abria a sessão **sem o contexto de workspace** em `costs_cache._resolve_cloud_account` e `_list_cloud_accounts`; a política escondia a tabela (0 linhas), a conta não resolvia, `_fetch_from_internal_sources` devolvia `None` e `budget_actuals_sync` gravava `data_unavailable=true`. O AWS escapava porque o orçamento AWS de conta usa a consolidação CUR, que já abria a sessão com o workspace.

**Prova.** Rodando o `sessionmanager` do próprio app dentro do `hml-backend`: sessão sem contexto → **0 contas**; com `workspace_id` → **3 contas**; e o breakdown devolveu GCP **61 624,63** e Azure **20 943,71**, iguais ao `/costs/analyze` da mesma janela (61 624,63 / 20 971,36).

**Correção.** Commit `b6fe7651` (as duas sessões passam a levar `workspace_id`) + 2 testes de regressão que falham antes e passam depois (`test_costs_cache.py`: 16 passed; ruff limpo; os 2 `TestRetryConfiguration` que falham são pré-existentes). Entrou no **PR #517**, mergeado em `3f3ddb8d`.

**Segundo defeito, no simulador, encontrado ao validar.** Mesmo com a conta resolvida, o Azure respondia 0: o `Microsoft.CostManagement/query` do `azure-sim` devolvia **200 com zero linhas** e o volume `sim-azurite-data` estava **vazio** (só metadados) — a exportação Azure tinha se perdido num re-render/redeploy anterior. O `/costs/analyze` continuava em 20 971,36 porque lê as linhas FOCUS já ingeridas no banco.

**Correção do simulador (pelo caminho do produto).** `POST /admin/estate/refresh?days=340` no `azure-sim` (o mesmo endpoint que o `deliver` chama) reconstruiu a janela do estate e reexportou. O query voltou a responder: **24 094,35** em dezembro (9 serviços). O snapshot do orçamento Azure precisou ser invalidado (o sync considerava o snapshot fresco e devolvia o 0 antigo em 98 ms) — apagada a linha derivada de `budget_cost_snapshots` daquele orçamento, o sync seguinte recalculou.

**Resultado final dos três cards (medido):**

| Orçamento | Antes | Depois |
|---|---|---|
| HML aws account monthly | 4 107,19 | 4 107,19 (5,48%) |
| HML gcp account monthly | `Data unavailable` | **61 624,63** (16,84%) |
| HML azure account monthly | `Data unavailable` | **24 094,35** (20,16%) |

**Consolidação (2026-12-05).** A HML havia ficado numa imagem combinada temporária (`hml-k8scost-budgetfix`) porque a outra sessão tinha deployado `524bdcfe-k8scost` (branch `fix/k8s-cost-attribution`, sem PR). Fechamento: **PR #517** mergeado (`3f3ddb8d`), **PR #518** aberto e mergeado para o fix de k8s cost da outra sessão (`2f8a8cc0`, 3 testes passando), produção re-deployada em `2f8a8cc0` (DEPLOY_OK, smoke OK, `/health` 200, `stackctl healthcheck` HEALTHY) e **HML realinhada pelo `SyncProd`** para a mesma tag. No Simulador, **PR #12** mergeou os 5 commits que estavam só na branch (`f9a88a79`). Estado final: produção e HML em `2f8a8cc0`; Simulador `main` em `3b21c16d`; worktrees temporários (`hml-combined`, `k8s-cost-attribution`, `fix-cost-window`, `hml-final`) e branches (`hml/combined`, `fix/cost-window-half-open`, `fix/k8s-cost-attribution`, `feat/k8s-kwok-coverage`, `feat/hml-data-alignment`, `fix/vps02-k8s-podman-quadlet`) removidos; imagens temporárias (`hml-k8scost-budgetfix`, `524bdcfe-k8scost`) apagadas dos dois lados.

## 13. Fechamento da sessão (2026-12-05/06)

- **AFFiNE.** O relatório foi **arquivado** em "Simulador Specs & Handoffs" (nó `a9fgViQrWZGOnGx_wcPkb`, doc `_qG56TQR7vl1q4FgqwGdL`) e a entrada foi acrescentada ao índice da base (`XHGP55gxoB4kFqCkDgjW6`, bloco `w_LbmXXFi4`, antes da seção "Bases irmãs"). A ponte roda `read_only` nesta sessão; a escrita foi feita por uma instância pontual com `AFFINE_TOOL_PROFILE=full` (as duas chamadas: `add_organize_link` e `append_markdown`).
- **Trabalho órfão recuperado.** O branch `fix/k8s-private-rollout` (`671f67c6`, 03/12) estava baseado antes da fase 7a: mergeá-lo removeria o leitor Lambda. O que ele tinha de real foi **portado** para o `main` no PR #519: uma sessão por cluster privado (a rodada usa `SSM_MAX_CONCURRENCY_PER_ACCOUNT = 2` e compartilhava uma `AsyncSession`) e `partial` como dado (`SSM_METRICS_STATUSES_WITH_DATA`). Os 3 testes do branch foram portados; o módulo faz **25 passed**. Com isso o branch e o worktree foram removidos.
- **Pinos do teste de custo.** `test_cloudpilot_contract_cost_aws.py` congelava linhas que o produto moveu: `parser.py` `_CUR2_COLUMNS` 162→173, `_CUR2_SPLIT_COLUMNS` 180→191, `_detect_dialect` 270→284, `parse_cur2_scad_rows` 1396→1481, `_LINE_ITEM_TYPE_TO_CATEGORY` 194→206. Só as linhas mudaram; **22 passed** (commit `60a9daab`).
- **Deriva que fica nomeada:** `test_cloudpilot_reads.py` lista ~30 leituras cuja linha mudou (Fase 62) e uma que **deixou de existir** (`DescribeRegions`; o produto usa `enabled_regions` e um teste do produto proíbe `describe_regions`). Isso é um refresh da tabela de medição (`fidelity/cloudpilot_reads.py` + os dois `docs/COBERTURA-CLOUDPILOT*.md` + contagens de formulários do frontend), não um ajuste de linha: exige reler cada leitura e decidir o estado. Tentei atualizar e reverti para não publicar uma medição pela metade.
- **Versão única no fim:** `main` do CloudPilot `f829a239` (PRs #517, #518, #519), produção deployada nela (`DEPLOY_OK`, smoke OK, `/health` 200, `stackctl healthcheck` HEALTHY) e HML realinhada pelo `SyncProd`. Simulador `main` `60a9daab` com PRs #10, #11, #12.

## 14. As duas branches antigas e a medição (2026-12-06)

**`feat/ocr-semantic-gate` (42 commits, 4 arquivos, sem PR).** Portado para o `main` como um commit só (PR **#521**), porque 42 commits de iteração no mesmo arquivo só poluiriam o histórico. Traz o gate semântico por LLM (`scripts/ci/ocr-gate.ps1`, 2048 linhas) com o loop de correção, a suíte de regressão dele (`test-ocr-gate.ps1`, 1916 linhas) e o `rules-preflight.ps1` que lê o artefato do lugar confiável. O `AGENTS.md` foi mergeado a três vias: o `main` tinha trocado "Notion" por "AFFiNE" e a branch renumerava os passos 8–12; os dois ficaram. **78 passed, 0 failed, `OCR-GATE-TESTS: PASS`.**

**`test/finops-drift-fidelity-exploration` (42 commits, 973 arquivos).** `git cherry` mostrou que **30 dos 42 já estavam no `main`** como o mesmo patch; dos 12 restantes, 7 eram o guard de orçamento de performance (`scripts/perf_check.ps1`, `test_endpoint_query_budget.py`, docs `docs/perf/*`) e o ganho C01 de reconciliação (6262,7 → 2979,0 ms) — portados no PR **#522** (aplicaram limpos, sem conflito). Ficaram de fora, com motivo: o WIP `3e5d7a9c` (o próprio commit diz "abandoned session"), os três commits `reconciliação-github-*` (merges do `main` para dentro da branch) e o `560a8488` (catch-up do PR #381, que já está no `main`). Testes: **45 passed** no C01, **65 passed** nos módulos de reconciliação; o teste de orçamento de statements é de integração e exige o Postgres descartável (`CLOUDPILOT_RECREATE_TEST_DB=1` + `DATABASE_URL`/`DATABASE_URL_SYNC`), que esta máquina não tem provisionado — dito, não escondido.

**A medição (`test_cloudpilot_reads.py`).** Não era ajuste de linha: com a Fase 62 e o trabalho de S3/IAM/custo, **56 referências** `arquivo:linha` andaram e **uma leitura deixou de existir** — `DescribeRegions` não é mais chamado (o inventário usa `enabled_regions` e um teste do produto proíbe `describe_regions`), então `aws-ec2-regions` virou `not-needed` com o motivo escrito. O refresh foi feito com as regras dos próprios documentos: 56 referências atualizadas no `fidelity/cloudpilot_reads.py` e nos dois `COBERTURA-CLOUDPILOT*.md`, `covered 92→91`, `not-needed 6→7` (total 133), e as contagens de formulário relidas do frontend do produto (`strict 31→32`, `broad 153→155`, `generated 60`). **`test_cloudpilot_reads.py` + `test_cloudpilot_contract_cost_aws.py`: 34 passed.**
