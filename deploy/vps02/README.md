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
   (`ssh -p 2222 -L 3020:127.0.0.1:3020 -L 8020:127.0.0.1:8020 admin@85.208.156.93`).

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

## Kubernetes simulators (EKS, AKS, GKE): deployed on vps-02 since 2026-12-04 (FEAT-005)

**Security boundary.** `sim-k8s-front` replaces whatever bearer the caller sends with the static `cloudpilot-hml` token, and the sims never
validate the EKS token; the token file is world-readable (0644). Keep the front, the token and the real-name aliases off every network
that holds real accounts (same rule as the AWS aliases below): `cloudpilot-hml` only.

**Status: deployed and measured (2026-12-04 19:00-20:05, re-validated 2026-12-05).** The 23 k8s containers and the three pods are
`active running`, `-Action K8sStatus` exits 0 and `sim-k8s-tick` succeeds for the three clusters (68/72/63 changes at 17:25Z on
2026-12-05). The untested podman keys all worked as designed: `IP=`, `AddHost=` and `NetworkAlias=` in the `.pod`, pod `Entrypoint=`,
the aardvark alias DNS (`k8s-eks|aks|gke` resolve), Karpenter's `METRICS_PORT`/`HEALTH_PROBE_PORT` and
`--disable-admission-plugins=TaintNodesByCondition`. Measured in regime, all 23 containers: **≈2,4 GB**.
Report: `.agents/tasks/k8s-kwok-coverage/deploy-vps02-report.md`; runbook and rollback: `deploy.ps1 -Action K8s|K8sStatus`, `rollback.ps1`.

**Two regressions found and fixed on 2026-12-05 (both are lessons, not history).**

1. **The units on the host had been rewritten from a stale generator.** The `.container` files in
   `~/.config/containers/systemd/` were regenerated at 2026-12-04 22:00 from a checkout that predates `3fb74bda` (no
   `AddCapability=NET_BIND_SERVICE` on the apiservers) and `6096904e` (the old 48m/40M limits). systemd kept the container
   `--memory` of the running ones but re-applied the small `MemoryHigh` to every unit, so etcd sat at 74 MB against a 63 MB ceiling
   (`memory.events` high 2,7 M on EKS and 10,9 M on AKS), the load average reached 88 on 8 vCPU and the hourly tick timed out on EKS
   and AKS. **Fix:** re-generate with `gen-k8s-units.ps1`, copy the files, `daemon-reload`, restart each cluster's components in
   dependency order (stop/start order matters: restarting `etcd` stops everything that `Requires=` it). After the fix the load fell
   to 17 and the tick passed. **Never trust the units that are on the host** — compare them with `-Check` output before restarting
   anything, because restarting an apiserver unit without the capability is a crash loop (EPERM on `exec`).
2. **`sim-aws` was throttled to a standstill.** At 1.05 GB against `MemoryHigh=1020M` every S3 call hung until the client timed out:
   the CUR ingestion failed with *"S3 discovery failed: Read timeout"* and the AWS cluster discovery returned **504** (the endpoint
   enforces a 30 s ceiling). Raised to `1600m`/`1360M`; peak headroom is now +50 %.

**Backfilling daily history (`bin/backfill-days.sh`; first measured 2026-12-06 with its predecessor `backfill.sh`).**
The daily run generates one day; a day from the past is generated with `schedule tick --date <D>`, which renders the
whole artifact set (386 MB, ~3.5 min on this VPS). `bin/backfill-days.sh <from> <to>` loops that day by day, oldest
first: generate → `deliver --day` → record it in `_state/delivered.txt` only on success. What matters (the script header
is the reference):

* **A failed delivery is not retried inside the run.** The day stays out of the ledger and the next run picks it up
  (the emulators can restart under you: on 2026-12-06 the `sim-bq` restarted and the day 2026-09-13 died with *Name or
  service not known*). A delivery refused by the stale-artifact guard triggers one regeneration of the day.
* **Run it in series.** `SUBDIR=<name>` gives a run its own scratch root and scheduler state for a disjoint month range,
  but two backfills on the same `sim-out` volume fought over the day directory (chown/removal) and `sim-backfill-f2c`
  died with 127/EXEC (SIM-K8S-F2, 2026-12-17).
* `REGENERATE=1` regenerates days with the current code; `REDELIVER=1` delivers ledgered days again (see the header).

Run it in a detached container with the same env and volumes as `sim-generate` (`--network cloudpilot-hml`,
`-v sim-out:...`, `-v ~/.config/cloudpilot-hml/bin:/opt/hml-bin:ro`, the `DELIVERY_*` variables). **Pause
`sim-generate.timer` first** — it shares `sim-out`. Four workers turn ~84 days into ~100 min instead of ~7 h.

**The generator image is not guaranteed to be in podman storage.** After a deploy/prune the `simulador-generator`
image was gone and `sim-generate` would have failed at 12:00; it was rebuilt from the commit the units reference
(`docker build -f deploy/vps02/Containerfile.generator -t ghcr.io/efcunha/simulador-generator:387ede3d .`, 151 MB) and
loaded again. Check `podman image exists` before blaming the generator.

