# AGENTS.md

Guidelines for coding agents working on `marketing-data-warehouse`.

- **Stack**: Python 3.12, FastAPI, PostgreSQL 16, SQLAlchemy 2.0, Alembic, APScheduler, Pytest, Docker Compose.
- **Commands**: `docker compose up -d --build`, `docker compose exec -T app alembic upgrade head`, `docker compose exec -T app python -m app.seed`, `docker compose exec -T app pytest -v`.
- **Invariants**:
  - Maintain strict `workspace_id` tenant isolation across all tables and materialized views.
  - Keep ETL ingestion idempotent via `record_hash` and `uq_daily_perf_ws_camp_date`.
  - Quarantine invalid rows in `data_validation_errors` without aborting valid rows.
  - Never commit `.env`, `logs/`, `backups/`, or real credentials.
