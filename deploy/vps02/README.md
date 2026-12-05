# deploy/vps02: simulator + HML CloudPilot on cloudpilot-vps-02

Rootless Quadlet units for the user `deploy` on vps-02 (`85.208.156.93`, podman 6.1.4, no
`stackctl`, no docker). Design and decisions: `.agents/tasks/simulador-vps02/design.md`.
Decisions in force: browser access by SSH tunnel only (1b), production backend tag
(`f8ac5a1c` since 2026-12-03, kept equal to vps-01 by `deploy.ps1 -Action SyncProd`; **since 2026-12-03 17:38 BRT the
backend runs AHEAD of production** with `f8ac5a1c-costfix-azfix-hml`, see "HML ahead of production" below) with a dedicated `-hml` frontend (2a), secrets generated on the host (3a), everything
versioned here (4a), daily timer 12:00 BRT (5a), memory limits on every unit (6a), empty database
seeded by script (7a).

**Phase B (this directory) writes nothing on any VPS.** Everything marked PHASE C needs the
second explicit approval.

## Layout

| Path | What |
|---|---|
| `quadlet/` | `hml.network` (`cloudpilot-hml`, 10.90.0.0/24), 8 volumes, 19 containers (`sim-*`, `hml-*`). Placeholders `__SIM_TAG__` / `__CP_TAG__` are rendered by `scripts/deploy.ps1`. |
| `systemd/sim-generate.timer` | Plain user timer (Quadlet does not process timers): 12:00 America/Sao_Paulo, `Persistent=true`. Installed, **not enabled** until one run is measured. |
| `bin/` | Mounted read-only into containers: `render.sh`, `generate-day.sh`, `estate_refresh.py`. Run on the host/in a one-shot: `init-env.sh`, `build_ca_bundle.py`, `seed_hml_accounts.py`. Local: `check_context_keys.py`. |
| `postgres-init/` | First-start roles/databases of `hml-postgres` (passwords from env, never in the file). |
| `Containerfile.generator` | Single image for render, tick and deliver. |
| `scripts/` | `gen-tls`, `build-push`, `build-frontend-hml`, `deploy`, `seed-hml-accounts`, `seed-hml-config`, `rollback`. |

## Guarantees and how they are checked

* **No port of the simulator is published.** Only `hml-backend` (`127.0.0.1:8020`) and
  `hml-frontend` (`127.0.0.1:3020`) publish, on loopback, for the SSH tunnel. No ufw, Traefik or
  DNS change.
* **A memory limit on every unit** (`--memory` as the hard cap, `[Service] MemoryHigh=` at about 85 % as the throttle, `--oom-score-adj=500`; `--memory-reservation` is not used because it is only a protection floor),
  so with no swap the kernel kills HML before Plane or AFFiNE. Sum of ceilings is larger than RAM
  by design; `deploy.ps1 -Action Up` aborts when `MemAvailable` < 6 GiB after each step.
* **No private key in any image.** `.dockerignore` (root, `emulators/k8s-sim`, and the podman
  `Containerfile.dockerignore`) excludes `**/tls`, `*.key`, `*.pem`, `*.p12`, `*.pfx`. The check
  runs three times: `bin/check_context_keys.py` before each build, a scan of the built image in
  `build-push.ps1`, and `tools/synthetic_clouds/tests/test_vps02_no_private_key_in_context.py`.
  Certificates are mounted at run time from `~/.config/cloudpilot-hml/tls`; the HML CA key
  (`ca.key`) stays on Windows under `%LOCALAPPDATA%\simulador-vps02\tls`.
* **No `docker cp` fixtures.** `sim-render` runs the generator straight into the `sim-render`
  volume; `sim-gcp`, `sim-gcp-provision` and `sim-aws` mount it read-only.
  `tools/synthetic_clouds/tests/test_vps02_units.py` enforces all of the above.

## Phase B verification (done, local only)