**The AKS cluster cost comes from the bundle, and it must answer the wall clock (2026-12-05).** CloudPilot asks for
`get_cluster_costs(id, d, d)` — one `CostManagement/query` per wall-clock day, with `to` **exclusive**
(`end_date + 1`). The only source of the AKS cluster cost is `bundle.json`'s `cost_days`, whose window is the
*estate's* billing window (it ends at `sim_now`, 2026-02-14) — **not** `--as-of`: re-running `sim-k8s-bundle` with a
newer instant does not move those days, because they come from the estate's billing lines. The projection therefore
answers the requested window (`azure_sim/k8s_bundle.py::cost_rows_for_window`): a day the bundle bills is served
verbatim, a day outside that horizon is served by wrapping the profile on its own length, with no clock and no random.
Measured: AKS went from **0 to 13 records synced** and US$ 5.0614 for 2026-12-04, while the coverage window the
contract measures (2026-02-04..10) stays verbatim.

**HML runs a derived backend image for the cost fixes: `cloudpilot-backend:524bdcfe-k8scost`.** `backend`, `worker`,
`beat` and `migrate` point at it (backups of the units are `~/backups/hml-*.container.bak-20261205`). It is
`524bdcfe` plus two files — `providers/azure.py` (`_sum_query_rows` no longer adds the `UsageDate` cell, which made
AKS report US$ 40 522 418,81 for a US$ 4,75 day) and `providers/aws.py` (the EKS rateio keeps
`cpu + memory == total`, which was 23,38 % of it) — built by `backend/Dockerfile.k8s-costattr` on the branch
`fix/k8s-cost-attribution` (`d52d078f`, not pushed, not in `main`). **Rollback:** point those four units back at
`cloudpilot-backend:524bdcfe`, `daemon-reload` and restart them (worker and beat by hand). Any `deploy.ps1 -Action
SyncProd` returns the units to the production tag, which drops these two fixes — re-apply the derived image if the
Kubernetes numbers matter.

**Restarting a `sim-*` unit cascades.** `sim-front` `Requires=` the sims and `hml-backend` `Requires=` `sim-front`, so restarting
`sim-aws` left `sim-front` activating, `hml-backend`/`hml-beat` dead and `hml-worker` failed. Bring them back with
`systemctl --user start hml-backend`, then `hml-worker hml-beat` (the same cascade as `sim-bq`).

What it is: one Quadlet **pod** per cloud (`k8s-eks`, `k8s-aks`, `k8s-gke`, static address 10.90.0.201/.202/.203 on `hml.network`)
with etcd, kube-apiserver, kube-controller-manager (D3 allowlist), kube-scheduler, kwok, metrics-server and Karpenter KWOK, plus the
Karpenter metrics shim on EKS/GKE (AKS runs managed NAP: no karpenter Service/Pod). Components talk over the pod loopback; only
`:6443` (apiserver) and `:8080` (shim) listen on the pod address, and nothing is published on the host. `sim-k8s-front` terminates TLS for the
three apiserver hostnames (the only unit besides `sim-front`/`sim-azure` with real-name aliases), swaps in the least-privilege
`cloudpilot-hml` token and forwards to `k8s-<c>:6443` (name resolved by aardvark-dns on 10.90.0.1).

Generated, never edited by hand: `quadlet/k8s-*`, `quadlet/sim-k8s-*`, `systemd/sim-k8s-tick.timer`, `nginx/k8s-front.conf`
come from `scripts/gen-k8s-units.ps1` (`-Check` exits 0 when the committed files equal its output). Change the script, run it, commit both.

| Unit | What |
|---|---|
| `sim-k8s-bundle` | one-shot: bundles + Karpenter instance types of the three clouds into the `sim-k8s-state` volume (deterministic, `as_of` 2026-02-10T12:00:00Z) |
| `sim-k8s-seed` | one-shot, `seed-stage` file = 1 (before kube-controller-manager) or 2 (after): harness objects (metrics API, RBAC), content, Karpenter objects, pod address, tick |
| `sim-k8s-tick` + timer | hourly: re-apply `usage_at(now)`; the clock is read by `bin/k8s-tick.sh`, never by the generator |
| `sim-k8s-front` | the three apiserver hostnames |
| `sim-aws`, `sim-azure`, `sim-gcp` | now `Requires=sim-k8s-bundle` and read the bundles (`*_K8S_*` env of FEAT-004) |

### The private EKS scenario (`deploy.ps1 -Action K8sPrivate`)

The outbound collection agent (ADR-K8S-01) exists for the cluster whose API server has **no route** from CloudPilot. To prove
that end to end, one EKS cluster must be published as **private**: the `aws-sim` then answers `eks:DescribeCluster` with
`endpointPublicAccess: false`, and the product classifies the cluster as `private_no_route` (access mode `cloud_api`)
instead of dialling the endpoint.

