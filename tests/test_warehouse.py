from decimal import Decimal
import httpx
from sqlalchemy import func, select, text

from app.attribution import recalculate_attribution, refresh_materialized_views
from app.config import get_settings
from app.etl import ingest_csv, ingest_json, ingest_synthetic_incremental
from app.models import ClientWorkspace, DailyCampaignPerformance, DataValidationError
from app.portal_sync import sync_to_portal


def test_health_and_admin_ui(client):
    h = client.get("/health")
    assert h.status_code == 200
    body = h.json()
    assert body["status"] == "healthy"
    assert body["database"] == "connected"

    ui = client.get("/")
    assert ui.status_code == 200
    assert "Marketing Data Warehouse" in ui.text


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


def test_csv_ingestion_duplicate_prevention_and_invalid_quarantine(db_session):
    csv_data = (
        "workspace_slug,platform_code,campaign_name,metric_date,spend,revenue,impressions,clicks,conversions\n"
        "northstar,google_ads,QA Test Campaign,2026-12-01,100.00,450.00,5000,200,10\n"
        "northstar,google_ads,Bad Row,2026-12-01,-50.00,100.00,100,10,1\n"
    )
    res1 = ingest_csv(db_session, csv_data)
    assert res1["status"] == "partial"
    assert res1["records_inserted"] + res1["records_updated"] + res1["records_skipped_duplicate"] == 1
    assert res1["records_invalid"] == 1

    # Verify quarantine record
    err_count = db_session.scalar(select(func.count(DataValidationError.id)).where(DataValidationError.execution_id == res1["execution_id"]))
    assert err_count == 1

    # Running the exact same valid row again must skip as duplicate
    csv_valid = (
        "workspace_slug,platform_code,campaign_name,metric_date,spend,revenue,impressions,clicks,conversions\n"
        "northstar,google_ads,QA Test Campaign,2026-12-01,100.00,450.00,5000,200,10\n"
    )
    res2 = ingest_csv(db_session, csv_valid)
    assert res2["records_skipped_duplicate"] == 1
    assert res2["records_inserted"] == 0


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
    assert res["records_inserted"] + res["records_updated"] + res["records_skipped_duplicate"] == 1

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


def test_portal_sync_contract(db_session, monkeypatch):
    monkeypatch.setenv("PORTAL_IMPORT_API_KEY", "test-key-123")
    get_settings.cache_clear()

    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.url.path, request.headers.get("x-api-key"), request.content))
        return httpx.Response(200, json={"ok": True, "campaignId": 1})

    res = sync_to_portal(db_session, days_back=2, workspace_slug="northstar", transport=httpx.MockTransport(handler))
    assert res["status"] == "success"
    assert res["synced"] > 0
    assert captured[0][0] == "/api/import"
    assert captured[0][1] == "test-key-123"
    get_settings.cache_clear()