`docker build` of the five images with `build-push.ps1 -AllowDirty` (no push) and a scan of each
built image for key files and PEM armour: clean. The generator image, as a non-root user with a
volume mounted at `out/daily`: `schedule tick` produced day 2026-12-03 in 31 s, 12,157 artefacts,
198 MB (medium profile, no delivery). `render.sh` with the small profile filled the volume with
`gcp_bigquery_topology`, `gcp_rest_fixtures`, `aws_focus`. Not measured (needs the VPS): peak RSS,
azure-sim cold start there, delivery duration.

## PHASE C runbook

1. `scripts/gen-tls.ps1` (local). `scripts/build-push.ps1` and `scripts/build-frontend-hml.ps1`
   (local build from a clean tree; `-Push` to GHCR is optional).
2. `deploy.ps1 -Action Images`: `docker save | ssh | podman load` of the seven private images into
   the `deploy` store. No GHCR token is stored on vps-02 (Phase C decision, 2026-12-03); the
   units have no `Pull=`, so podman uses the loaded image.
3. `deploy.ps1 -Action Snapshot`, `Env`, `Certs`, `Units`, then `Up`. Check `-Action Status`, and
   on vps-01 `sudo stackctl healthcheck` = `HEALTHY` after every step.
4. **Infisical bootstrap (not automated, not verified here).** `hml-infisical` starts empty. Create
   the admin, project, machine identity (Universal Auth) and KMS key through its UI/API (see
   `docs/cofre/03-deployment-checklist-infisical.md` in the CloudPilot repo) and write
   `INFISICAL_CLIENT_ID`, `INFISICAL_CLIENT_SECRET`, `INFISICAL_PROJECT_ID`, `INFISICAL_KEY_ID`
   into `hml-app.env` on the host, then restart `hml-backend`, `hml-worker`, `hml-beat`.
5. Run `systemctl --user start sim-generate.service` once by hand; record duration, peak RSS
   (`podman stats`), bytes written, and `MemAvailable`. Only then
   `systemctl --user enable --now sim-generate.timer` and tune `COST_SYNC_CRON_HOUR` (UTC) in
   `hml-app.env`.
6. `scripts/seed-hml-accounts.ps1`, then "Verificar Conexão", a manual ingestion and the
   `/costs`, `/finops`, `/security` and k8s pages through the tunnel
   (`ssh -L 3020:127.0.0.1:3020 -L 8020:127.0.0.1:8020 admin@85.208.156.93`).

Rollback: `scripts/rollback.ps1 -Action Stop|Remove|Purge`. `Purge` also deletes `~/.config/cloudpilot-hml`, which holds the Infisical KMS key (not regenerable once data is encrypted), the CA bundle, certificates and all generated secrets; `~/backups` is kept.
Database: `deploy.ps1 -Action Up` runs `pg_dump` of `cloudpilot_hml` into `~/backups/hml-db-<ts>.sql.gz` (mode 600) before `hml-migrate`; `-Action Backup` takes one on demand. To undo a schema change: stop `hml-backend`/`hml-worker`/`hml-beat`, re-run `deploy.ps1 -Action Units` with the previous `-SimTag`/`-CpTag` (note them from `podman ps` before deploying; units do not record them), then `gunzip -c <dump> | podman exec -i hml-postgres sh -c 'psql -U "$POSTGRES_USER" -d cloudpilot_hml'` (the dump uses `--clean --if-exists`).

