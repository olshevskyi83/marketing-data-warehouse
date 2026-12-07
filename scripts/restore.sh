#!/usr/bin/env bash
set -euo pipefail

DUMP_FILE="${1:?Usage: restore.sh <path-to-sql-dump>}"
PG_HOST="${PG_HOST:-localhost}"
PG_PORT="${PG_PORT:-5433}"
PG_USER="${POSTGRES_USER:-warehouse}"
SOURCE_DB="${POSTGRES_DB:-warehouse}"
VERIFY_DB="${VERIFY_DB:-warehouse_restore_verify}"
export PGPASSWORD="${POSTGRES_PASSWORD:-warehouse_local}"

psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d postgres -c "DROP DATABASE IF EXISTS ${VERIFY_DB};" >/dev/null
psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d postgres -c "CREATE DATABASE ${VERIFY_DB};" >/dev/null

grep -v '^SET transaction_timeout' "$DUMP_FILE" | psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$VERIFY_DB" -v ON_ERROR_STOP=1 >/dev/null

SRC_COUNTS=$(psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$SOURCE_DB" -t -A -c "SELECT (SELECT COUNT(*) FROM client_workspaces),(SELECT COUNT(*) FROM campaigns),(SELECT COUNT(*) FROM daily_campaign_performance),(SELECT COUNT(*) FROM crm_contacts),(SELECT COUNT(*) FROM crm_deals);")
DST_COUNTS=$(psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$VERIFY_DB" -t -A -c "SELECT (SELECT COUNT(*) FROM client_workspaces),(SELECT COUNT(*) FROM campaigns),(SELECT COUNT(*) FROM daily_campaign_performance),(SELECT COUNT(*) FROM crm_contacts),(SELECT COUNT(*) FROM crm_deals);")

psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d postgres -c "DROP DATABASE IF EXISTS ${VERIFY_DB};" >/dev/null

if [ "$SRC_COUNTS" != "$DST_COUNTS" ]; then
  echo "{\"event\":\"db_restore_verify\",\"status\":\"mismatch\",\"source\":\"${SRC_COUNTS}\",\"restored\":\"${DST_COUNTS}\"}" >&2
  exit 1
fi

echo "{\"timestamp\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"event\":\"db_restore_verify\",\"status\":\"verified\",\"counts\":\"${DST_COUNTS}\"}"
