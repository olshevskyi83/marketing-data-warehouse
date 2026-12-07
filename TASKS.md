# TASKS.md

## Completed (MVP & Stabilization)
- [x] Normalized 12-table PostgreSQL schema + Alembic migration (`001_initial_schema`)
- [x] 7 PostgreSQL materialized views for performance, funnel, and attribution
- [x] 95-day synthetic data generator for 3 workspaces (`northstar`, `aperture`, `summit`)
- [x] CSV, JSON, and synthetic ETL pipelines with duplicate prevention & quarantine
- [x] Signalboard `/api/import` synchronization with `429` / `Retry-After` handling & structured logging
- [x] Lightweight Jinja2 web admin interface on port `3005` with HTTP Basic Auth & rate limiting
- [x] Backup & isolated restoration verification scripts + configurable daily backup job
- [x] Isolated `warehouse_net` Docker network (PostgreSQL not published to host by default)
- [x] Pytest suite & deployment verification script

## Deferred (Post-MVP)
- [ ] Live Google Ads, Meta Ads, LinkedIn Ads, and CRM OAuth connectors
- [ ] Admin UI authentication
