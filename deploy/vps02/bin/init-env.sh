#!/bin/sh
# Run ON vps-02 as user `deploy` (deploy.ps1 -InitEnv pipes it over ssh). Creates the HML env
# files with random secrets generated here, mode 600. Existing files are never overwritten
# (a new ENCRYPTION_KEY would orphan everything Infisical already encrypted). Prints file
# names only, never a value.
set -eu
umask 077
BASE="$HOME/.config/cloudpilot-hml"
ENV="$BASE/env"
mkdir -p "$ENV" "$BASE/tls" "$BASE/ca" "$BASE/bin" "$BASE/nginx" "$BASE/postgres-init"
chmod 700 "$BASE" "$ENV" "$BASE/tls"
# /certs is a bind mount of $BASE/ca and hml-worker/hml-beat read ca-bundle.pem as uid 100
# (setpriv). The CA bundle is public, so keep the directory traversable; with 0700 requests
# fails "Could not find a suitable TLS CA certificate bundle" (measured on vps-02, 2026-12-23).
chmod 755 "$BASE/ca"

rand_alnum() { openssl rand -base64 36 | tr -d '/+=\n' | cut -c1-32; }
rand_hex() { openssl rand -hex "$1"; }

write_once() { # name, content on stdin
  if [ -e "$ENV/$1" ]; then
    echo "keep   $1 (exists)"
    cat >/dev/null
  else
    cat >"$ENV/$1"
    chmod 600 "$ENV/$1"
    echo "create $1"
  fi
}

# All-or-nothing: the secrets are generated together, so a partial set would desynchronize them.
present=0; total=0
for f in hml-postgres.env hml-redis.env hml-infisical.env hml-app.env sim.env; do
  total=$((total+1)); [ -e "$ENV/$f" ] && present=$((present+1))
done
if [ "$present" -ne 0 ] && [ "$present" -ne "$total" ]; then
  echo "error: partial env set in $ENV ($present of $total files); remove the leftovers or restore the rest, then re-run" >&2
  exit 1
fi
PG_PASS="$(rand_alnum)"; APP_PASS="$(rand_alnum)"; INF_DB_PASS="$(rand_alnum)"; REDIS_PASS="$(rand_alnum)"
write_once hml-postgres.env <<EOF
POSTGRES_USER=cloudpilot
POSTGRES_PASSWORD=${PG_PASS}
POSTGRES_DB=cloudpilot_hml
PGDATA=/var/lib/postgresql/data/pgdata
APP_ROLE_PASSWORD=${APP_PASS}
INFISICAL_DB_PASSWORD=${INF_DB_PASS}
EOF

write_once hml-redis.env <<EOF
REDIS_PASSWORD=${REDIS_PASS}
EOF

write_once hml-infisical.env <<EOF
AUTH_SECRET=$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n')
ENCRYPTION_KEY=$(rand_hex 16)
DB_CONNECTION_URI=postgresql://infisical:${INF_DB_PASS}@postgres:5432/infisical_hml?schema=public
REDIS_URL=redis://:${REDIS_PASS}@redis:6379
SITE_URL=http://infisical:8230
HOST=0.0.0.0
PORT=8230
TELEMETRY_ENABLED=false
EOF

# Values that only exist after the Infisical project/identity/KMS key are created (README,
# "Infisical bootstrap") stay empty here; fill them with `deploy.ps1 -SetInfisical`.
write_once hml-app.env <<EOF
# ENVIRONMENT is a closed Literal in config.py (development|staging|production|test): HML is staging.
ENVIRONMENT=staging
DEBUG=false
LOG_LEVEL=INFO
DATABASE_URL=postgresql+asyncpg://cloudpilot:${PG_PASS}@postgres:5432/cloudpilot_hml
DATABASE_URL_SYNC=postgresql+psycopg2://cloudpilot:${PG_PASS}@postgres:5432/cloudpilot_hml
APP_DATABASE_URL=postgresql+asyncpg://cloudpilot_app:${APP_PASS}@postgres:5432/cloudpilot_hml
REDIS_URL=redis://:${REDIS_PASS}@redis:6379/0
CELERY_BROKER_URL=redis://:${REDIS_PASS}@redis:6379/1
CELERY_RESULT_BACKEND=redis://:${REDIS_PASS}@redis:6379/2
AUTOMATION_RUN_QUEUE=default
SECRET_KEY=$(rand_hex 32)
ENCRYPTION_KEY=$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())' 2>/dev/null || openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n')
ALLOWED_ORIGINS=["http://localhost:3020","http://127.0.0.1:3020"]
FRONTEND_URL=http://localhost:3020
PASSWORD_RESET_URL=http://localhost:3020/reset-password
ALLOW_PUBLIC_SIGNUP=false
ADMIN_BOOTSTRAP_EMAIL=admin@cloudpilot.io
ADMIN_BOOTSTRAP_NAME=HML Admin
ADMIN_BOOTSTRAP_SECRET=$(rand_alnum)
ADMIN_BOOTSTRAP_WORKSPACE=CloudPilot HML
INFISICAL_URL=http://infisical:8230
INFISICAL_CLIENT_ID=
INFISICAL_CLIENT_SECRET=
INFISICAL_PROJECT_ID=
INFISICAL_KEY_ID=
INFISICAL_KEY_NAME=cloudpilot-credential-key
INFISICAL_BOOTSTRAP_ENABLED=false
SINGLE_FLIGHT_BACKEND=redis
PERF_SERVER_TIMING_ENABLED=1
K8S_PROMETHEUS_URL=https://opencost.synthetic-clouds.test
OTEL_ENABLED=false
APPSEC_SCAN_ENABLED=false
CIP_MASTER_KILL=true
OPENOPS_ACTIONS_MASTER_KILL=true
OPENOPS_REAL_ACTIONS_ENABLED=false
ANTHROPIC_API_KEY=
CLAUDE_API_KEY=
GEMINI_API_KEY=
SMTP_HOST=
SLACK_WEBHOOK_URL=
TEAMS_WEBHOOK_URL=
# COST_SYNC_CRON_HOUR is UTC (config.py). Delivery is 12:00 BRT = 15:00 UTC; ingest 3 h later.
# Re-tune after timing one real delivery (design 7).
COST_SYNC_CRON_HOUR=18
EOF

