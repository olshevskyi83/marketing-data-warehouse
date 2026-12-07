# DEPLOYMENT.md

## Local Docker Compose Deployment

1. Copy `.env.example` to `.env` and configure `PORTAL_URL` and `PORTAL_IMPORT_API_KEY`.
2. Start PostgreSQL (port `5433`) and FastAPI (port `3005`):
   ```bash
   docker compose up -d --build
   ```
3. Run migrations and seed synthetic data:
   ```bash
   docker compose exec -T app alembic upgrade head
   docker compose exec -T app python -m app.seed
   ```
4. Verify deployment:
   ```bash
   docker compose exec -T app python scripts/verify_deployment.py http://localhost:3005
   ```

## Backup & Restoration

Create a timestamped SQL dump (with configurable `BACKUP_RETENTION_DAYS`):
```bash
docker compose exec -T -e PG_HOST=db -e PG_PORT=5432 app bash scripts/backup.sh
```

Verify restoration into an isolated temporary database:
```bash
docker compose exec -T -e PG_HOST=db -e PG_PORT=5432 app bash scripts/restore.sh /app/backups/<dump_file>.sql
```