| Piece | What it is |
|---|---|
| `AWS_SIM_EKS_PRIVATE_CLUSTERS` | the list of cluster names the `aws-sim` publishes with a private endpoint (comma separated). **Empty = the public scenario**: the published document is byte for byte the one before the flag existed (frozen by `emulators/aws-sim/aws_sim/tests/test_eks_private_cluster.py`) |
| `AZURE_SIM_AKS_PRIVATE_CLUSTERS` | the same switch for the `azure-sim`: the listed AKS cluster gains `apiServerAccessProfile` (`enablePrivateCluster: true`, `enablePrivateClusterPublicFQDN: false`) and `privateFQDN`. **Empty = the public scenario** (frozen by `emulators/azure-sim/azure_sim/tests/test_aks_private_cluster.py`) |
| `GCP_SIM_GKE_PRIVATE_CLUSTERS` | the same switch for the `gcp-sim`: the listed GKE cluster gains `controlPlaneEndpointsConfig` (public endpoint off, the internal address of the control plane, the DNS endpoint closed). **Empty = the public scenario** (frozen by `emulators/gcp-sim/tests/test_gke_private_cluster.py`) |
| `GCP_SIM_GKE_DNS_ONLY_CLUSTERS` | the GKE variant with the public IP **off** and the DNS endpoint **open**: the cluster has a route, so the classification must not call it private |
| `gen-k8s-units.ps1 -EksPrivate\|-AksPrivate\|-GkePrivate` | the private variant of `nginx/k8s-front.conf`: the server block of that cloud refuses the connection with **444** instead of proxying it to the kwok apiserver, and logs every attempt (`access_log /dev/stdout eks_host` / `aks_host` / `gke_host`) |
| `deploy.ps1 -Action K8sPrivate -Mode On\|Off -Cloud eks\|aks\|gke\|all` | the switch: it writes (On) or removes (Off) the scenario environment file of the cloud (`~/.config/cloudpilot-hml/sim-{aws,azure,gcp}-private-env`), uploads the matching front conf and restarts **the emulator of that cloud and `sim-k8s-front` only**. The default is `eks`, the SIM-AG-1 |

The GKE server block also serves the **DNS endpoint** of the control plane (`uid.southamerica-east1.gke.goog`, the address the
`gcp-sim` publishes): in the DNS-only scenario the cluster has a route through it, and in the private scenario the front refuses
it with the rest of the family. The alias is part of the generated unit (`sim-k8s-front.container`), so the file is never edited
by hand.
The counter of the front's access log is the proof that nobody dialled the endpoint directly: in the private scenario it stays
at zero. `-Mode Off` is the rollback. The action is idempotent and prints the state (the environment variable, the block that
refuses, the number of attempts counted so far). The committed unit of `sim-aws` is **not** changed by the repository: the
scenario is a decision of the HML. `-Mode On` writes the environment file `~/.config/cloudpilot-hml/sim-aws-private-env` and
adds `EnvironmentFile=<absolute path>` to the unit on the host; `-Mode Off` removes both. There is no `-` optional-file
prefix: Quadlet 6.1.4 resolves a value starting with `-` as a relative path (joined to the unit directory) and
`podman --env-file` fails to open it. The restart is `systemctl --user --job-mode=ignore-requirements restart
sim-aws.service sim-k8s-front.service`, because `sim-front.service` has `Requires=sim-aws.service` and a plain restart
would restart `sim-front` too. `-Action Env` and `-Action Units` re-upload the committed conf and unit, so they restore
the scenario at the end.

**Executed on vps-02 (measured 2026-12-21)**: the scenario is **on**, with the owner's authorization. The three units
carry the environment file (`sim-aws-private-env`, `sim-azure-private-env`, `sim-gcp-private-env`) and the front
`sim-k8s-front` refuses the apiserver hostname of each cloud with **444**. What the scenario changes on the HML: the
discovery of the three clouds falls into `private_no_route`, and the direct read and the governed writes stay out
until `-Mode Off`.

### Memory sizing (measured 2026-12-04, local Docker harness; limit = peak + 30 %, rounded up)

FEAT-005 measured 5 `docker stats` samples at rest after seeding; FEAT-006 (`deploy/k8s-kwok/measure.ps1`) measured 5 samples in each of
four phases (idle, seed, CloudPilot read burst, kcm scale) and raised the three rows whose new peak + 30 % exceeded the limit.
Full tables: `docs/regression/k8s-cobertura-abas.md`.


| Container | Peak MiB | `--memory` | `MemoryHigh` |
|---|---|---|---|
| kube-apiserver | 318.8 (FEAT-006, AKS burst 299 / EKS 319) | 600m | 510M |
| etcd | 56.1 (FEAT-006) | 128m | 108M |
| kube-controller-manager | 35 | 96m | 81M |
| kube-scheduler | 35 | 96m | 81M |
| kwok controller | 33 | 96m | 81M |
| metrics-server | 24 | 96m | 81M |
| Karpenter KWOK | 51 | 128m | 108M |
| metrics shim (EKS, GKE) | 103.1 (FEAT-006) | 160m | 136M |

**vps-02, 2026-12-04 (first podman rootless run):** the Docker-sized limits (EKS 895, AKS 759, GKE 895 = 2549 MiB) did not fit. The service cgroup that carries `MemoryHigh` also counts conmon and the binaries' page cache, every unit sat at `MemoryHigh` (`memory.events` high 800-74 000, load average 64 on 8 vCPU, apiserver `Handler timeout`, kube-controller-manager losing its watches and exiting) and the limits were raised to the table above.
Limits: EKS 1400 MiB, AKS 1240 MiB, GKE 1400 MiB = **4040 MiB <= 4 GiB** (measured use, all four phases: EKS <= 642, AKS <= 502, GKE <= 594 MiB), the budget for the Kubernetes part inside the
13-14 GiB `MemAvailable` of vps-02 (AGENTS.md). The one-shots (bundle 1.5 GiB, seed 512 MiB, tick 256 MiB) run briefly and are not part of the sum; the
bundle's real peak is **not measured**. **Podman rootless 6.1.4 was never run with these units**: `Pod=`/`IP=`/`AddHost=` in `.pod` and `Entrypoint=` are
assumptions to check at the first start (the deploy aborts if `MemAvailable` < 6 GiB).

