# Marketing Data Warehouse & ETL

A reusable multi-tenant marketing analytics warehouse and ETL service built with FastAPI, PostgreSQL 16, SQLAlchemy, Alembic, and APScheduler. It consolidates synthetic advertising and CRM performance data, calculates first-touch and last-touch attribution via PostgreSQL materialized views, and synchronizes aggregated campaign metrics with the **Signalboard** (`client-analytics-portal`) reporting portal.

> All seeded workspaces, campaigns, CRM contacts/deals, and metrics are **synthetic** demonstration data. Live Google Ads, Meta Ads, and CRM API connectors will be implemented in a separate project.

![Admin Dashboard](docs/screenshots/admin-dashboard.png)

## Architecture

- **Web & API (`app/main.py`)**: FastAPI + Jinja2 admin UI on port `3005`, APScheduler for periodic synthetic ETL and portal sync.
- **Warehouse Schema (`app/models.py`, `alembic/versions/001_initial_schema.py`)**: 12 normalized tables (`client_workspaces`, `advertising_platforms`, `advertising_accounts`, `campaigns`, `daily_campaign_performance`, `lead_sources`, `crm_contacts`, `crm_deals`, `conversion_events`, `attribution_records`, `etl_execution_history`, `data_validation_errors`).
- **Attribution (`app/attribution.py`)**: 7 PostgreSQL materialized views (`mv_daily_campaign_performance`, `mv_channel_performance`, `mv_client_performance`, `mv_lead_to_conversion`, `mv_first_touch_attribution`, `mv_last_touch_attribution`, `mv_revenue_attribution`).
- **ETL (`app/etl.py`)**: CSV, JSON, and synthetic adapters with Pydantic validation, SHA-256 `record_hash` duplicate prevention, and invalid-row quarantine.
- **Portal Sync (`app/portal_sync.py`)**: Syncs `mv_daily_campaign_performance` to Signalboard `POST /api/import` using `x-api-key` authentication and exponential-backoff retries.

## Quick Start

```bash
cp .env.example .env
# Set PORTAL_IMPORT_API_KEY in .env if syncing with Signalboard
docker compose up -d --build
docker compose exec -T app alembic upgrade head
docker compose exec -T app python -m app.seed
```

Visit **http://localhost:3005**.

To stop:

```bash
docker compose down
```

## API Endpoints

- `GET /health` — Service and PostgreSQL health check.
- `GET /` — Web administration interface.
- `POST /api/etl/csv` — Ingest CSV file or `csv_text`.
- `POST /api/etl/json` — Ingest JSON array of campaign metric records.
- `POST /api/etl/synthetic` — Trigger synthetic incremental adapter.
- `POST /api/attribution/refresh` — Recalculate attribution and refresh all 7 materialized views.
- `POST /api/portal/sync` — Synchronize aggregated metrics to Signalboard `/api/import`.
- `GET /api/attribution/summary` — Query `mv_client_performance` and `mv_revenue_attribution`.
- `GET /api/etl/history` — View recent ETL executions and quarantined validation errors.

## Testing

```bash
docker compose exec -T app pytest -v
docker compose exec -T app python scripts/verify_deployment.py http://localhost:3005
```

## Known Limitations

- Uses synthetic data only; live Google Ads, Meta Ads, LinkedIn Ads, and CRM connectors are not implemented.
- Admin UI uses HTTP Basic Auth (`ADMIN_USERNAME` / `ADMIN_PASSWORD`) with per-IP rate limiting; place behind HTTPS (e.g., reverse proxy) before exposing externally.
- No open-source license selected; all rights reserved by the owner.
