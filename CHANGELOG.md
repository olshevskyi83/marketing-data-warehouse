# CHANGELOG.md

## [1.1.0-rc1] - 2026-12-07 (CRM Ingestion Extension)
### Added
- Added `POST /api/etl/crm` endpoint and `ingest_crm` pipeline for idempotent, tenant-isolated ingestion of normalized CRM contacts, deals, deal stages, lead sources, and attribution tags, triggering automatic attribution recalculation and materialized view refresh.
- Added `test_crm_ingestion_and_tenant_isolation` regression test.

## [1.0.1] - 2026-12-07 (Stabilization & Release Readiness)
### Fixed
- Added `HTTP 429` + `Retry-After` handling and bounded exponential backoff to `app/portal_sync.py`.
- Added `threading.Lock` around scheduled ETL, portal sync, and backup jobs to prevent overlapping runs.
- Replaced `"unknown"` `git_commit` with build-time `GIT_COMMIT` arg in `Dockerfile` and `docker-compose.yml`.

### Security & Deployment
- Added environment-based HTTP Basic Auth (`ADMIN_USERNAME`, `ADMIN_PASSWORD`) with `secrets.compare_digest` and per-IP rate limiting (`429`) for `/` and `/api/*`.
- Removed default host port binding for PostgreSQL (`db` is isolated on `warehouse_net`).
- Added configurable daily backup scheduling (`ENABLE_DAILY_BACKUP`, `BACKUP_CRON_HOUR`).

## [1.0.0] - 2026-12-07
- Initial MVP release of `marketing-data-warehouse`.
- Implemented 12-table PostgreSQL schema, 7 materialized views, 95-day synthetic seed, CSV/JSON/synthetic ETL pipelines, Signalboard portal sync, Jinja2 admin UI, structured JSON logging, backup/restore verification, and Pytest suite.