**Recalibrated on vps-02 (caps phases of 2026-12-09..13; generator updated 2026-12-17).** The host was raised to
apiserver 640, etcd/karpenter 160, kcm/scheduler/kwok/metrics-server 128 and shim 192 MiB, each with its own swap
allowance (`--memory-swap`, `MemorySwapMax`), `MemoryMax` equal to the limit, `MemoryHigh` at 80 % and `oom-score-adj`
700 (one-shots 400). Limits: EKS 1664, AKS 1472, GKE 1664 MiB = **4800 MiB**, the budget the test now holds. Measured on
2026-12-17: vps-02 has 48 181 MiB of RAM and `MemAvailable` 25 688 MB with the whole HML stack running, so the 4 GiB
ceiling written above (sized for the 13-14 GiB of the previous machine) no longer applies.

**Measured on vps-02 in regime (2026-12-05 17:40Z, `podman stats --no-stream`):** apiservers 331-357 MB each, etcd 83-90,
Karpenter 93-98, shims 64/80, kcm 53-67, kwok 63-65, metrics-server 49-64, scheduler 28-60 — **≈2,4 GB** for the Kubernetes part,
inside the 4040 MiB budget. `MemAvailable` was **9 886 MiB** (24 038 total, 0 swap) after the two fixes, and no unit was killed by
an OOM killer (`journalctl -k` since 14:40 BRT: 0 lines), so the rollback floor (~2 GiB) was never approached.

### Runbook (executed on 2026-12-04; each step prints no secret)

```powershell
pwsh -File deploy\vps02\scripts\gen-tls.ps1                 # local: also writes %LOCALAPPDATA%\simulador-vps02\k8s (CA, token, kubeconfig per cluster; ca.key stays)
pwsh -File deploy\vps02\scripts\build-push.ps1               # own images at the current commit (generator image carries k8s_seed/k8s_content)
# build localhost/karpenter-kwok:v1.15.1 (header of deploy/k8s-kwok/karpenter-kwok/Containerfile)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Images
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Certs     # also uploads the cluster secrets (allow-list, never a ca.key)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action Env       # appends the K8S_FINOPS_* flags + CUR_RESOURCE_LEVEL_ENABLED to hml-app.env (existing keys kept)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8s       # pulls registry.k8s.io images by digest on the VPS, installs units, starts in order, seeds
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action K8sStatus
# then: systemctl --user restart hml-backend hml-worker hml-beat (new env), and seed-hml-accounts.ps1 (clusters, account map, integrations, write role, budgets)
```

Start order (`-Action K8s`): bundle -> etcd/apiserver/kwok/metrics-server/scheduler (+ shim) -> seed stage 1 -> kube-controller-manager -> seed stage 2 ->
Karpenter -> `sim-k8s-front` -> restart of the three sims -> `sim-k8s-tick.timer` enabled. The seeder is idempotent (second run: `changes=0`).

`seed_hml_accounts.py --dry-run` prints every API call (method, path, body keys, never a value). It discovers the clusters through CloudPilot, writes
`clusters` + `cluster_account_map` (native providers answer for them; `opencost` stays as the workspace fallback), one integration per cluster
(`service_proxy` with `<ns>/karpenter` on EKS/GKE, `disabled` on AKS; `management_enabled`), the AWS write role (`cloudpilot-hml-write`, the external id is minted
on the server) and one example monthly budget per cluster (500 USD).

**Cascade restart.** The pod containers use `Requires=`: restarting `k8s-<c>-apiserver` restarts kcm, scheduler, kwok, metrics-server and Karpenter of that pod;
restarting `sim-k8s-bundle` restarts `sim-aws`, `sim-azure`, `sim-gcp` (and, through them, `sim-front`). `hml-worker`/`hml-beat` do not come back alone:
`systemctl --user start hml-worker hml-beat`.

**Rollback.** Everything is additive: `systemctl --user disable --now sim-k8s-tick.timer; systemctl --user stop 'k8s-*' sim-k8s-front` and remove the `k8s-*`, `sim-k8s-*`
files from `~/.config/containers/systemd`, then restore the three sim units from the previous commit (`-Action Units` with the previous tag) so they stop requiring
the bundle. Data (`k8s-<c>-etcd`, `sim-k8s-state`) is regenerable; remove the volumes only after confirming. Add-on lifecycle flags are not appended (aws-sim lacks the EKS add-on actions). The flags appended to `hml-app.env` are harmless when off:
set them to `false` and restart the three CloudPilot units.

**Deviations from the FEAT text (evidence in `.agents/tasks/k8s-kwok-coverage/features/FEAT-005.json`).** (1) Third-party images are pulled on the VPS by digest instead of copied with
`docker save`; only our own images and the Karpenter image are copied (no registry credential is needed for registry.k8s.io). (2) `test_vps02_units.py` was extended, not run unchanged:
a pod member declares no `Network=` (podman refuses it next to `--pod`), so the test checks the pod unit instead. (3) The front token is a separate least-privilege identity
(`cloudpilot-hml` ClusterRole), not the `system:masters` seed token.
### FEAT-006 decisions applied to these artifacts (2026-12-04, user-approved, not deployed)

