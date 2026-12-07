from decimal import Decimal
import httpx
from sqlalchemy import func, select, text

from app.attribution import recalculate_attribution, refresh_materialized_views
from app.config import get_settings
from app.etl import ingest_crm, ingest_csv, ingest_json, ingest_synthetic_incremental
from app.main import _job_lock, _scheduled_etl
from app.models import ClientWorkspace, DailyCampaignPerformance, DataValidationError
from app.portal_sync import sync_to_portal
from app.security import reset_auth_rate_limit


def test_health_public_and_admin_auth(client, monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestPass123!")
    get_settings.cache_clear()
    reset_auth_rate_limit()

    # /health is public and exposes no sensitive info
    h = client.get("/health")
    assert h.status_code == 200
    body = h.json()
    assert body["status"] == "healthy"
    assert body["database"] == "connected"
    assert "admin_password" not in body

    # Unauthenticated access to / and /api/* is rejected with 401
    assert client.get("/").status_code == 401
    assert client.get("/api/etl/history").status_code == 401

    # Authenticated access succeeds
    ui = client.get("/", auth=("admin", "StrongTestPass123!"))
    assert ui.status_code == 200
    assert "Marketing Data Warehouse" in ui.text

    # Auth rate limiting blocks repeated failed attempts
    for _ in range(10):
        r = client.get("/api/etl/history", auth=("admin", "wrong-pass"))
        assert r.status_code == 401
    blocked = client.get("/api/etl/history", auth=("admin", "wrong-pass"))
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    reset_auth_rate_limit()
    get_settings.cache_clear()


def test_seeded_workspaces_and_tenant_isolation(db_session):
    workspaces = db_session.scalars(select(ClientWorkspace)).all()
    slugs = {w.slug for w in workspaces}
    assert {"northstar", "aperture", "summit"}.issubset(slugs)

    ns = next(w for w in workspaces if w.slug == "northstar")
    ap = next(w for w in workspaces if w.slug == "aperture")
    ns_count = db_session.scalar(select(func.count(DailyCampaignPerformance.id)).where(DailyCampaignPerformance.workspace_id == ns.id))
    ap_count = db_session.scalar(select(func.count(DailyCampaignPerformance.id)).where(DailyCampaignPerformance.workspace_id == ap.id))
    assert ns_count >= 540
    assert ap_count >= 540


def test_csv_ingestion_duplicate_update_and_quarantine(db_session):
    csv_data = (
        "workspace_slug,platform_code,campaign_name,metric_date,spend,revenue,impressions,clicks,conversions\n"
        "northstar,google_ads,QA Test Campaign,2026-12-01,100.00,450.00,5000,200,10\n"
        "northstar,google_ads,Bad Row,2026-12-01,-50.00,100.00,100,10,1\n"
    )
    res1 = ingest_csv(db_session, csv_data)
    assert res1["status"] == "partial"
    assert res1["records_invalid"] == 1

    err_count = db_session.scalar(select(func.count(DataValidationError.id)).where(DataValidationError.execution_id == res1["execution_id"]))
    assert err_count == 1

    # Identical row -> skipped as duplicate
    csv_same = (
        "workspace_slug,platform_code,campaign_name,metric_date,spend,revenue,impressions,clicks,conversions\n"
        "northstar,google_ads,QA Test Campaign,2026-12-01,100.00,450.00,5000,200,10\n"
    )
    res2 = ingest_csv(db_session, csv_same)
    assert res2["records_skipped_duplicate"] == 1
    assert res2["records_inserted"] == 0

    # Updated metric values -> updates existing row
    csv_updated = (
        "workspace_slug,platform_code,campaign_name,metric_date,spend,revenue,impressions,clicks,conversions\n"
        "northstar,google_ads,QA Test Campaign,2026-12-01,125.00,520.00,5200,210,12\n"
    )
    res3 = ingest_csv(db_session, csv_updated)
    assert res3["records_updated"] == 1


def test_json_ingestion_and_incremental_synthetic(db_session):
    payload = [
        {
            "workspace_slug": "aperture",
            "platform_code": "meta_ads",
            "campaign_name": "QA JSON Campaign",
            "metric_date": "2026-12-02",
            "spend": 75.25,
            "revenue": 301.00,
            "impressions": 3000,
            "clicks": 120,
            "conversions": 4,
        }
    ]
    res = ingest_json(db_session, payload)
    assert res["status"] == "success"

    syn_res = ingest_synthetic_incremental(db_session)
    assert syn_res["status"] == "success"
    assert syn_res["records_read"] == 2


def test_attribution_and_materialized_views(db_session):
    attr = recalculate_attribution(db_session)
    assert attr["upserted"] > 0
    mv = refresh_materialized_views(db_session)
    assert mv["views_refreshed"] == 7

    rows = db_session.execute(text("SELECT workspace_slug, total_spend, total_revenue, roas FROM mv_client_performance")).mappings().all()
    assert len(rows) >= 3
    for r in rows:
        if Decimal(str(r["total_spend"])) > 0:
            expected_roas = Decimal(str(r["total_revenue"])) / Decimal(str(r["total_spend"]))
            assert abs(Decimal(str(r["roas"])) - expected_roas) < Decimal("0.01")


def test_portal_sync_retries_429_and_completes(db_session, monkeypatch):
    monkeypatch.setenv("PORTAL_IMPORT_API_KEY", "test-key-123")
    get_settings.cache_clear()

    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "Rate limited"})
        return httpx.Response(200, json={"ok": True, "campaignId": 1})

    res = sync_to_portal(db_session, days_back=1, workspace_slug="northstar", transport=httpx.MockTransport(handler))
    assert res["status"] == "success"
    assert res["failed"] == 0
    assert res["synced"] > 0
    get_settings.cache_clear()


def test_scheduler_lock_skips_overlapping_run():
    assert _job_lock.acquire(blocking=False)
    try:
        # Should return immediately without raising or blocking
        _scheduled_etl()
    finally:
        _job_lock.release()


def test_crm_ingestion_and_tenant_isolation(db_session):
    res = ingest_crm(
        db_session,
        contacts=[
            {"workspace_slug": "northstar", "external_contact_id": "qa-crm-c1", "lead_source_code": "paid_search", "attribution_campaign_name": "Brand Search · Google Ads", "lifecycle_stage": "customer", "created_date": "2026-12-07"},
        ],
        deals=[
            {"workspace_slug": "northstar", "external_deal_id": "qa-crm-d1", "external_contact_id": "qa-crm-c1", "stage": "closed_won", "amount": 2500.00, "closed_date": "2026-12-07"},
            {"workspace_slug": "aperture", "external_deal_id": "qa-crm-d-cross", "external_contact_id": "qa-crm-c1", "stage": "closed_won", "amount": 999.00, "closed_date": "2026-12-07"},
        ],
    )
    assert res["status"] == "partial"
    assert res["records_upserted"] == 2  # contact + northstar deal
    assert res["records_invalid"] == 1   # cross-tenant contact reference rejected
