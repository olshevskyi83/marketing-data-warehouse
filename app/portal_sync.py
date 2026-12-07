import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_config import get_logger
from app.models import EtlExecutionHistory


def sync_to_portal(
    db: Session,
    days_back: int = 30,
    workspace_slug: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Synchronize aggregated daily campaign performance to Signalboard /api/import."""
    settings = get_settings()
    execution_id = f"sync-{uuid.uuid4().hex[:12]}"
    start = time.monotonic()
    logger = get_logger()

    if not settings.portal_import_api_key:
        logger.warning(
            "Portal sync skipped: PORTAL_IMPORT_API_KEY is not configured",
            extra={"event": "portal_sync_skipped", "execution_id": execution_id},
        )
        return {
            "execution_id": execution_id,
            "status": "skipped",
            "reason": "PORTAL_IMPORT_API_KEY not configured",
            "synced": 0,
            "failed": 0,
        }

    cutoff = date.today() - timedelta(days=days_back - 1)
    sql = """
        SELECT workspace_slug, campaign_name, channel, metric_date,
               spend::float, revenue::float, impressions, clicks, conversions
        FROM mv_daily_campaign_performance
        WHERE metric_date >= :cutoff
    """
    params: dict[str, Any] = {"cutoff": cutoff}
    if workspace_slug:
        sql += " AND workspace_slug = :ws"
        params["ws"] = workspace_slug
    sql += " ORDER BY metric_date, workspace_slug, campaign_name"

    rows = db.execute(text(sql), params).mappings().all()

    history = EtlExecutionHistory(
        execution_id=execution_id,
        pipeline_name="portal_sync",
        source_type="portal_sync",
        status="running",
        records_read=len(rows),
    )
    db.add(history)
    db.commit()

    synced = 0
    failed = 0
    last_error: str | None = None
    endpoint = f"{settings.portal_url.rstrip('/')}/api/import"
    headers = {"x-api-key": settings.portal_import_api_key, "Content-Type": "application/json"}

    client_kwargs: dict[str, Any] = {"timeout": 10.0}
    if transport is not None:
        client_kwargs["transport"] = transport

    with httpx.Client(**client_kwargs) as client:
        for r in rows:
            payload = {
                "tenantSlug": r["workspace_slug"],
                "campaign": r["campaign_name"],
                "channel": r["channel"],
                "date": r["metric_date"].isoformat(),
                "spend": float(r["spend"]),
                "revenue": float(r["revenue"]),
                "impressions": int(r["impressions"]),
                "clicks": int(r["clicks"]),
                "conversions": int(r["conversions"]),
            }
            ok = False
            for attempt in range(5):
                try:
                    resp = client.post(endpoint, json=payload, headers=headers)
                    if resp.status_code == 200:
                        ok = True
                        break
                    last_error = f"HTTP {resp.status_code}"
                    if resp.status_code == 429:
                        retry_after = resp.headers.get("retry-after")
                        delay = min(max(float(retry_after), 1.0), 65.0) if retry_after and retry_after.replace(".", "", 1).isdigit() else min(2.0 * (2**attempt), 30.0)
                        time.sleep(delay)
                        continue
                    if resp.status_code < 500:
                        break
                except httpx.HTTPError as exc:
                    last_error = str(exc)
                time.sleep(min(0.5 * (2**attempt), 15.0))

            if ok:
                synced += 1
            else:
                failed += 1

    history.records_inserted = synced
    history.records_invalid = failed
    history.status = "success" if failed == 0 else ("partial" if synced > 0 else "failed")
    history.error_message = last_error[:500] if last_error and failed > 0 else None
    history.finished_at = datetime.now(timezone.utc)
    db.commit()

    duration_ms = round((time.monotonic() - start) * 1000, 2)
    result = {
        "execution_id": execution_id,
        "status": history.status,
        "records_read": len(rows),
        "synced": synced,
        "failed": failed,
        "duration_ms": duration_ms,
    }
    logger.info(
        "Portal synchronization completed",
        extra={"event": "portal_sync", "execution_id": execution_id, "duration_ms": duration_ms, "details": result},
    )
    return result