- **Real AWS STS/EKS names, ONLY on `sim-front` in `cloudpilot-hml`.** The EKS governed-write path of CloudPilot
  (`management/write_identity.py` AssumeRole of the write role, then the EKS describe and the token of that session)
  builds its boto3 clients without the account's `endpoint_url`, so it dials `sts.amazonaws.com`,
  `sts.us-east-1.amazonaws.com` and `eks.us-east-1.amazonaws.com`. Those three are `NetworkAlias` of `sim-front`
  (served by the `server` block of `tls-front/nginx.conf` -> `aws-sim:8086`). **Why only here:** a real-name alias
  captures every AWS account on its network (the 2026-10-28 `account_mismatch` incident on the local CloudPilot
  network); `cloudpilot-hml` holds only simulated accounts. **Never on vps-01, never in a compose file.**
  `tools/synthetic_clouds/tests/test_vps02_units.py::test_aws_write_path_aliases_only_on_sim_front_in_the_hml_network`
  fails otherwise. The front leaf gets the three SANs through `front_leaf.py` (it reads the aliases of the unit).
- **The AWS account addresses aws-sim, and the CUR is in aws-sim's S3.** `AWSClient` applies the account's
  `cur_config.endpoint_url` to EVERY service, so `seed_hml_accounts.py` sets it to `http://aws-sim:8086` (EKS, EC2,
  SSM, Pricing, STS and S3 on one endpoint). `sim-aws` serves a writable S3 store (`sim-aws-s3.volume`,
  `AWS_SIM_S3_WRITABLE=1`, PutObject only into `AWS_SIM_BUCKET`) and `sim-generate` delivers into it
  (`DELIVERY_AWS_ENDPOINT=http://aws-sim:8086`). s3mock stays deployed but is no longer the store CloudPilot reads.
  Revalidated by `tests/contract_cloudpilot/test_cur_ingestion.py` (the real deliverer -> aws-sim -> CloudPilot's
  `CurS3Reader` + parser).
- **The GCP service account of HML belongs to `contoso-prod-01`**, the project of the seeded GKE cluster: CloudPilot
  lists the clusters of the SA's own project. `sim-bq` serves `PROJECTS=synthetic,contoso-prod-01` (the billing
  export stays in `synthetic`, fully qualified).
- **BigQuery goes through the gcp-sim proxy (decision A).** `sim-gcp` sets `GCP_SIM_BIGQUERY_UPSTREAM=http://bigquery-emulator:9050`
  and the `bigquery.googleapis.com` server of `tls-front/nginx.conf` proxies to `gcp-sim:8085`. This is a
  **workaround of a limit of the third-party emulator** (bqemulator answers `Ambiguous reference to column name
  "labels"` to `UNNEST(labels) AS labels`, the form the GKE cost allocation page publishes and CloudPilot sends), not
  of the BigQuery contract: only the colliding alias is renamed, everything else is forwarded unchanged.
- **SSM read sets (decision 6).** `deploy.ps1` uploads CloudPilot's SSM document (`git show`), `sim-aws` mounts it as
  `AWS_SIM_K8S_SSM_DOCUMENT` and `init-env` sets `K8S_OPS_SSM_DOCUMENT_NAME`/`OWNER_ACCOUNT`: the EKS private path
  (`ops`, `nodes`, `metrics`, `consolidation`) runs the product's own program on a simulated managed node.
- **Seeded events follow the tick (decision B).** The daily tick moves the seeded events to its own clock keeping
  every age, so the product's 1 h events window shows them.

