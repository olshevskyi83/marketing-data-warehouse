import json
import subprocess
import uuid
from contextlib import asynccontextmanager
from threading import Lock
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc, func, select, text
from sqlalchemy.orm import Session

from app.attribution import recalculate_attribution, refresh_materialized_views
from app.config import get_settings
from app.db import SessionLocal, check_db_health, get_db
from app.etl import ingest_crm, ingest_csv, ingest_json, ingest_synthetic_incremental
from app.logging_config import get_logger, setup_logging
from app.models import (
    Campaign,
    ClientWorkspace,
    ConversionEvent,
    CrmContact,
    CrmDeal,
    DailyCampaignPerformance,
    DataValidationError,
    EtlExecutionHistory,
)
from app.portal_sync import sync_to_portal
from app.security import require_admin

scheduler = BackgroundScheduler(timezone="UTC")
_job_lock = Lock()


def _scheduled_etl() -> None:
    if not _job_lock.acquire(blocking=False):
        get_logger().warning("Skipping overlapping scheduled ETL job", extra={"event": "scheduler_skip", "details": {"job": "scheduled_etl"}})
        return
    try:
        with SessionLocal() as db:
            ingest_synthetic_incremental(db)
    finally:
        _job_lock.release()


def _scheduled_portal_sync() -> None:
    if not _job_lock.acquire(blocking=False):
        get_logger().warning("Skipping overlapping scheduled portal sync", extra={"event": "scheduler_skip", "details": {"job": "scheduled_portal_sync"}})
        return
    try:
        with SessionLocal() as db:
            sync_to_portal(db, days_back=7)
    finally:
        _job_lock.release()


def _scheduled_backup() -> None:
    if not _job_lock.acquire(blocking=False):
        return
    try:
        res = subprocess.run(["bash", "scripts/backup.sh"], capture_output=True, text=True, check=True)
        get_logger().info("Scheduled daily backup completed", extra={"event": "scheduled_backup", "details": {"output": res.stdout.strip()}})
    except Exception as exc:
        get_logger().error("Scheduled daily backup failed", extra={"event": "scheduled_backup_error", "details": {"error": str(exc)}})
    finally:
        _job_lock.release()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    logger = get_logger()
    settings = get_settings()
    logger.info(
        "Marketing Data Warehouse starting",
        extra={"event": "app_startup", "details": {"port": settings.app_port}},
    )
    if not scheduler.running:
        scheduler.add_job(_scheduled_etl, "interval", minutes=settings.etl_schedule_minutes, id="scheduled_etl", replace_existing=True)
        scheduler.add_job(_scheduled_portal_sync, "interval", minutes=settings.sync_schedule_minutes, id="scheduled_portal_sync", replace_existing=True)
        if settings.enable_daily_backup:
            scheduler.add_job(_scheduled_backup, "cron", hour=settings.backup_cron_hour, minute=0, id="scheduled_backup", replace_existing=True)
        scheduler.start()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)
    logger.info("Marketing Data Warehouse shutting down", extra={"event": "app_shutdown"})


app = FastAPI(title="Marketing Data Warehouse & ETL", version=get_settings().app_version, lifespan=lifespan)
templates = Jinja2Templates(directory="app/templates")


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    req_id = f"req-{uuid.uuid4().hex[:10]}"
    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response


@app.get("/health")
def health():
    settings = get_settings()
    db_ok = check_db_health()
    status_code = 200 if db_ok else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "healthy" if db_ok else "unhealthy",
            "database": "connected" if db_ok else "disconnected",
            "version": settings.app_version,
            "git_commit": settings.git_commit,
        },
    )


@app.get("/", response_class=HTMLResponse)
def admin_dashboard(request: Request, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    settings = get_settings()
    db_ok = check_db_health()

    counts = {
        "workspaces": db.scalar(select(func.count(ClientWorkspace.id))) or 0,
        "campaigns": db.scalar(select(func.count(Campaign.id))) or 0,
        "daily_performance": db.scalar(select(func.count(DailyCampaignPerformance.id))) or 0,
        "crm_contacts": db.scalar(select(func.count(CrmContact.id))) or 0,
        "crm_deals": db.scalar(select(func.count(CrmDeal.id))) or 0,
        "conversion_events": db.scalar(select(func.count(ConversionEvent.id))) or 0,
    }

    executions = db.scalars(select(EtlExecutionHistory).order_by(desc(EtlExecutionHistory.started_at)).limit(15)).all()
    val_errors = db.scalars(select(DataValidationError).order_by(desc(DataValidationError.created_at)).limit(15)).all()
    last_sync = db.scalar(
        select(EtlExecutionHistory)
        .where(EtlExecutionHistory.source_type == "portal_sync")
        .order_by(desc(EtlExecutionHistory.started_at))
        .limit(1)
    )

    client_perf = db.execute(text("SELECT * FROM mv_client_performance ORDER BY total_revenue DESC")).mappings().all()
    rev_attr = db.execute(text("SELECT * FROM mv_revenue_attribution ORDER BY total_spend DESC LIMIT 12")).mappings().all()

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "db_ok": db_ok,
            "version": settings.app_version,
            "portal_url": settings.portal_url,
            "portal_configured": bool(settings.portal_import_api_key),
            "counts": counts,
            "executions": executions,
            "val_errors": val_errors,
            "last_sync": last_sync,
            "client_perf": client_perf,
            "rev_attr": rev_attr,
        },
    )


