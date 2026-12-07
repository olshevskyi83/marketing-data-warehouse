#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"
PG_HOST="${PG_HOST:-localhost}"
PG_PORT="${PG_PORT:-5433}"
PG_USER="${POSTGRES_USER:-warehouse}"
PG_DB="${POSTGRES_DB:-warehouse}"
export PGPASSWORD="${POSTGRES_PASSWORD:-warehouse_local}"

mkdir -p "$BACKUP_DIR"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/warehouse_${TS}.sql"

pg_dump -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" --clean --if-exists > "$OUT_FILE"

# Prune backups older than RETENTION_DAYS
find "$BACKUP_DIR" -name "warehouse_*.sql" -type f -mtime +"$RETENTION_DAYS" -delete || true

echo "{\"timestamp\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"event\":\"db_backup\",\"file\":\"${OUT_FILE}\",\"bytes\":$(wc -c < "$OUT_FILE")}"