## Accessing the HML (operator)
The HML is **not** `https://cloudpilot.app.br` (that is production on vps-01). It is reached only through an SSH tunnel:
```powershell
ssh -p 2222 -i $env:USERPROFILE\.ssh\id_ed25519_contabo -N -L 3020:127.0.0.1:3020 -L 8020:127.0.0.1:8020 admin@85.208.156.93
```
Then open `http://localhost:3020` and log in as `admin@cloudpilot.io`. The password is
`ADMIN_BOOTSTRAP_SECRET` in the mode-600 `~/.config/cloudpilot-hml/env/hml-app.env` of user `deploy`.
Read it yourself, straight into the Windows clipboard, so it never shows on screen, in a log or in a chat:
```powershell
ssh -p 2222 -i $env:USERPROFILE\.ssh\id_ed25519_contabo admin@85.208.156.93 "cd /tmp; sudo -n -u deploy sed -n 's/^ADMIN_BOOTSTRAP_SECRET=//p' /home/deploy/.config/cloudpilot-hml/env/hml-app.env" | Set-Clipboard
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
* **The BigQuery emulator degrades under months of data, and a watchdog covers it.** With 2026-05..2026-12
  loaded (11 GB of DuckDB, ~271k billing rows) the emulator sits above 8 GB and, after a while, stops
  answering: a trivial `SELECT 1` takes > 60 s while the container still says "running" (measured
  2026-12-06/07). The product then reads 0 rows for the GCP surfaces — the budget card drops to zero even
  though the data is in the table. `bin/bq-watchdog.sh` probes it every 5 minutes (`sim-bq-watchdog.timer`)
  and, after two consecutive failures, restarts **only the container** (`podman restart sim-bq`), which does
  not cascade. The unit/timer live in `deploy/vps02/systemd/` (installed by `deploy.ps1 -Action Units`) and
  are enabled once with `systemctl --user enable --now sim-bq-watchdog.timer`. Sizing: `sim-bq` runs with
  `--memory=12g` / `MemoryHigh=10G` (7 months of data does not fit in the old 2g/1700M), and `sim-gcp`
  with `--memory=1g` / `MemoryHigh=900M` (at 400m/340M the BigQuery proxy made the OAuth stub answer 504).
* **After a host reboot the Quadlet units can stay `activating`.** The containers run but the podman health
  checks do not fire, so `Notify=healthy` never completes, the dependants never start and the API answers
  000. Running `podman healthcheck run <container>` by hand (for `hml-postgres`, `hml-redis`, `hml-frontend`,
  `sim-gcp`, `sim-azurite`, `sim-k8s`, `sim-k8s-front`, …) flips them to healthy and unblocks the chain.
  Then start the oneshots in order: `sim-k8s-bundle`, `sim-gcp-provision`, `sim-front`, `hml-migrate`
  (the migrate unit carries its own `cloudpilot-backend:<tag>`; if the deployed tag moved, align it with the
  one `hml-backend` uses) and finally `hml-backend hml-worker hml-beat`.

## Phase C checklist (open review items, not implemented in Phase B)

* [ ] On vps-02 run `systemctl --user show -p MemoryHigh` for a few `sim-*`/`hml-*` units. If it reports `infinity`, the memory controller is not delegated to the `deploy` user and only the `--memory` hard cap applies.
* [ ] The sum of the memory ceilings (about 24 GB) exceeds the 23 GiB host, which has no swap. `deploy.ps1 -Action Up` checks `MemAvailable` only between steps. Keep `sim-generate.timer` disabled until one generate run is measured (peak RAM, duration), then size the ceilings.
* [ ] `hml-frontend` has no `DropCapability=ALL`. Add it only after confirming the nginx image runs unprivileged on 8080.

## O agente outbound da HML (SIM-AG-2)

As três units `sim-agent-eks|aks|gke` e o front do ingest `sim-agent-ingest` entram na HML pelo mesmo
caminho do simulador (units Quadlet do usuário `deploy`, rede `cloudpilot-hml`), com quatro ações novas do
`deploy.ps1`:

```powershell
# 1. a imagem do agente: verificada com cosign e puxada por digest (sem cosign, a ação aborta)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action AgentImages -AgentImage sha256:<digest>

# 2. a credencial de cada cluster (o segredo fica no host em 0600 e nunca é impresso)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action AgentCreds

# 3. as units, a identidade estática, o RBAC do agente nos três clusters e o start
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action AgentUnits -AgentImage sha256:<digest>

# 4. a verificação da HML (PASS/FAIL por nuvem, com o valor medido)
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action AgentVerify

# a credencial de uma fase anterior cujo segredo NÃO está no host é inutilizável (o segredo só sai uma vez):
# com -RevokeStale ela é revogada pela API e outra é criada; sem ele, o script diz qual está no caminho.
pwsh -File deploy\vps02\scripts\deploy.ps1 -Action AgentCreds -RevokeStale
```

**A ordem importa.** `AgentCreds` grava o id registrado do cluster (que a API devolve) e o segredo da credencial
em `~/.config/cloudpilot-hml/agent/<cloud>.cred` e `<cloud>.cluster-id` (0600); `AgentUnits` usa esse id para
renderizar a unit (o `--cluster-id` da unit) e cria no host a identidade estática do agente (o usuário
`cloudpilot-agent` no arquivo de tokens do apiserver e o `ClusterRole` renderizado do chart do agente, ligado ao
`ClusterRoleBinding` do grupo `cloudpilot-agent`) antes de subir as units.

**A assinatura da imagem.** A imagem é verificada com `cosign` em modo keyless: o cosign exige a IDENTIDADE do
certificado e o emissor do token, senão ele recusa a verificação (`--certificate-identity or
`--certificate-identity-regexp is required for verification in keyless mode`, o que quebrou o release v0.1.1 do
agente). A identidade medida é o workflow de release do repositório do agente:

```
cosign verify --certificate-identity-regexp '^https://github\.com/efcunha/cloudpilot-cluster-agent/\.github/workflows/release\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+$' --certificate-oidc-issuer 'https://token.actions.githubusercontent.com' ghcr.io/efcunha/cloudpilot-cluster-agent@sha256:<digest>
```

**O usuário do agente.** A imagem é distroless e roda como `65532`; os arquivos do host (o token do cluster, a
credencial) são 0600 do usuário `deploy`. A unit declara `UserNS=keep-id:uid=1000,gid=1000` **e** `User=1000`:
sem o `User=1000` o agente roda como 65532 e não lê o token (`Permission denied`, medido em 2026-12-20).

**O CA dos clusters.** O agente abre a conexão com o apiserver pelo CA do cluster. O OpenSSL 3.x da imagem do
agente verifica em modo estrito: um CA sem `SubjectKeyIdentifier` é recusado (`Missing Authority Key
Identifier`, medido em 2026-12-20 na HML). `gen_k8s_pki.py` emite o SKI no CA e o AKI na folha, e reemite o
certificado do CA **com a mesma chave** quando ele é antigo (as identidades e os tokens não mudam).

