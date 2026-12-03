#!/bin/sh
# First-start initialisation of the HML Postgres (docker-entrypoint-initdb.d, runs once on an
# empty data directory). Creates the app role (RLS, non-superuser; migration 003 grants to it)
# and the Infisical role + database. Passwords come from hml-postgres.env, never from this file.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE ROLE cloudpilot_app LOGIN PASSWORD '${APP_ROLE_PASSWORD}';
GRANT ALL PRIVILEGES ON DATABASE ${POSTGRES_DB} TO cloudpilot_app;
GRANT ALL ON SCHEMA public TO cloudpilot_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO cloudpilot_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO cloudpilot_app;
CREATE ROLE infisical LOGIN PASSWORD '${INFISICAL_DB_PASSWORD}';
CREATE DATABASE infisical_hml OWNER infisical;
SQL
