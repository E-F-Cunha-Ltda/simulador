# HML data and version alignment - notes (append-only)

- 2026-12-03: branch feat/hml-data-alignment created from ac807a02 (head ac807a02). No worktree.
- Baseline: health-before.txt. vps-01 HEALTHY, /health 200. vps-02 MemAvailable 12274380 kB (~11986 MiB).
- Tunnel 3020/8020 already listening on localhost.
- Pre-existing uncommitted changes carried over: README.md, docs/README.md, docs/GETTING_STARTED.md, stray file starting with backtick-0.

## 2026-12-03 work item 1: version alignment with production (f8ac5a1c)
### vps-02 after SyncProd (podman ps hml-*, frontend bake check, MemAvailable, backups, alembic)
hml-redis docker.io/library/redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe Up 5 hours (healthy)
hml-postgres docker.io/pgvector/pgvector@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd Up 5 hours (healthy)
hml-infisical docker.io/infisical/infisical@sha256:cb1791b1f283664b938e5cc6fb91dc5b4b6a2b986c76b514d66a4043aa915a37 Up 4 hours (healthy)
hml-backend ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c Up 7 minutes (healthy)
hml-worker ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c Up 5 minutes (healthy)
hml-beat ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c Up 5 minutes (healthy)
hml-frontend ghcr.io/efcunha/cloudpilot-frontend:f8ac5a1c-hml Up 4 minutes (healthy)

/usr/share/nginx/html/assets/chat-D-lD5FMB.js
/usr/share/nginx/html/assets/index-CgmzRlTO.js
0
13502 MiB MemAvailable
-rw------- 1 deploy deploy    704 Dec  3 11:14 hml-db-20261203-111423.sql.gz
-rw------- 1 deploy deploy    707 Dec  3 11:33 hml-db-20261203-113309.sql.gz
-rw------- 1 deploy deploy    723 Dec  3 11:41 hml-db-20261203-114144.sql.gz
-rw------- 1 deploy deploy  65838 Dec  3 12:43 hml-db-20261203-124341.sql.gz
-rw------- 1 deploy deploy  66424 Dec  3 13:01 hml-db-20261203-130100.sql.gz
-rw------- 1 deploy deploy 433920 Dec  3 16:03 hml-db-20261203-160259.sql.gz
179_v179_plane_sync_plugin (head)
### vps-01 production (read-only: podman ps + stackctl healthcheck)
backend ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c Up 2 hours (healthy)
celery-worker ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c Up 2 hours
celery-beat ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c Up 2 hours
frontend ghcr.io/efcunha/cloudpilot-frontend:f8ac5a1c Up 2 hours (unhealthy)
[2026-12-03T19:11:05Z] [healthcheck] summary: ok=27 warn=0 fail=0 skip=2
[2026-12-03T19:11:05Z] [healthcheck] result: HEALTHY
### cloudpilot-deploy worktree list after the run
D:/Projetos/cloudpilot-deploy                              bf92889c [main]
D:/Projetos/cloudpilot-deploy/.worktrees/fase-7b-lambda-ui bf92889c [feat/k8s-lambda-reader-ui]
D:/Projetos/cloudpilot-deploy/.worktrees/fase6-fix         671f67c6 [fix/k8s-private-rollout]