**O certificado.** O SAN `agent-ingest.synthetic-clouds.test` entra no leaf do front pelo alias da unit nova
(`front_leaf.py` deriva a lista de nomes das linhas `NetworkAlias=` das units). O `ca.key` continua na máquina
do operador e nunca sobe.

**`SyncProd` desfaz a flag.** `-Action SyncProd` alinha a HML à tag da produção, e a produção ainda não tem a
AG: depois de um `SyncProd`, `K8S_AGENT_INGEST_ENABLED=true` precisa ser posto de novo em `hml-app.env`
(`-Action Env`) e `hml-backend/worker/beat` reiniciados. O rollback do agente é o inverso: a flag `false` e o
restart dos três serviços; a migração 182 não é revertida.

**O que foi medido na vps-02 (2026-12-20).** A imagem `sha256:286532cf...dbd526` (release v0.1.3 do
agente) foi verificada com `cosign` (sujeito medido: `...release.yml@refs/tags/v0.1.3`, log de transparência
conferido) e puxada por digest; as três credenciais existem no host em 0600 (a do AKS de uma fase anterior e a do
EKS, sem o segredo no host, foram revogadas pela API e outras criadas); a identidade estática
`cloudpilot-agent` e o RBAC (ClusterRole + ClusterRoleBinding do grupo) foram aplicados nos três clusters
(201 Created, depois `replaced 200`); as quatro units (sim-agent-ingest e os três agentes) subiram.

**O CA dos clusters foi reemitido (2026-12-20).** O CA da HML (de 2026-12-04) não tinha
`SubjectKeyIdentifier` e o OpenSSL 3.x da imagem o recusava. A reemissão usa **a mesma chave**: as identidades,
os tokens e os kubeconfigs não mudam. O gerador reescreve `ca.crt` e `admin.crt` (o apiserver serve com
`--tls-cert-file=admin.crt`, então os três apiservers são reiniciados depois) e o `ca.key` nunca sobe — a
reemissão é local, em `%LOCALAPPDATA%\simulador-vps02\k8s`, e `-Action Certs` sobe um allow-list.

**O leaf do front também foi reemitido (2026-12-20).** O SAN `agent-ingest.synthetic-clouds.test` não chegava ao
leaf: `front_leaf.py` derivava a lista de nomes das linhas `NetworkAlias=` de `sim-front` e
`sim-k8s-front`, e a unit do ingest nunca era lida. O agente recusava o certificado do produto
(`Hostname mismatch, certificate is not valid for 'agent-ingest.synthetic-clouds.test'`). Com a unit nova na
lista, o leaf é reemitido pelo mesmo CA e o front do ingest é reiniciado para o ler.

**A verificação do M7 (corrida final, mutante, 2026-12-21):**

| Item | Nuvem | Veredito | Valor medido |
|---|---|---|---|
| 0 environment | hml | PASS | o runtime não mudou (contentor, imagem, `started_at`, revisão) |
| 1 online | eks/aks/gke | PASS | `state=online` (kinds=9; oldest=15s/108s/118s, limite 300s) |
| 1 access_mode=agent | eks/aks/gke | PASS | `access_mode=agent reachability=private_no_route` |
| 2 zero inbound (porta) | eks/aks/gke | PASS | `published=none` |
| 2 zero inbound (tentativas) | hml | PASS | `0` tentativas diretas contadas pelo front |
| 3 revogação | eks | PASS | `state=revoked in <60s` (o revoke do prefixo `cpat_StV` respondeu HTTP 200) |
| 4 isolamento | eks | PASS | `403 agent_cluster_mismatch` (a credencial do EKS com o cluster id do AKS) |
| 5 stale | gke | PASS | `state=stale after 300s without the agent` (unit=failed, container=none, interval=120) e `state=online after the restart` |
| 6 private reachability | eks/aks/gke | PASS | `reachability=private_no_route` |
| 6b precedência | eks/aks/gke | PASS | `0` linhas escritas pelo caminho direto depois do contato do agente |
| 7 billing intacto | hml | PASS | `total_cost=318.8419` (antes do check: `318.8419`) |
| 8 memória | hml | PASS | `MemAvailable=25232 MiB` |

