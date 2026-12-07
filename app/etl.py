import csv
import hashlib
import io
import time
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.attribution import refresh_materialized_views
from app.logging_config import get_logger
from app.models import (
    AdvertisingAccount,
    AdvertisingPlatform,
    Campaign,
    ClientWorkspace,
    DailyCampaignPerformance,
    DataValidationError,
    EtlExecutionHistory,
)


class CampaignMetricRow(BaseModel):
    workspace_slug: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9-]+$")
    platform_code: str = Field(pattern=r"^(google_ads|meta_ads|linkedin_ads)$")
    campaign_name: str = Field(min_length=1, max_length=160)
    external_campaign_id: str | None = Field(default=None, max_length=128)
    metric_date: date
    spend: Decimal = Field(ge=0)
    revenue: Decimal = Field(ge=0)
    impressions: int = Field(ge=0)
    clicks: int = Field(ge=0)
    conversions: int = Field(ge=0)

    @field_validator("metric_date", mode="before")
    @classmethod
    def parse_date(cls, v: Any) -> Any:
        if isinstance(v, date):
            return v
        if isinstance(v, str):
            return date.fromisoformat(v.strip())
        raise ValueError("Invalid date")


def _compute_hash(row: CampaignMetricRow) -> str:
    ext = row.external_campaign_id or row.campaign_name.lower().replace(" ", "-")
    raw = (
        f"{row.workspace_slug}|{row.platform_code}|{ext}|{row.metric_date.isoformat()}|"
        f"{row.spend:.2f}|{row.revenue:.2f}|{row.impressions}|{row.clicks}|{row.conversions}"
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _get_or_create_campaign(
    db: Session, workspace_id: int, platform_id: int, ext_id: str, name: str
) -> Campaign:
    camp = db.scalar(
        select(Campaign).where(
            Campaign.workspace_id == workspace_id,
            Campaign.platform_id == platform_id,
            Campaign.external_campaign_id == ext_id,
        )
    )
    if camp:
        return camp

    acct = db.scalar(
        select(AdvertisingAccount).where(
            AdvertisingAccount.workspace_id == workspace_id,
            AdvertisingAccount.platform_id == platform_id,
        )
    )
    if not acct:
        acct = AdvertisingAccount(
            workspace_id=workspace_id,
            platform_id=platform_id,
            external_account_id=f"etl-{workspace_id}-{platform_id}",
            account_name="ETL Account",
            is_synthetic=True,
        )
        db.add(acct)
        db.flush()

    camp = Campaign(
        workspace_id=workspace_id,
        platform_id=platform_id,
        account_id=acct.id,
        external_campaign_id=ext_id,
        name=name,
        status="Active",
        is_synthetic=True,
    )
    db.add(camp)
    db.flush()
    return camp


def process_records(
    db: Session,
    records: list[dict[str, Any]],
    source_type: str,
    pipeline_name: str = "campaign_metrics_etl",
    refresh_views: bool = True,
) -> dict[str, Any]:
    execution_id = f"exec-{uuid.uuid4().hex[:12]}"
    start = time.monotonic()
    logger = get_logger()

    history = EtlExecutionHistory(
        execution_id=execution_id,
        pipeline_name=pipeline_name,
        source_type=source_type,
        status="running",
        records_read=len(records),
    )
    db.add(history)
    db.commit()

    workspaces = {w.slug: w for w in db.scalars(select(ClientWorkspace)).all()}
    platforms = {p.code: p for p in db.scalars(select(AdvertisingPlatform)).all()}

    inserted = 0
    updated = 0
    skipped = 0
    invalid = 0

    try:
        for idx, raw in enumerate(records, start=1):
            try:
                row = CampaignMetricRow.model_validate(raw)
            except ValidationError as exc:
                invalid += 1
                db.add(
                    DataValidationError(
                        execution_id=execution_id,
                        source_type=source_type,
                        row_number=idx,
                        error_reason=str(exc.errors()[0].get("msg", "Validation error"))[:255],
                        raw_payload={k: str(v) for k, v in raw.items()},
                    )
                )
                continue

            ws = workspaces.get(row.workspace_slug)
            if not ws:
                invalid += 1
                db.add(
                    DataValidationError(
                        execution_id=execution_id,
                        source_type=source_type,
                        row_number=idx,
                        error_reason=f"Unknown workspace_slug: {row.workspace_slug}",
                        raw_payload={k: str(v) for k, v in raw.items()},
                    )
                )
                continue

            plat = platforms.get(row.platform_code)
            if not plat:
                invalid += 1
                db.add(
                    DataValidationError(
                        execution_id=execution_id,
                        source_type=source_type,
                        row_number=idx,
                        error_reason=f"Unknown platform_code: {row.platform_code}",
                        raw_payload={k: str(v) for k, v in raw.items()},
                    )
                )
                continue

            ext_camp_id = row.external_campaign_id or f"etl-{row.workspace_slug}-{row.platform_code}-{row.campaign_name.lower().replace(' ', '-')[:40]}"
            camp = _get_or_create_campaign(db, ws.id, plat.id, ext_camp_id, row.campaign_name)
            rec_hash = _compute_hash(row)

            existing = db.scalar(
                select(DailyCampaignPerformance).where(
                    DailyCampaignPerformance.workspace_id == ws.id,
                    DailyCampaignPerformance.campaign_id == camp.id,
                    DailyCampaignPerformance.metric_date == row.metric_date,
                )
            )
            if existing and existing.record_hash == rec_hash:
                skipped += 1
                continue

            stmt = insert(DailyCampaignPerformance).values(
                workspace_id=ws.id,
                campaign_id=camp.id,
                metric_date=row.metric_date,
                spend=row.spend,
                revenue=row.revenue,
                impressions=row.impressions,
                clicks=row.clicks,
                conversions=row.conversions,
                source_system=source_type,
                record_hash=rec_hash,
                is_synthetic=True,
            )
            stmt = stmt.on_conflict_do_update(
                constraint="uq_daily_perf_ws_camp_date",
                set_={
                    "spend": stmt.excluded.spend,
                    "revenue": stmt.excluded.revenue,
                    "impressions": stmt.excluded.impressions,
                    "clicks": stmt.excluded.clicks,
                    "conversions": stmt.excluded.conversions,
                    "source_system": stmt.excluded.source_system,
                    "record_hash": stmt.excluded.record_hash,
                },
            )
            db.execute(stmt)
            if existing:
                updated += 1
            else:
                inserted += 1

        history.records_inserted = inserted
        history.records_updated = updated
        history.records_skipped_duplicate = skipped
        history.records_invalid = invalid
        history.status = "partial" if invalid > 0 and (inserted + updated + skipped) > 0 else ("failed" if invalid > 0 and (inserted + updated + skipped) == 0 else "success")
        history.finished_at = datetime.now(timezone.utc)
        db.commit()

        if refresh_views and (inserted > 0 or updated > 0):
            refresh_materialized_views(db)

    except Exception as exc:
        db.rollback()
        history.status = "failed"
        history.error_message = str(exc)[:500]
        history.finished_at = datetime.now(timezone.utc)
        db.add(history)
        db.commit()
        logger.error(
            "ETL execution failed",
            extra={"event": "etl_error", "execution_id": execution_id, "details": {"error": str(exc)}},
        )
        raise

    duration_ms = round((time.monotonic() - start) * 1000, 2)
    result = {
        "execution_id": execution_id,
        "status": history.status,
        "source_type": source_type,
        "records_read": len(records),
        "records_inserted": inserted,
        "records_updated": updated,
        "records_skipped_duplicate": skipped,
        "records_invalid": invalid,
        "duration_ms": duration_ms,
    }
    logger.info("ETL execution completed", extra={"event": "etl_complete", "execution_id": execution_id, "duration_ms": duration_ms, "details": result})
    return result


def ingest_csv(db: Session, csv_text: str) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    records = [dict(row) for row in reader]
    return process_records(db, records, source_type="csv", pipeline_name="csv_ingestion")


def ingest_json(db: Session, records: list[dict[str, Any]]) -> dict[str, Any]:
    return process_records(db, records, source_type="json", pipeline_name="json_ingestion")


def ingest_synthetic_incremental(db: Session) -> dict[str, Any]:
    """Synthetic source adapter simulating incremental daily refresh for today."""
    today_str = date.today().isoformat()
    records = [
        {
            "workspace_slug": "northstar",
            "platform_code": "google_ads",
            "campaign_name": "Brand Search · Google Ads",
            "external_campaign_id": "syn-northstar-google_ads-1",
            "metric_date": today_str,
            "spend": 115.50,
            "revenue": 725.00,
            "impressions": 7200,
            "clicks": 165,
            "conversions": 5,
        },
        {
            "workspace_slug": "aperture",
            "platform_code": "meta_ads",
            "campaign_name": "Growth Prospecting · Meta Ads",
            "external_campaign_id": "syn-aperture-meta_ads-2",
            "metric_date": today_str,
            "spend": 210.00,
            "revenue": 1180.00,
            "impressions": 11400,
            "clicks": 285,
            "conversions": 8,
        },
    ]
    return process_records(db, records, source_type="synthetic", pipeline_name="synthetic_incremental_adapter")