## Aligning HML with the production version (`deploy.ps1 -Action SyncProd`)
HML runs the same CloudPilot tag as vps-01 (decision of 2026-12-03). One command does it, and it can be repeated:
```powershell
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action SyncProd            # tag read from vps-01
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action SyncProd -ProdTag f8ac5a1c   # force a tag
```
What it does, in order:
1. Reads the tag of `backend`, `celery-worker`, `celery-beat` and `frontend` on vps-01 with one read-only `podman ps` (it aborts if they differ). Production is never restarted, pulled or reconfigured.
2. Returns early ("nothing to do") when `hml-backend`, `hml-worker`, `hml-beat` and `hml-frontend` already run that tag.
3. Backend: uses the local `ghcr.io/efcunha/cloudpilot-backend:<tag>` image (needs it in docker, or `docker login ghcr.io` for a pull).
4. Frontend: creates `<CloudPilotRepo>\.worktrees\hml-<tag>` (a detached, clean checkout of the commit), runs `npm ci` and `npm run build` in `packages/ui` (git-ignored inputs of the Dockerfile), builds `cloudpilot-frontend:<tag>-hml` with `VITE_API_URL=http://localhost:8020` via `build-frontend-hml.ps1`, and removes the worktree. The dirty checkout is never built.
5. `docker save | ssh | podman load` of both images (no GHCR token on vps-02).
6. Re-renders and uploads only `hml-backend`, `hml-worker`, `hml-beat`, `hml-migrate` and `hml-frontend`; simulator units keep their tag.
7. `Backup-HmlDatabase` (`~/backups/hml-db-<ts>.sql.gz`), stops the four app units, restarts `hml-migrate` (`alembic upgrade head`), starts backend, worker, beat and frontend, aborting if `MemAvailable` < 6 GiB. Prints the images and `alembic current` / `heads`.
Rollback of a schema change: restore the dump as described under "Rollback" and re-run `-Action Units` with the previous `-CpTag`.
## HML ahead of production: `f8ac5a1c-costfix-azfix-hml` (2026-12-04)
`hml-backend`, `hml-worker`, `hml-beat` and `hml-migrate` run `ghcr.io/efcunha/cloudpilot-backend:f8ac5a1c-costfix-azfix-hml`;
`hml-frontend` stays on `f8ac5a1c-hml`. The image is built locally (`docker build -f backend\Dockerfile --target production`)
from CloudPilot commit `d2fa0612` on branch `fix/cost-window-half-open` (= production tag `f8ac5a1c` plus the two approved
fixes: the half-open cost window `428929a1` and the Azure `properties.nextLink` chain `d2fa0612`; not pushed, no PR), and was
copied over ssh (no GHCR). Both fixes were verified inside the running image (`end_excl` in `cost_insights.py`, the
`properties.nextLink` branch in `azure_ingestion/reader.py`).

* **Cost window:** the readers bounded `charge_period_start` with `<= midnight of end_date`, so the last day of a window kept
  only rows stamped at 00:00 and HML's GCP rows (12:00 UTC) vanished from `/costs/analyze` (`no_cur_data`) and
  `/costs/unified`. Root cause and measurements: `.agents/tasks/hml-data/root-cause.md`.
* **Azure pagination:** the reader followed only a top-level `nextLink`, so the 125-day backfill read 2 000 rows (first page).
  After the fix the same window ingested `29 626` rows (`2 475` -> `29 627` rows in `focus_cost_records`, 125 days).

Tag `f8ac5a1c-costfix-hml` (2026-12-03) was the first step, window fix only. Pre-migration backup of this switch:
`~/backups/hml-db-20261204-195523.sql.gz` (11 217 310 bytes, mode 600). Alembic stayed at `179_v179_plane_sync_plugin (head)`:
neither fix has a migration.

**HML is not equal to production while this lasts.** `deploy.ps1 -Action SyncProd` returns HML to the production tag: its

"already aligned" check compares against `cloudpilot-backend:<prod tag>`, so it sees `-costfix-azfix-hml` as different and
re-renders the units. Run it once the fixes are deployed to production (then the production tag already contains them), or
earlier to drop them from HML. The PR and the production deploy are the user's decision.

Workers and scans (measured 2026-12-04 on vps-02):

