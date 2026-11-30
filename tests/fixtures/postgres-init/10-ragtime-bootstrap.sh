#!/usr/bin/env bash
set -euo pipefail

: "${POSTGRES_DB:?POSTGRES_DB must be set.}"
: "${RAGTIME_POSTGRES_OWNER:?RAGTIME_POSTGRES_OWNER must be set.}"
: "${RAGTIME_POSTGRES_OWNER_PASSWORD:?RAGTIME_POSTGRES_OWNER_PASSWORD must be set.}"
: "${RAGTIME_POSTGRES_APP_USER:?RAGTIME_POSTGRES_APP_USER must be set.}"
: "${RAGTIME_POSTGRES_APP_PASSWORD:?RAGTIME_POSTGRES_APP_PASSWORD must be set.}"

bootstrap_user="${POSTGRES_USER:-postgres}"
init_dir="$(dirname -- "${BASH_SOURCE[0]}")"
if [[ "${RAGTIME_POSTGRES_OWNER}" == "${bootstrap_user}" \
    || "${RAGTIME_POSTGRES_APP_USER}" == "${bootstrap_user}" \
    || "${RAGTIME_POSTGRES_APP_USER}" == "${RAGTIME_POSTGRES_OWNER}" ]]; then
    echo "PostgreSQL bootstrap, owner, and application roles must be distinct." >&2
    exit 64
fi

psql \
    --set=ON_ERROR_STOP=1 \
    --username "${bootstrap_user}" \
    --dbname postgres \
    --set=database_name="${POSTGRES_DB}" \
    --set=owner_name="${RAGTIME_POSTGRES_OWNER}" \
    --set=owner_password="${RAGTIME_POSTGRES_OWNER_PASSWORD}" \
    --set=app_name="${RAGTIME_POSTGRES_APP_USER}" \
    --set=app_password="${RAGTIME_POSTGRES_APP_PASSWORD}" \
    --set=roles_sql="${init_dir}/ragtime-roles.sql.inc" \
    --set=grants_sql="${init_dir}/ragtime-grants.sql.inc" <<'SQL'
-- Capture settings without printing their values, including passwords.
SELECT set_config('ragtime.bootstrap.database_name', :'database_name', false) AS database_name,
       set_config('ragtime.bootstrap.owner_name', :'owner_name', false) AS owner_name,
       set_config('ragtime.bootstrap.owner_password', :'owner_password', false) AS owner_password,
       set_config('ragtime.bootstrap.app_name', :'app_name', false) AS app_name,
       set_config('ragtime.bootstrap.app_password', :'app_password', false) AS app_password
\gset
\i :roles_sql

SELECT format('CREATE DATABASE %I OWNER %I', :'database_name', :'owner_name')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'database_name')
\gexec
SELECT format('ALTER DATABASE %I OWNER TO %I', :'database_name', :'owner_name')
\gexec

\i :grants_sql
SQL

psql \
    --set=ON_ERROR_STOP=1 \
    --username "${bootstrap_user}" \
    --dbname "${POSTGRES_DB}" \
    --command "CREATE EXTENSION IF NOT EXISTS pg_stat_statements;"
