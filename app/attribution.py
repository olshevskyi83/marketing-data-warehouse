import time
from decimal import Decimal
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.logging_config import get_logger
from app.models import AttributionRecord, CrmContact, CrmDeal

MATERIALIZED_VIEWS = [
    "mv_daily_campaign_performance",
    "mv_channel_performance",
    "mv_client_performance",
    "mv_lead_to_conversion",
    "mv_first_touch_attribution",
    "mv_last_touch_attribution",
    "mv_revenue_attribution",
]


def recalculate_attribution(db: Session, workspace_id: int | None = None) -> dict:
    """Populate first_touch and last_touch attribution_records from closed_won CRM deals."""
    start = time.monotonic()
    stmt = (
        select(CrmDeal, CrmContact)
        .join(CrmContact, CrmDeal.contact_id == CrmContact.id)
        .where(CrmDeal.stage == "closed_won")
    )
    if workspace_id is not None:
        stmt = stmt.where(CrmDeal.workspace_id == workspace_id)

    rows = db.execute(stmt).all()
    upserted = 0
    for deal, contact in rows:
        for model_type, camp_id in (
            ("first_touch", contact.first_touch_campaign_id),
            ("last_touch", contact.last_touch_campaign_id),
        ):
            if camp_id is None:
                continue
            ins = insert(AttributionRecord).values(
                workspace_id=deal.workspace_id,
                deal_id=deal.id,
                campaign_id=camp_id,
                model_type=model_type,
                attributed_revenue=deal.amount,
                weight=Decimal("1.0000"),
            )
            ins = ins.on_conflict_do_update(
                constraint="uq_attr_deal_camp_model",
                set_={"attributed_revenue": ins.excluded.attributed_revenue},
            )
            db.execute(ins)
            upserted += 1
    db.commit()
    duration_ms = round((time.monotonic() - start) * 1000, 2)
    get_logger().info(
        "Attribution records recalculated",
        extra={"event": "attribution_recalculate", "duration_ms": duration_ms, "details": {"upserted": upserted}},
    )
    return {"upserted": upserted, "duration_ms": duration_ms}


def refresh_materialized_views(db: Session) -> dict:
    """Refresh all 7 PostgreSQL materialized views in dependency order."""
    start = time.monotonic()
    for view in MATERIALIZED_VIEWS:
        db.execute(text(f"REFRESH MATERIALIZED VIEW {view}"))
    db.commit()
    duration_ms = round((time.monotonic() - start) * 1000, 2)
    get_logger().info(
        "Materialized views refreshed",
        extra={"event": "attribution_refresh", "duration_ms": duration_ms, "details": {"views": len(MATERIALIZED_VIEWS)}},
    )
    return {"views_refreshed": len(MATERIALIZED_VIEWS), "duration_ms": duration_ms}