`FAILURES: 0`. O item **`0 environment`** é novo (SIM-AG-2F, PR #40): o verificador mede o fingerprint do runtime
(contentor, imagem, `StartedAt` e revisão do Alembic de `hml-backend`, `hml-worker` e `hml-beat`) **antes** dos items e
**depois** de restaurar o estado, e a corrida não é evidência se o runtime mudou a meio. Sem ele, uma medição podia
misturar dois ambientes — o que aconteceu antes com outra sessão a recriar o backend.

**O que a corrida final fechou.**

* **O backend da HML corria o contrato v2 na medição da SIM-AG-2F**: `ghcr.io/efcunha/cloudpilot-backend:c7998587-hml` (PR #613 do CloudPilot,
  mergeado). O payload v2 do agente é ingerido pelo produto — sem `422 agent_schema_invalid` — e o item 1 mede
  `state=online` nas três nuvens. (A imagem em uso foi actualizada pela SIM-AG-2G — ver o addendum no fim.)
* **O cenário privado está ligado** nas três nuvens, com a decisão autorizada do dono
  (`deploy.ps1 -Action K8sPrivate -Mode On -Cloud all`, reversível com `-Mode Off`): os três ficheiros
  `*-private-env` estão no host e o front `sim-k8s-front` recusa os três hostnames com **444**. O item 6 mede
  `private_no_route` nas três.
* **A regra de pinagem por digest está fechada** (`364f499c`, mergeado em `4f19bbb1`): em `test_vps02_units.py` as
  imagens que o deploy constrói exigem `:__SIM_TAG__` e as que só consome exigem `@sha256:`. As três units
  `sim-agent-*` passam com o digest `sha256:286532cf...dbd526`.
* **A descoberta de serviço do Azure não emite mais avisos.** O backend traz `azure-mgmt-web` 11.1.0 e
  `azure-mgmt-containerservice` 41.9.0, e os gates de api-version do `azure-sim` (PR #41, imagem
  `ghcr.io/efcunha/simulador-azure-sim:52adbc7b`) aceitam a versão que esses clientes enviam: `2026-08-01` para os
  sites, `2026-09-01` para os clusters e `2026-08-01-preview` para o SQL. Medido dentro do container: **59 serviços
  descobertos** (8 `azure_aks`, 24 `azure_app_service`, 27 `azure_sql_database`) e **0** avisos
  `azure_*_discovery_failed` no log.

**O valor de referência do billing mudou por um facto externo, e a medição não o maquia.** O item 7 compara o custo
lido **dentro** da corrida: `318.8419` antes e `318.8419` depois — inalterado. O valor não é a referência `316.7180`
da corrida de 2026-12-20 22:51 UTC porque, **depois** dessa corrida, a ingestão do dia **2026-12-20** entrou na base:
**14 linhas** criadas entre `2026-12-21 02:00:28` e `02:00:33` UTC, somando **2.1239 USD**
(`collection_method=cur_last_known_allocation`, 13 linhas) mais uma linha `cur_unattributed` a `0.0000` — e
`318.8419 − 316.7180 = 2.1239`: a diferença é exactamente a ingestão do dia, nada mais.

## Addendum SIM-AG-2G (2026-12-21) — backend canónico do commit mergeado

A SIM-AG-2G fechou o resíduo R1: o PR #632 foi mergeado em `8e129a1b` e a HML passou a correr as sete units
CloudPilot na tag `8e129a1b-hml` — seis units de backend em
`ghcr.io/efcunha/cloudpilot-backend:8e129a1b-hml` (id `00b38ead5551…`) e `hml-frontend` em
`ghcr.io/efcunha/cloudpilot-frontend:8e129a1b-hml` (id `8db41f60ded7…`). O PR #635 trouxe os pins versionados
do `main` para a mesma tag: `Test-ArtexHmlAlignment.ps1` passou de `DRIFT (8)` a
`HML_ARTEX_ALIGNMENT: PASS (9 units, pins=main/manifest, healths=200)`.

O backend foi construído pelo `backend/Dockerfile` (stage final) num store separado com overlay nativo
(`/home/deploy/cp-build/r1/root`), comando
`podman build --format docker --build-arg APP_COMMIT=8e129a1b -t ghcr.io/efcunha/cloudpilot-backend:8e129a1b-hml -f backend/Dockerfile backend`
(`BUILD_EXIT=0`, 1000 s). A imagem foi transferida por `podman save` → `podman load` com o mesmo id
(`00b38ead55518e24fe8e940ef6e78bcc2970e0943ef79d88b60b7fbab1cf314c`) e o label
`org.opencontainers.image.revision=8e129a1b`; o sha256 do `app`+`migrations` (`.py`, sem `__pycache__`),
`fc5fdb8d5c1368df84a517c82b5253107fb7073241b5b7c95d996762deaccf7f`, é igual ao da árvore do commit. `alembic heads`
= `186_v186_merge_185_184_heads (head)` única. O frontend foi construído pelo `build-frontend-hml.ps1` com
`-CpTag 8e129a1b` a partir de um worktree limpo do commit. Antes do restart foi feito `pg_dump` (0600) para
`~/backups/hml-db-20261221-161325.sql.gz`.

Estado pós-deploy (2026-12-21T19:34Z): seis units de longa duração `healthy`; `hml-migrate` `Result=success`,
`ExecMainStatus=0`; `alembic current` = `186_v186_merge_185_184_heads (head) (mergepoint)`; `/health` 200
(`database=ok`, `redis=ok`); frontend 3020, embed 8091 e artex 8787 a 200; os três `sim-agent-*` e
`sim-agent-ingest` `active`.

A corrida M7 mutante repetida nessa imagem deu `FAILURES: 0`: `0 environment` PASS (fingerprint do runtime
igual antes/depois), billing `318.8419` antes = depois, três nuvens `access_mode=agent`/`private_no_route`,
0 tentativas directas, `state=revoked in <60s`, `403 agent_cluster_mismatch`, `stale`→`online`;
`MemAvailable=26110 MiB`.

Nota: durante o build canónico o healthcheck das units antigas degradou com `unable to find user root` (o mesmo
incidente medido pela sessão anterior); os containers foram recriados pelas units repontadas e ficaram `healthy`.
