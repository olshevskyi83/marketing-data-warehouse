import hashlib
import math
from datetime import date, timedelta
from decimal import Decimal
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.attribution import recalculate_attribution, refresh_materialized_views
from app.db import SessionLocal
from app.logging_config import get_logger
from app.models import (
    AdvertisingAccount,
    AdvertisingPlatform,
    Campaign,
    ClientWorkspace,
    ConversionEvent,
    CrmContact,
    CrmDeal,
    DailyCampaignPerformance,
    LeadSource,
)


def _pseudo_rand(seed: int) -> float:
    x = math.sin(seed * 127.1 + 78.233) * 43758.5453
    return x - math.floor(x)


def _row_hash(ws_slug: str, ext_camp: str, d: date, spend: Decimal, rev: Decimal, imp: int, clk: int, conv: int) -> str:
    raw = f"{ws_slug}|{ext_camp}|{d.isoformat()}|{spend}|{rev}|{imp}|{clk}|{conv}"
    return hashlib.sha256(raw.encode()).hexdigest()


def seed_warehouse(db: Session, days: int = 95) -> dict:
    """Idempotently seed 3 synthetic client workspaces with 95 days of Google/Meta Ads & CRM data."""
    existing = db.scalar(select(func.count(ClientWorkspace.id)))
    if existing and existing > 0:
        return {"seeded": False, "message": "Warehouse already contains workspaces"}

    platforms_spec = [
        ("google_ads", "Google Ads", "Google Ads"),
        ("meta_ads", "Meta Ads", "Meta Ads"),
        ("linkedin_ads", "LinkedIn Ads", "LinkedIn Ads"),
    ]
    platforms: dict[str, AdvertisingPlatform] = {}
    for code, name, portal_ch in platforms_spec:
        p = AdvertisingPlatform(code=code, name=name, portal_channel_name=portal_ch)
        db.add(p)
        db.flush()
        platforms[code] = p

    lead_sources_spec = [
        ("paid_search", "Paid Search (Synthetic)"),
        ("paid_social", "Paid Social (Synthetic)"),
        ("organic_referral", "Organic / Referral (Synthetic)"),
    ]
    lead_sources: list[LeadSource] = []
    for code, name in lead_sources_spec:
        ls = LeadSource(code=code, name=name)
        db.add(ls)
        db.flush()
        lead_sources.append(ls)

    workspaces_spec = [
        ("Northstar Studio", "northstar", "northstar"),
        ("Aperture Health", "aperture", "aperture"),
        ("Summit Commerce", "summit", "summit"),
    ]
    campaign_labels = ["Brand Search", "Growth Prospecting", "Retargeting"]
    ad_platforms = ["google_ads", "meta_ads"]

    today = date.today()
    start_date = today - timedelta(days=days - 1)
    total_perf = 0
    total_contacts = 0
    total_deals = 0
    total_events = 0

    for ws_idx, (ws_name, ws_slug, portal_slug) in enumerate(workspaces_spec):
        ws = ClientWorkspace(name=ws_name, slug=ws_slug, portal_tenant_slug=portal_slug, is_synthetic=True)
        db.add(ws)
        db.flush()

        ws_campaigns: list[Campaign] = []
        for p_idx, p_code in enumerate(ad_platforms):
            plat = platforms[p_code]
            acct = AdvertisingAccount(
                workspace_id=ws.id,
                platform_id=plat.id,
                external_account_id=f"syn-{ws_slug}-{p_code}",
                account_name=f"{ws_name} {plat.name} (Synthetic)",
                currency="USD",
                is_synthetic=True,
            )
            db.add(acct)
            db.flush()

            for c_idx, label in enumerate(campaign_labels):
                camp = Campaign(
                    workspace_id=ws.id,
                    platform_id=plat.id,
                    account_id=acct.id,
                    external_campaign_id=f"syn-{ws_slug}-{p_code}-{c_idx+1}",
                    name=f"{label} · {plat.portal_channel_name}",
                    status="Active",
                    is_synthetic=True,
                )
                db.add(camp)
                db.flush()
                ws_campaigns.append(camp)

                for d_off in range(days):
                    cur_date = start_date + timedelta(days=d_off)
                    factor = (1 + 0.12 * math.sin(d_off / 9 + p_idx)) * (0.8 + _pseudo_rand(d_off + p_idx * 79 + c_idx * 11 + ws_idx * 137) * 0.4) * (1 + ws_idx * 0.2)
                    spend = Decimal(str(round((90 + p_idx * 65 + c_idx * 40) * factor, 2)))
                    impressions = int(round(float(spend) * (70 - p_idx * 12 + c_idx * 4)))
                    clicks = int(round(impressions * (0.022 + p_idx * 0.003 + c_idx * 0.002)))
                    conversions = int(round(clicks * (0.035 + c_idx * 0.009 + p_idx * 0.004)))
                    revenue = Decimal(str(round(conversions * (145 + ws_idx * 24 + p_idx * 16), 2)))

                    db.add(
                        DailyCampaignPerformance(
                            workspace_id=ws.id,
                            campaign_id=camp.id,
                            metric_date=cur_date,
                            spend=spend,
                            revenue=revenue,
                            impressions=impressions,
                            clicks=clicks,
                            conversions=conversions,
                            source_system="synthetic_seed",
                            record_hash=_row_hash(ws_slug, camp.external_campaign_id, cur_date, spend, revenue, impressions, clicks, conversions),
                            is_synthetic=True,
                        )
                    )
                    total_perf += 1

        # CRM contacts, deals, and conversion events per workspace
        for i in range(60):
            ft_camp = ws_campaigns[i % len(ws_campaigns)]
            lt_camp = ws_campaigns[(i + 2) % len(ws_campaigns)]
            c_date = start_date + timedelta(days=(i * 3) % days)
            won = (i % 3 != 0)
            contact = CrmContact(
                workspace_id=ws.id,
                external_contact_id=f"syn-contact-{ws_slug}-{i+1}",
                lead_source_id=lead_sources[i % len(lead_sources)].id,
                first_touch_campaign_id=ft_camp.id,
                last_touch_campaign_id=lt_camp.id,
                lifecycle_stage="customer" if won else "opportunity",
                created_date=c_date,
                is_synthetic=True,
            )
            db.add(contact)
            db.flush()
            total_contacts += 1

            deal_amt = Decimal(str(round(1200 + _pseudo_rand(i + ws_idx * 53) * 3800, 2)))
            deal = CrmDeal(
                workspace_id=ws.id,
                contact_id=contact.id,
                external_deal_id=f"syn-deal-{ws_slug}-{i+1}",
                stage="closed_won" if won else "qualified",
                amount=deal_amt,
                closed_date=c_date + timedelta(days=5) if won else None,
                is_synthetic=True,
            )
            db.add(deal)
            total_deals += 1

            db.add(
                ConversionEvent(
                    workspace_id=ws.id,
                    contact_id=contact.id,
                    campaign_id=lt_camp.id,
                    external_event_id=f"syn-evt-{ws_slug}-{i+1}",
                    event_type="purchase" if won else "lead_form",
                    event_date=c_date + timedelta(days=2),
                    event_value=deal_amt if won else Decimal("0.00"),
                    is_synthetic=True,
                )
            )
            total_events += 1

    db.commit()
    recalculate_attribution(db)
    refresh_materialized_views(db)

    summary = {
        "seeded": True,
        "workspaces": len(workspaces_spec),
        "days": days,
        "daily_performance_rows": total_perf,
        "crm_contacts": total_contacts,
        "crm_deals": total_deals,
        "conversion_events": total_events,
    }
    get_logger().info("Synthetic warehouse seeded", extra={"event": "warehouse_seed", "details": summary})
    return summary


if __name__ == "__main__":
    with SessionLocal() as session:
        print(seed_warehouse(session))
