# Env files (names only)

Nothing in this directory is a secret and no env file is versioned. The real files live on
vps-02 in `/home/deploy/.config/cloudpilot-hml/env/` (mode 600) and are created by
`bin/init-env.sh`, which generates every secret on the host and prints no value.

| File | Read by | Keys |
|---|---|---|
| `sim.env` | `sim-azure`, `sim-render`, `sim-generate` | `SEED`, `PROFILE`, `GCP_PROFILE`, `AWS_PROFILE`, `CURRENCY`, `AGREEMENT`, `EXPORTS`, `FORMAT`, `SCHEDULE`, `LATENCY_HOURS`, `MAX_ROWS_PER_PART`, `BLOB_CONTAINER`, `ROOT_DIRECTORY`, `API_PAGE_SIZE`, `WINDOW_DAYS` |
| `hml-postgres.env` | `hml-postgres` | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `PGDATA`, `APP_ROLE_PASSWORD`, `INFISICAL_DB_PASSWORD` |
| `hml-redis.env` | `hml-redis` | `REDIS_PASSWORD` |
| `hml-infisical.env` | `hml-infisical` | `AUTH_SECRET`, `ENCRYPTION_KEY`, `DB_CONNECTION_URI`, `REDIS_URL`, `SITE_URL`, `HOST`, `PORT`, `TELEMETRY_ENABLED` |
| `hml-app.env` | `hml-migrate`, `hml-backend`, `hml-worker`, `hml-beat` | production `app.env` schema with `ENVIRONMENT=staging` (the closed `Literal`), own datastores, the HML origin (`http://localhost:3020` through the SSH tunnel) and every outbound integration off |

The admin password key is `ADMIN_BOOTSTRAP_SECRET` (the name the production template
`app.env.tmpl` and `backend/scripts/create_admin_user.py --from-env` use).