write_once sim.env <<EOF
SEED=123
PROFILE=small
GCP_PROFILE=small
AWS_PROFILE=medium
CURRENCY=USD
AGREEMENT=mca
EXPORTS=focus
FORMAT=csv,parquet
SCHEDULE=one-time
LATENCY_HOURS=4
MAX_ROWS_PER_PART=1000000
BLOB_CONTAINER=exports
ROOT_DIRECTORY=cost-exports
API_PAGE_SIZE=1000
WINDOW_DAYS=
EOF
# Kubernetes FinOps flags of the HML CloudPilot (FEAT-005). hml-app.env is write-once (a new secret would orphan
# Infisical), so these keys are APPENDED to an existing file when absent and never rewritten. Names and defaults
# confirmed against backend/app/config.py of the CloudPilot checkout on 2026-12-04: every K8S_FINOPS_* flag below
# defaults to False there; CUR_RESOURCE_LEVEL_ENABLED defaults to True and is set explicitly because
# cur_cluster_cost.py attributes cost to a cluster only with it. The lifecycle allowlist names the seeded EKS
# cluster by its native id (the canonical cluster id), nothing else is allowed to receive a write.
ensure_var() { # file key value
  if grep -q "^$2=" "$ENV/$1"; then echo "keep   $1 $2"; else printf '%s=%s\n' "$2" "$3" >>"$ENV/$1"; echo "add    $1 $2"; fi
}
ensure_var hml-app.env K8S_FINOPS_ADDONS_ENABLED true
ensure_var hml-app.env K8S_FINOPS_MANAGEMENT_ACTIONS_ENABLED true
ensure_var hml-app.env K8S_FINOPS_RIGHTSIZING_ACTIONS_ENABLED true
ensure_var hml-app.env K8S_FINOPS_DECISION_ACTIONS_ENABLED true
ensure_var hml-app.env K8S_FINOPS_CHARGEBACK_EXPORT_ENABLED true
# K8S_FINOPS_ADDON_LIFECYCLE_ENABLED stays OFF (CloudPilot default): aws-sim has no DescribeAddonVersions/CreateAddon/UpdateAddon
# (documented limit 12 in docs/k8s-kwok-clusters.md), so enabling it would only surface errors in the Nodes tab.
# Enable it, together with the allowlist below, only after those EKS actions are implemented and covered by a contract test.
# ensure_var hml-app.env K8S_FINOPS_ADDON_LIFECYCLE_ENABLED true
# ensure_var hml-app.env K8S_FINOPS_ADDON_LIFECYCLE_ALLOWED_CLUSTERS '["arn:aws:eks:us-east-1:911368690069:cluster/eks-cluster-0171"]'
ensure_var hml-app.env K8S_POWER_SCHEDULES_ENABLED true
ensure_var hml-app.env CUR_RESOURCE_LEVEL_ENABLED true
# FEAT-006: the private-cluster SSM path reads through the shared document aws-sim serves (owner = the HML AWS account).
ensure_var hml-app.env K8S_OPS_SSM_DOCUMENT_NAME cloudpilot-k8s-read
ensure_var hml-app.env K8S_OPS_SSM_DOCUMENT_OWNER_ACCOUNT 911368690069
echo "done: values were generated on this host and not printed"