### SyncProd usage and result
- `pwsh -File deploy\vps02\scripts\deploy.ps1 -Action SyncProd` (run 1, exit 0): prod tag f8ac5a1c read from vps-01; HML before: backend/worker/beat a3ea27b0, frontend a3ea27b0-hml; MemAvailable 11909 MiB at start, 15269 / 14074 MiB during the restart steps (floor 6144).
- Frontend built from a clean detached worktree of f8ac5a1c (npm ci + npm run build in packages/ui, then docker build with VITE_API_URL=http://localhost:8020): image ghcr.io/efcunha/cloudpilot-frontend:f8ac5a1c-hml, `localhost:8020` baked into 2 assets, 0 files with api.cloudpilot.app.br. No opendesign_sync (it modifies tracked files, so the drift check would refuse it).
- Pre-migration backup: /home/deploy/backups/hml-db-20261203-160259.sql.gz (433920 bytes, mode 600).
- alembic: `179_v179_plane_sync_plugin (head)` for both `current` and `heads`.
- Run 2 (`SyncProd`, exit 0): "HML already runs f8ac5a1c; nothing to do (no backup, no restart)".
- Deployed hml-* unit files compared with the repo copies before the run: 0 differing lines for all five.
- Observations (not touched): production `frontend` shows "unhealthy" in podman ps while `stackctl healthcheck` says HEALTHY (ok=27 warn=0 fail=0). cloudpilot-deploy `main` moved 38926b50 -> bf92889c and a worktree `fase-7b-lambda-ui` appeared during the run: someone else's work, not mine. The temporary worktree hml-f8ac5a1c is gone (`git worktree list` above).
## Item 2 — GCP/Azure costs not showing (2026-12-03)
- Rows are in focus_cost_records with the right workspace/account/source: GCP 1110 (source gcp, all at 2026-12-03 12:00 UTC), Azure 475 (00:00), AWS 2970 (cur). HML account config, promotion and workspace flags are fine.
- /costs/analyze with force refresh: azure end=today 9012.46 (OK; earlier miss was a stale cache); gcp end=today 0/no_cur_data, gcp end=tomorrow 13447.18.
- Root cause: CloudPilot readers compare charge_period_start (timestamptz) <= end_date at 00:00 (cost_insights.py 676/1032/1636/1850, cur_cost_reader.py precise_window). Rows of the last day starting after 00:00 are dropped; GCP rows start at 12:00 (simulator _MIDDAY), and real GCP data is hourly.
- Proposed CloudPilot fix: half-open window charge_period_start < end_date + 1 day. Awaiting user decision; no code changed. Details: root-cause.md.
- 2026-12-03 decision: user approved the CloudPilot fix. Branch fix/cost-window-half-open (from f8ac5a1c), commit 428929a1, worktree .worktrees/fix-cost-window, not pushed. New test module fails 6/8 before and passes 8/8 after.
- HML now runs AHEAD of production: backend/worker/beat/migrate on cloudpilot-backend:f8ac5a1c-costfix-hml (backup hml-db-20261203-173815.sql.gz); frontend f8ac5a1c-hml. deploy.ps1 -Action SyncProd returns HML to the prod tag. README updated (Simulador a5444dcf).
- After: /costs/analyze gcp end=today 13447.18 (was no_cur_data); azure 9012.46 and aws 7972.21 unchanged. /costs/unified by_provider includes gcp 13447.18. Open: /costs/unified AWS slice 2656.54 vs analyze 7972.21 (not window-related).
## Item 3 — history backfill (2026-12-03/04)
- Window: 2026-08-01 .. 2026-12-02 generated and delivered by the backfill (124 days); 2026-12-03 was already delivered by the daily timer. Ledger `_state/delivered.txt` now lists 125 distinct days, 0 missing in 2026-08-01..2026-12-03.
- Script: `deploy/vps02/scripts/backfill.ps1` (transient `systemd-run --user` unit with the generator image `simulador-generator:df5e39fb`) + `deploy/vps02/bin/backfill-days.sh`: per day `schedule tick --date D --force` then `deliver --day D`, ledger line only on success, abort below MemAvailable 6 GiB. Same entry points as `generate-day.sh`.
- Runs: main 2026-08-01..2026-10-04 (two invocations; the first stopped at 2026-08-24 with `gcp: TimeoutError: timed out` after 5179 s, resumed after raising sim-bq at runtime), b 2026-11-01..2026-12-02 (8073 s), c 2026-10-15..2026-10-31 (4832 s), d 2026-10-05..2026-10-14 (2040 s), in parallel with their own `SUBDIR` scratch roots. Wall clock 17:47 -> 22:27 (-03), about 4 h 40 min. Per day: generation 105-272 s, delivery 49-104 s (slower than the 31 s local figure because the VPS CPU is shared and up to three runs ran at once).
- Defect found and fixed: the CUR objects of a month are month-to-date and the last writer wins. Run order left October as of 2026-10-04 and December as of 2026-12-02 in s3mock (CloudPilot then saw 4 October days). Fixed by re-delivering 2026-10-31 and 2026-12-03 with `-Targets aws -Redeliver` (deterministic regeneration of 10-31 in a scratch dir; S3 keys overwrite). The script now documents that parallel runs must not share a month and removes scratch day dirs after delivery.
- Disk (root fs): 32 G used before (17:47), peak 75 G with the scratch roots, 50 G after removing them (18 %). Volumes now: sim-out 13 G (30 retained day dirs 2026-09-05..2026-10-04 + 2026-12-03; a day dir is month-to-date, 216 MB on day 4 to 681 MB on day 30), sim-bq-data 8.9 G (was 104 M), sim-s3-data 610 M (was 1.1 M), hml-pg-data 717 M, azurite 20 K, overlay 18 G.
- MemAvailable low point 9 015 840 kB (8.6 GiB) during the runs; 8 461 624 kB during the GCP ingestion attempts. sim-aws stayed at 75-77 % of its 1.2 GB limit; no raise.
- sim-bq: hit `MemoryHigh=1700M` (1.78 GB of 2 GB) at 2026-08-24 and delivery timed out. Raised at runtime only (`systemctl --user set-property --runtime MemoryHigh=3400M`, `podman update --memory 4g`): above the design figure (640 MB) and the unit file (2 g); reverts on the next restart of sim-bq. Not written to the unit.
- Retention: `retention_days=30` prunes generated day directories in sim-out relative to the target day of each tick. The backfill ticks with `--date D`, so the ledger kept the 30 days up to 2026-10-04 plus 2026-12-03; the next daily tick (target 2026-12-04) prunes every day dir before 2026-11-05. Retention never touches s3mock, Azurite, the BigQuery emulator or azure-sim: all 125 delivered days stay in the stores (nothing was deleted there).
- HML env (backup `hml-app.env.bak-backfill-*`): `CUR_INGEST_LOOKBACK_PERIODS=5`, `GCP_FOCUS_INGEST_LOOKBACK_PERIODS=5`, `AZURE_FOCUS_INGEST_LOOKBACK_PERIODS=125`, `AZURE_FOCUS_INGEST_MAX_BACKFILL_DAYS=130`; hml-backend/worker/beat restarted.
- `/certs` in hml-worker/backend was `drwx------ root` and the worker (uid 1000) could not read the CA bundle: GCP and Azure ingestions at 21:42 failed with "Could not find a suitable TLS CA certificate bundle". `chmod 755 ~/.config/cloudpilot-hml/ca` on vps-02 fixed it.
- Ingestion through `POST /api/v1/cost-ingestion/accounts/{id}/ingest`, rows in `focus_cost_records` of the HML workspace afterwards:
  - AWS (cur): **123 750 rows, 125 days 2026-08-01..2026-12-03**, 310 946.27 USD (990 rows/day), 5 billing periods; first run 163 s (96 030 promoted).
  - Azure: 2 475 rows: 2 000 in 2026-08-02..2026-08-10 (window_start 2026-08-02, `fresh`) + the 475 of 2026-12-02..03. Only the first page is read: known CloudPilot bug `azure_ingestion/reader.py::_next_link` (top-level `nextLink` instead of `properties.nextLink`, phase D report).
  - GCP: **not ingested** for the window (still 1 110 rows of 2026-12-03). The reader query against bqemulator with 125 days loaded returned 504 at the 300 s proxy timeout; with `proxy_read_timeout 1800s` on sim-front (repo `deploy/synthetic-clouds/tls-front/nginx.conf`, reloaded on vps-02) the BigQuery client's `jobs.insert` calls time out client-side every 300 s (nginx 499) and sim-bq sits at 3.56 GB of its 4 GB runtime limit. Blocked; decision needed.

## 2026-12-04 (night) - resume: concurrency gate, worker, GCP re-delivery, Azure fix, scans
- Concurrency gate: the user confirmed the Kubernetes/Karpenter KWOK task had finished and that this is the only session. Its worktree `.worktrees/deploy-k8s-vps02` (`fix/vps02-k8s-podman-quadlet`, 3 commits not merged) and its 2 uncommitted files were left untouched. `git status -sb` of the main checkout before this session: `README.md`, `docs/README.md`, `?? docs/GETTING_STARTED.md`; the stray `` `0`].[name.value `` no longer exists on disk (nothing to delete).
### 1. `hml-worker` unhealthy - cause and fix
- Cause measured: two **duplicate** `app.tasks.gcp_ingestion_sync.sync_gcp_focus_for_account` tasks (sent at 21:18 and 21:19 by the previous session) were both running in the two pool workers, each holding a 47 MB BigQuery page (nginx: `GET .../queries/... 200 46993903`), stuck `idle in transaction` for 20+ min. Container at 2.72 GB of its 3 GiB cap, `memory.pressure full avg10=13.56`, `memory.high=max` (the cgroup memory controller is not delegated - MemoryHigh is inert). `podman exec hml-worker true` timed out (rc 124) while `podman exec` into `hml-backend`/`hml-beat` returned 0: the exec-based healthcheck (`grep -aq celery /proc/1/cmdline`) failed with exit 125 and the unit went unhealthy while the worker was still consuming tasks.
- Fix (HML, commit `c0705e52`): `deploy/vps02/quadlet/hml-worker.container` `--memory=4g`, `MemoryHigh=3400M`, with the cause written in the file. Re-rendered with `deploy.ps1 -Action Units -SimTag 387ede3d -CpTag f8ac5a1c-costfix-azfix-hml` (the SimTag must be the running one, not the new HEAD, or the sim units would point at a tag that does not exist). Worker restarted: healthy, exec works, 623 MB / 4 GiB, MemAvailable 11.7 GiB.
### 2. GCP re-delivery (2026-11-01..2026-12-03) - verified
- BigQuery now holds 78 days / 51 420 rows in `gcp_billing_export_v1_ba_gcp_1` (and the same in `..._resource_v1_...`): the estate's built-in 2026-01-01..2026-02-14 (45 days, 14 110 rows) plus exactly **33 days 2026-11-01..2026-12-03** (37 310 rows, 1 110-1 138/day). No gap in the window.
- HML ingestion, one task only (`6ff59018`, `podman exec hml-worker` -> `send_task`): **207 s**, `rows_acquired=37 310`, `records_processed=36 636`, `records_failed=0`, `duplicate_natural_keys=674`, `records_replaced=20 477`. `focus_cost_records` for GCP: **33 distinct days, 36 636 rows, 2026-11-01..2026-12-03**. The 674 duplicates are the idempotency proof: the reader re-read the whole window and the writer kept only what was missing. The previous run took >35 min and never finished because both copies were competing for 3 GiB.
### 3. Idempotency of the BigQuery store (restart once)
- `systemctl --user restart sim-bq` (cascade: `sim-gcp-provision` reload, `sim-gcp`, `sim-front`, `hml-backend`; `hml-worker`/`hml-beat` stop). The provisioner logged `keep: ... already holds 51420 rows` for standard and resource and `provisioning complete`. Counts before/after the restart, every table identical: assets 111, cud 3, findings 322, focus 0, pricing 340, resource 51 420, standard 51 420 (`tmp/bq-idempotency.txt`).
- Note: a transient `systemd-run` unit polling `systemctl --user is-active sim-gcp-provision` never leaves `active` because the oneshot has `RemainAfterExit` - poll `ActiveState`/`SubState` (`active (exited)`) instead.
### 4. Azure fix on HML (step 2)
- Image `ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c-costfix-azfix-hml` (created 2026-12-04 22:40 UTC) built from worktree `fix-cost-window` = `d2fa0612` (both commits). Verified **inside the running image**: `end_excl` present in `cost_insights.py` (10 occurrences, reads at 680/1039/1541/1648) and the `properties.nextLink` branch at `azure_ingestion/reader.py:514`.
- Pre-migration backup `~/backups/hml-db-20261204-195523.sql.gz` (11 217 310 bytes, mode 600), alembic `179_v179_plane_sync_plugin (head)`, four units on the new tag.
- Azure re-ingestion over the window: `rows_acquired=29 626`, `records_processed=29 626`, `records_failed=0`, `window_start=2026-08-02` (`fresh`), `truncated=false` (292 s). `focus_cost_records` Azure: **2 475 -> 29 627 rows, 125 distinct days 2026-08-02..2026-12-04** (was 2 days: the `nextLink` chain stopped at page 2).
### 5. Scans (step 3) - product endpoints, no row written by hand
- Security `POST /security/scan`: Azure complete (52 findings: 2 NSG CRITICAL + 50 Defender MEDIUM). GCP failed TLS first (`Handshake failed ... CERTIFICATE_VERIFY_FAILED` - gRPC does not read `REQUESTS_CA_BUNDLE`); fixed on the HML side with `GRPC_DEFAULT_SSL_ROOTS_FILE_PATH=/certs/ca-bundle.pem` in `hml-backend/worker/beat` (commit `b99b41aa`), and the retry completed: `gcp_security_scan_complete coverage_percent=100 outcomes={'scc': 'evaluated', 'firewall': 'evaluated'} total_findings=68`. Findings now GCP 67 (SCC 65 + firewall 2) + Azure 52.
- Drift `POST /drift/scan`: discovery (`GET /drift/discover-stacks?cloud_account_id=...`) returned 3 CloudFormation stacks from aws-sim; registered through `POST /drift/stacks` (the product's own path, no SQL) and the scan completed in 10 s: **240 drifted** (78/75/87), 0 unmanaged, 0 missing, coverage 79.3/80.1/76.9%.
- Compliance `POST /compliance/check/{framework}`: CIS_AWS_1.5 score 77.8 (7/9, fails 4.1/4.2), SOC2 100.0 (7/7), PCI_DSS_4.0 71.4 (5/7, fails 1.3.1/6.4.1). The failing controls point at **Azure NSGs while reporting `provider: aws`** - the legacy checker matches by finding category only (`compliance_operational.py::check_compliance_legacy`), so a GCP firewall finding would also satisfy an "AWS" control. Recorded for the gate classification.
### 6. Cost after the full history (30-day window 2026-11-04..2026-12-03, `POST /costs/analyze`)
- AWS 75 073.80 · Azure 119 187.47 · GCP 379 243.01 (all `data_available=true`). The earlier 7 972.21 / 9 012.46 / 13 447.18 were 3, 2 and 1 day of data respectively - the per-day rates match once the window is full.

## 2026-12-05 - PR, deploy de producao, gate de producao e SyncProd
- PR efcunha/cloudpilot#517 aberto (branch rebaseada em origin/main 2c2e4258; 65 testes dos modulos afetados depois do rebase).
- Deploy de producao com `deploy-vps.ps1 -Action all -SkipCip`: a 1a tentativa falhou antes do push porque
  `packages/ui/node_modules`/`dist` nao existiam no worktree do CloudPilot (o Dockerfile os COPYa); rodei
  `npm ci && npm run build` em `packages/ui` e a 2a tentativa passou: DEPLOY_OK, smoke OK, /health 200,
  `stackctl healthcheck` HEALTHY (ok=27 warn=0 fail=0), backend/frontend em `524bdcfe` com `end_excl` (10x) e
  `properties.nextLink` dentro da imagem.
- Gate de producao: FAIL (api-data 27/38, nav 5/8) **por ausencia de dado**, nao pelo deploy: o workspace
  `CloudPilot` (default do login) tem 0 contas; `[SYNTH] synthetic-local` tem 3 e `__multicloud_test__` tem 6,
  e as duas respondem `no_cur_data` para a janela; o proprio gate reporta "CUR habilitado mas nenhum dado
  ingerido ainda". Merge do #517 **nao feito**; decisao do usuario: manter 524bdcfe, sem rollback.
- SyncProd (a partir do worktree do K8s, `-SimTag 387ede3d`) devolveu a HML a `524bdcfe`
  (frontend `524bdcfe-hml`), backup `hml-db-20261205-134938.sql.gz` (15 848 736 bytes), 4 units healthy e o
  worker com todas as filas (`...k8s_costs,k8s_verify,appsec`), `--memory=4g` e o CA do gRPC.
- Simulador: PR #10 (HML/dados) mergeado -> `main`; PR #11 (`feat/k8s-kwok-coverage`, 37 commits) aberto com o
  trabalho de Kubernetes. Worktree `.worktrees/hml-data-pr` removido; os dois worktrees com PR aberto ficam.
- Relatorio final publicado no AFFiNE (doc `_qG56TQR7vl1q4FgqwGdL`), mas **sem pasta**: a ponte MCP desta sessao
  esta em perfil `read_only` (sem `add_organize_link`), entao o link em "Simulador Specs & Handoffs" e o item no
  indice ficam pendentes.

## 2026-12-05 (noite) - orcamentos GCP/Azure sem valores no /finops
- Causa (provada): RLS em cloud_accounts + sessao sem contexto de workspace em
  `costs_cache._resolve_cloud_account` / `_list_cloud_accounts` (CloudPilot). Sem GUC a politica
  esconde a tabela -> 0 contas -> `_fetch_from_internal_sources` devolve None -> `costs_cache_no_data`
  -> `budget_actuals_sync` grava `data_unavailable`. AWS escapava por usar a consolidacao CUR.
- Prova no container: `sessionmanager.session()` 0 contas; `session(workspace_id=...)` 3 contas; e o
  breakdown devolveu GCP 61 624,63 e Azure 20 943,71 (identico ao /costs/analyze da mesma janela).
- Correcao: commit `b6fe7651` (+2 testes de regressao) na branch `fix/cost-window-half-open`, ja no PR #517.
- HML: a outra sessao deixou `524bdcfe-k8scost` (branch `fix/k8s-cost-attribution`, commit d52d078f).
  Montei a imagem combinada `hml-k8scost-budgetfix` (d52d078f + b6fe7651), backup
  `hml-db-20261205-220951.sql.gz`, 4 units healthy. Sync: `budgets_synced=3, budgets_failed=0`.
- Resultado: AWS 4 107,19 | GCP **61 624,63** (antes `dataUnavailable`) | Azure 0.
- Azure = 0 NAO e o bug do RLS: o volume `sim-azurite-data` esta vazio (3 arquivos de metadados,
  `__blobstorage__` sem blobs) - a exportacao Azure que alimenta o CostManagement foi perdida no
  re-render/deploy da outra sessao. `/costs/analyze` continua em 20 971,36 porque le as linhas FOCUS
  ja ingeridas no banco. Para o card da Azure voltar: reentregar a exportacao Azure no simulador.

## 2026-12-06 — 7 meses de dados diários para a HML

Medido antes de agir: a HML já tinha 127 dias entregues (2026-08-01..2026-12-05) e ocus_cost_records
com 164 194 linhas em 2026-08..2026-12 (GCP só em 11-12, por GCP_FOCUS_INGEST_LOOKBACK_PERIODS=2).
Faltavam 2026-05-01..2026-07-31 (92 dias).

Feito:
* janelas de ingestão ampliadas no hml-app.env (backup hml-app.env.bak-7m-*): CUR_INGEST_LOOKBACK_PERIODS=8,
  GCP_FOCUS_INGEST_LOOKBACK_PERIODS=8, AZURE_FOCUS_INGEST_LOOKBACK_PERIODS=220,
  AZURE_FOCUS_INGEST_MAX_BACKFILL_DAYS=230;
* deploy/vps02/scripts/backfill.ps1 corrigido: entregava a AWS no s3mock:9090, que o CloudPilot **não lê**;
  agora ws-sim:8086 (o mesmo do sim-generate), com -AwsEndpoint;
* Azure: a ingestão com 220 dias preencheu **2026-05..2026-12** (7 110-7 347 linhas/mês) — o custo da Azure vem
  do estate, não dos dias entregues;
* AWS: CUR_INGEST_LOOKBACK_PERIODS=8 reescreveu 2026-08..2026-12 (28-30 mil linhas/mês) e maio cresce a cada
  dia entregue (9 930 linhas com 12 dias);
* backfill sequencial sim-backfill-7m2 (vps-02) rodando maio→julho, ~2,5-3 min/dia.

Medido (armadilhas):
* três backfills em paralelo derrubam o BigQuery emulator (RemoteDisconnected) — serializado;
* a ingestão GCP rodada **dentro do hml-backend** estoura o limite de 1,5 GB e derruba o container (o worker
  foi junto); ela tem de rodar no hml-worker (4 GB) ou pela fila costs.

## 2026-12-06 (continuação) — 7 meses: o que fechou e as três causas medidas

**Fechado**
* backfill de 2026-05-01..2026-07-31 concluído: **220 dias únicos** no ledger (2026-05-01..2026-12-06), sem buraco.
* ocus_cost_records: 164 194 -> **357 190** linhas.
* **AWS**: 2026-05..2026-12 completo (30/29/31/31/30/31/30/6 dias distintos).
* **Azure**: 2026-05..2026-12 completo (31/30/31/31/30/31/30/6).
* **GCP**: 2026-09..2026-12 (22/21/30/5 dias) — em andamento pela escada de lookback.

**Três causas medidas (e corrigidas)**
1. sim-bq rodava com MemoryHigh=3400M e o volume de 7 meses em 11 GB levou o processo a 3,56 GB — **acima** do teto, o kernel reclamava página continuamente e o emulador parava (um SELECT 1 levava > 60 s). Subiu para --memory=12g/MemoryHigh=10G (o job de query de 8 meses morria com 500 por OOM em 6 GB).
2. sim-gcp tinha --memory=400m/MemoryHigh=340M; com o proxy de BigQuery ele chegou a 359 MB e o **stub OAuth passou a responder 504** (gcp_focus_ingest_skipped_unavailable ... 504 ... oauth2). Subiu para --memory=1g/MemoryHigh=900M.
3. in/backfill.sh chamava 	ick --date **sem --force**: quando o ledger de estado já conhecia o dia, o tick respondia "nada a gerar", o diretório do dia não existia e a entrega falhava com FileNotFoundError: no render directory. O in/backfill-final.sh (novo) usa --force, 3 tentativas de entrega e **não** monta o volume com :U (o chown recursivo quebrava quando outro run apagava um dia).

**Leitura do GCP**: o produto lê os últimos N meses de fatura em UMA consulta; N=8 não termina no emulador, N=3..5 terminam em ~5-10 min. A ingestão foi feita em escada (3,4,5,6,7,8), idempotente. Ficam buracos históricos de GCP (2026-08 ausente, 09 com 22 dias) porque a entrega de ago-dez de uma sessão anterior deixou dias sem linhas no BigQuery — fechar exige **re-entrega** desses 127 dias (REDELIVER=1 com regeneração) e nova passada da escada.

## 2026-12-07 00:20 — GCP fechado: 3 nuvens x 8 meses, todos os dias

Medido em ocus_cost_records (512 361 linhas, 164 194 no inicio da tarefa):

| nuvem | 2026-05 | 06 | 07 | 08 | 09 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|
| azure | 31 | 30 | 31 | 31 | 30 | 31 | 30 | 6 |
| cur (AWS) | 31 | 30 | 31 | 31 | 30 | 31 | 30 | 6 |
| gcp | 31 | 30 | 31 | 31 | 30 | 31 | 30 | 5 |

Números por mes (linhas): azure 7 347/7 110/...; cur ~29-31 mil; gcp ~33-34 mil.

**Como o GCP fechou**: o BigQuery tinha buracos da entrega de ago-dez de uma sessao anterior (ago com 0 dias,
jun 22, jul 13, set 22, out 21). Medi os dias faltantes por consulta (invoice.month + DATE(usage_start_time)),
re-entreguei **75 dias** com 	ick --force + deliver --targets gcp em 3 unidades paralelas, e fechei os ultimos
7 um a um. Depois, a ingestao GCP rodou com **24 GB no worker** (a de 10 GB morria no meio da promocao de 246 294
linhas): udgets_synced=3, ecords_processed=246294.

**Causas medidas nesta rodada**: (1) sim-bq acima do MemoryHigh (3,56 GB de 3,4 GB) travava o emulador;
(2) sim-gcp com 400m/340M dava 504 no OAuth; (3) ackfill.sh sem --force nao regenerava o dia; (4) a
promocao do GCP nao cabia em 10 GB; (5) **o host reiniciou sozinho as 21:25** (uptime novo, /tmp limpo) e a HML
ficou com as units presas em ctivating porque os health checks do podman nao dispararam — rodar
podman healthcheck run <c> a mao destravou; o hml-migrate estava na tag 877730dd (removida) enquanto
backend/worker ja usavam 877730dd-k8sbf (deploy da outra sessao) — alinhei o migrate para -k8sbf.

**Pendencia unica**: o card do orcamento Azure marca 0. O sync roda (udget_sync_completed success=True,
udgets_synced=3) mas a leitura per-budget via Cost Management devolve 0 para dezembro; o estate responde
"window covers today (max 2026-12-07)". As linhas da Azure estao no banco (1 426 em dezembro, ~7 100/mes em mai-nov),
entao o buraco e o leitor do produto (Cost Management), nao o dado.

## 2026-12-07 08:10 — pendencia do card Azure fechada

Os tres cards, medidos pela API: AWS **4 747,47** (6,33%), GCP **61 624,63** (16,84%), Azure **28 056,69** (23,48%).

O card Azure estava 0 porque o snapshot era de **antes** do refresh do estate (o sync rodou as 23:49, o refresh as 23:55),
e o GCP caiu para 0 depois porque o BigQuery emulator parou de responder (consulta de dezembro > 120 s) e a leitura
per-budget devolveu 0. Remedy aplicado: systemctl --user restart sim-bq + podman healthcheck run nos containers
presos + send_task do sync_workspace_budget_actuals; os tres valores apareceram no mesmo ciclo.

Para nao repetir, entrou deploy/vps02/bin/bq-watchdog.sh + deploy/vps02/systemd/sim-bq-watchdog.{service,timer}
(instalados e habilitados na vps-02): probe SELECT 1 a cada 5 min e, apos 2 falhas, podman restart sim-bq
(sem cascata). O README da vps02 ganhou as duas armadilhas medidas (emulador degradando com meses de dados; units
presas em ctivating depois de reboot, destravadas com podman healthcheck run).