@app.post("/api/etl/synthetic")
def run_synthetic_etl(redirect: bool = False, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    res = ingest_synthetic_incremental(db)
    if redirect:
        return RedirectResponse(url="/", status_code=303)
    return res


@app.post("/api/etl/csv")
async def run_csv_etl(
    file: UploadFile | None = File(default=None),
    csv_text: str | None = Form(default=None),
    redirect: bool = Form(default=False),
    _: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    content = csv_text
    if file is not None:
        raw = await file.read()
        content = raw.decode("utf-8")
    if not content or not content.strip():
        raise HTTPException(status_code=400, detail="CSV content is required")
    res = ingest_csv(db, content)
    if redirect:
        return RedirectResponse(url="/", status_code=303)
    return res


@app.post("/api/etl/json")
def run_json_etl(payload: list[dict[str, Any]], _: str = Depends(require_admin), db: Session = Depends(get_db)):
    return ingest_json(db, payload)


@app.post("/api/etl/crm")
def run_crm_etl(payload: dict[str, Any], _: str = Depends(require_admin), db: Session = Depends(get_db)):
    return ingest_crm(db, payload.get("contacts", []), payload.get("deals", []))


@app.post("/api/etl/json-form")
def run_json_form(json_text: str = Form(...), _: str = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        payload = json.loads(json_text)
        if not isinstance(payload, list):
            raise ValueError("JSON must be an array of records")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON: {exc}") from exc
    ingest_json(db, payload)
    return RedirectResponse(url="/", status_code=303)


@app.post("/api/attribution/refresh")
def run_attribution_refresh(redirect: bool = False, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    attr_res = recalculate_attribution(db)
    mv_res = refresh_materialized_views(db)
    if redirect:
        return RedirectResponse(url="/", status_code=303)
    return {"attribution": attr_res, "materialized_views": mv_res}


@app.post("/api/portal/sync")
def run_portal_sync(days_back: int = 30, redirect: bool = False, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    res = sync_to_portal(db, days_back=days_back)
    if redirect:
        return RedirectResponse(url="/", status_code=303)
    return res


@app.get("/api/attribution/summary")
def attribution_summary(workspace_slug: str | None = None, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    sql_clients = "SELECT * FROM mv_client_performance"
    sql_rev = "SELECT * FROM mv_revenue_attribution"
    params: dict[str, Any] = {}
    if workspace_slug:
        sql_clients += " WHERE workspace_slug = :ws"
        sql_rev += " WHERE workspace_slug = :ws"
        params["ws"] = workspace_slug
    clients = [dict(r) for r in db.execute(text(sql_clients), params).mappings().all()]
    campaigns = [dict(r) for r in db.execute(text(sql_rev), params).mappings().all()]
    return {"clients": clients, "campaigns": campaigns}


@app.get("/api/etl/history")
def etl_history(limit: int = 20, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    execs = db.scalars(select(EtlExecutionHistory).order_by(desc(EtlExecutionHistory.started_at)).limit(limit)).all()
    errors = db.scalars(select(DataValidationError).order_by(desc(DataValidationError.created_at)).limit(limit)).all()
    return {
        "executions": [
            {
                "execution_id": e.execution_id,
                "pipeline_name": e.pipeline_name,
                "source_type": e.source_type,
                "status": e.status,
                "records_read": e.records_read,
                "records_inserted": e.records_inserted,
                "records_updated": e.records_updated,
                "records_skipped_duplicate": e.records_skipped_duplicate,
                "records_invalid": e.records_invalid,
                "started_at": e.started_at.isoformat() if e.started_at else None,
            }
            for e in execs
        ],
        "validation_errors": [
            {
                "execution_id": v.execution_id,
                "source_type": v.source_type,
                "row_number": v.row_number,
                "error_reason": v.error_reason,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in errors
        ],
    }