* `hml-worker` runs with `--memory=4g` (was `3g`): one GCP lookback page is a 47 MB response that costs ~1.2 GB resident; two
  concurrent copies reached 2.72 GB of the 3 GB cap, and `podman exec` (the unit's healthcheck) stalled under full memory
  pressure while the worker kept consuming tasks - the unit read `unhealthy` with the worker alive. Do not run two full-window
  ingestions at the same time. `memory.high` reports `max` (the cgroup memory controller is not delegated to `deploy`), so
  `MemoryHigh` is inert here; the hard cap is what applies.
* `hml-backend/worker/beat` also set `GRPC_DEFAULT_SSL_ROOTS_FILE_PATH=/certs/ca-bundle.pem`. gRPC (google-cloud) does not read
  `REQUESTS_CA_BUNDLE`, and the GCP security scan failed with `CERTIFICATE_VERIFY_FAILED` until it was added. With it:
  `gcp_security_scan_complete coverage_percent=100 outcomes={'scc': 'evaluated', 'firewall': 'evaluated'}`.
* `scripts/seed-hml-config.ps1` (idempotent) creates the cost budgets and the cost-dimension rules through the API, sized from
  each provider's measured monthly cost (`POST /costs/analyze`, last 30 complete days, rounded up to the next 500 USD) and from
  the tags the estate really carries. A second run creates nothing.


## Accessing the HML (operator)
The HML is **not** `https://cloudpilot.app.br` (that is production on vps-01). It is reached only through an SSH tunnel:
```powershell
ssh -i $env:USERPROFILE\.ssh\id_ed25519_contabo -N -L 3020:127.0.0.1:3020 -L 8020:127.0.0.1:8020 admin@85.208.156.93
```
Then open `http://localhost:3020` and log in as `admin@cloudpilot.io`. The password is
`ADMIN_BOOTSTRAP_SECRET` in the mode-600 `~/.config/cloudpilot-hml/env/hml-app.env` of user `deploy`.
Read it yourself, straight into the Windows clipboard, so it never shows on screen, in a log or in a chat:
```powershell
ssh -i $env:USERPROFILE\.ssh\id_ed25519_contabo admin@85.208.156.93 "cd /tmp; sudo -n -u deploy sed -n 's/^ADMIN_BOOTSTRAP_SECRET=//p' /home/deploy/.config/cloudpilot-hml/env/hml-app.env" | Set-Clipboard
```
The HML workspace `CloudPilot HML` is on plan `enterprise` (set in the HML database only, 2026-12-03, so the four
synthetic accounts fit; the `free` plan allows 2). Seeded: AWS (cur-legacy), GCP, Azure, Kubernetes (OpenCost at
`https://opencost.synthetic-clouds.test`).
## Known limits

* The AWS account is created before its `endpoint_overrides.sts` exists, so its first connection
  check goes to the real STS with a synthetic key and fails; the seed re-checks after the config.
* The `aws_focus` upload into s3mock done by `aws-up.ps1` (`aws_sim.upload`) is not replayed: the
  daily tick delivers the S3 surfaces. Add a one-shot if aws-sim must serve that tree.
* CloudPilot-side bugs that distort HML results are listed in the design, section 12, and in
  `.agents/tasks/simulador-vps02/final-report.md`.
* Restarting `sim-bq` cascades through `Requires=`: `sim-gcp-provision` (reloads the topology),
  `sim-gcp`, `sim-front` and `hml-backend` restart, and `hml-worker`/`hml-beat` are **stopped** and stay
  down. Run `systemctl --user start hml-worker hml-beat` afterwards (measured: about 6 minutes in total).
* No CloudPilot API sets `external_account_id` on a `static_keys` AWS account, and the CUR promotion
  needs it; `seed-hml-accounts.ps1` writes `911368690069` straight into the HML database.

## Phase C checklist (open review items, not implemented in Phase B)

* [ ] On vps-02 run `systemctl --user show -p MemoryHigh` for a few `sim-*`/`hml-*` units. If it reports `infinity`, the memory controller is not delegated to the `deploy` user and only the `--memory` hard cap applies.
* [ ] The sum of the memory ceilings (about 24 GB) exceeds the 23 GiB host, which has no swap. `deploy.ps1 -Action Up` checks `MemAvailable` only between steps. Keep `sim-generate.timer` disabled until one generate run is measured (peak RAM, duration), then size the ceilings.
* [ ] `hml-frontend` has no `DropCapability=ALL`. Add it only after confirming the nginx image runs unprivileged on 8080.
