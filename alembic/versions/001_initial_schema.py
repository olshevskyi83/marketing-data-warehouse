"""Initial warehouse schema and materialized views

Revision ID: 001_initial_schema
Revises:
Create Date: 2026-12-07
"""
from typing import Sequence, Union
from alembic import op

from app.db import Base
import app.models  # noqa: F401

revision: str = "001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MATERIALIZED_VIEWS_UP = """
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_daily_campaign_performance AS
SELECT
    d.workspace_id,
    w.slug AS workspace_slug,
    w.name AS workspace_name,
    d.campaign_id,
    c.name AS campaign_name,
    p.code AS platform_code,
    p.portal_channel_name AS channel,
    d.metric_date,
    d.spend,
    d.revenue,
    d.impressions,
    d.clicks,
    d.conversions,
    COALESCE(d.revenue / NULLIF(d.spend, 0), 0) AS roas,
    COALESCE(d.spend / NULLIF(d.conversions, 0), 0) AS cpa
FROM daily_campaign_performance d
JOIN client_workspaces w ON w.id = d.workspace_id
JOIN campaigns c ON c.id = d.campaign_id
JOIN advertising_platforms p ON p.id = c.platform_id;

CREATE UNIQUE INDEX IF NOT EXISTS ix_mv_daily_perf_pk
    ON mv_daily_campaign_performance (workspace_id, campaign_id, metric_date);

CREATE MATERIALIZED VIEW IF NOT EXISTS mv_channel_performance AS
SELECT
    d.workspace_id,
    w.slug AS workspace_slug,
    p.portal_channel_name AS channel,
    SUM(d.spend) AS total_spend,
    SUM(d.revenue) AS total_revenue,
    SUM(d.impressions) AS total_impressions,
    SUM(d.clicks) AS total_clicks,
    SUM(d.conversions) AS total_conversions,
    COALESCE(SUM(d.revenue) / NULLIF(SUM(d.spend), 0), 0) AS roas,
    COALESCE(SUM(d.spend) / NULLIF(SUM(d.conversions), 0), 0) AS cpa,
    COALESCE(SUM(d.clicks)::numeric / NULLIF(SUM(d.impressions), 0) * 100, 0) AS ctr
FROM daily_campaign_performance d
JOIN client_workspaces w ON w.id = d.workspace_id
JOIN campaigns c ON c.id = d.campaign_id
JOIN advertising_platforms p ON p.id = c.platform_id
GROUP BY d.workspace_id, w.slug, p.portal_channel_name;

CREATE UNIQUE INDEX IF NOT EXISTS ix_mv_channel_perf_pk
    ON mv_channel_performance (workspace_id, channel);

CREATE MATERIALIZED VIEW IF NOT EXISTS mv_client_performance AS
SELECT
    d.workspace_id,
    w.slug AS workspace_slug,
    w.name AS workspace_name,
    SUM(d.spend) AS total_spend,
    SUM(d.revenue) AS total_revenue,
    SUM(d.impressions) AS total_impressions,
    SUM(d.clicks) AS total_clicks,
    SUM(d.conversions) AS total_conversions,
    COALESCE(SUM(d.revenue) / NULLIF(SUM(d.spend), 0), 0) AS roas,
    COALESCE(SUM(d.spend) / NULLIF(SUM(d.conversions), 0), 0) AS cpa
FROM daily_campaign_performance d
JOIN client_workspaces w ON w.id = d.workspace_id
GROUP BY d.workspace_id, w.slug, w.name;

CREATE UNIQUE INDEX IF NOT EXISTS ix_mv_client_perf_pk
    ON mv_client_performance (workspace_id);

CREATE MATERIALIZED VIEW IF NOT EXISTS mv_lead_to_conversion AS
SELECT
    ct.workspace_id,
    w.slug AS workspace_slug,
    ls.code AS lead_source_code,
    ls.name AS lead_source_name,
    COUNT(DISTINCT ct.id) AS total_leads,
    COUNT(DISTINCT CASE WHEN dl.stage = 'closed_won' THEN dl.id END) AS won_deals,
    COALESCE(SUM(CASE WHEN dl.stage = 'closed_won' THEN dl.amount ELSE 0 END), 0) AS won_revenue,
    COALESCE(
        COUNT(DISTINCT CASE WHEN dl.stage = 'closed_won' THEN dl.id END)::numeric
        / NULLIF(COUNT(DISTINCT ct.id), 0) * 100,
        0
    ) AS lead_to_win_rate_pct
FROM crm_contacts ct
JOIN client_workspaces w ON w.id = ct.workspace_id
LEFT JOIN lead_sources ls ON ls.id = ct.lead_source_id
LEFT JOIN crm_deals dl ON dl.contact_id = ct.id AND dl.workspace_id = ct.workspace_id
GROUP BY ct.workspace_id, w.slug, ls.code, ls.name;

CREATE UNIQUE INDEX IF NOT EXISTS ix_mv_lead_conv_pk
    ON mv_lead_to_conversion (workspace_id, lead_source_code);

CREATE MATERIALIZED VIEW IF NOT EXISTS mv_first_touch_attribution AS
SELECT
    a.workspace_id,
    w.slug AS workspace_slug,
    a.campaign_id,
    c.name AS campaign_name,
    p.portal_channel_name AS channel,
    COUNT(DISTINCT a.deal_id) AS attributed_deals,
    SUM(a.attributed_revenue) AS attributed_revenue
FROM attribution_records a
JOIN client_workspaces w ON w.id = a.workspace_id
JOIN campaigns c ON c.id = a.campaign_id
JOIN advertising_platforms p ON p.id = c.platform_id
WHERE a.model_type = 'first_touch'
GROUP BY a.workspace_id, w.slug, a.campaign_id, c.name, p.portal_channel_name;

CREATE UNIQUE INDEX IF NOT EXISTS ix_mv_first_touch_pk
    ON mv_first_touch_attribution (workspace_id, campaign_id);

CREATE MATERIALIZED VIEW IF NOT EXISTS mv_last_touch_attribution AS
SELECT
    a.workspace_id,
    w.slug AS workspace_slug,
    a.campaign_id,
    c.name AS campaign_name,
    p.portal_channel_name AS channel,
    COUNT(DISTINCT a.deal_id) AS attributed_deals,
    SUM(a.attributed_revenue) AS attributed_revenue
FROM attribution_records a
JOIN client_workspaces w ON w.id = a.workspace_id
JOIN campaigns c ON c.id = a.campaign_id
JOIN advertising_platforms p ON p.id = c.platform_id
WHERE a.model_type = 'last_touch'
GROUP BY a.workspace_id, w.slug, a.campaign_id, c.name, p.portal_channel_name;

CREATE UNIQUE INDEX IF NOT EXISTS ix_mv_last_touch_pk
    ON mv_last_touch_attribution (workspace_id, campaign_id);

CREATE MATERIALIZED VIEW IF NOT EXISTS mv_revenue_attribution AS
SELECT
    c.workspace_id,
    w.slug AS workspace_slug,
    c.id AS campaign_id,
    c.name AS campaign_name,
    p.portal_channel_name AS channel,
    COALESCE(SUM(d.spend), 0) AS total_spend,
    COALESCE(SUM(d.revenue), 0) AS ad_reported_revenue,
    COALESCE(ft.attributed_revenue, 0) AS first_touch_revenue,
    COALESCE(lt.attributed_revenue, 0) AS last_touch_revenue,
    COALESCE(ft.attributed_revenue / NULLIF(SUM(d.spend), 0), 0) AS first_touch_roas,
    COALESCE(lt.attributed_revenue / NULLIF(SUM(d.spend), 0), 0) AS last_touch_roas,
    COALESCE(SUM(d.spend) / NULLIF(SUM(d.conversions), 0), 0) AS cpa
FROM campaigns c
JOIN client_workspaces w ON w.id = c.workspace_id
JOIN advertising_platforms p ON p.id = c.platform_id
LEFT JOIN daily_campaign_performance d ON d.campaign_id = c.id AND d.workspace_id = c.workspace_id
LEFT JOIN mv_first_touch_attribution ft ON ft.campaign_id = c.id AND ft.workspace_id = c.workspace_id
LEFT JOIN mv_last_touch_attribution lt ON lt.campaign_id = c.id AND lt.workspace_id = c.workspace_id
GROUP BY c.workspace_id, w.slug, c.id, c.name, p.portal_channel_name, ft.attributed_revenue, lt.attributed_revenue;

CREATE UNIQUE INDEX IF NOT EXISTS ix_mv_rev_attr_pk
    ON mv_revenue_attribution (workspace_id, campaign_id);
"""

MATERIALIZED_VIEWS_DOWN = """
DROP MATERIALIZED VIEW IF EXISTS mv_revenue_attribution;
DROP MATERIALIZED VIEW IF EXISTS mv_last_touch_attribution;
DROP MATERIALIZED VIEW IF EXISTS mv_first_touch_attribution;
DROP MATERIALIZED VIEW IF EXISTS mv_lead_to_conversion;
DROP MATERIALIZED VIEW IF EXISTS mv_client_performance;
DROP MATERIALIZED VIEW IF EXISTS mv_channel_performance;
DROP MATERIALIZED VIEW IF EXISTS mv_daily_campaign_performance;
"""


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    op.execute(MATERIALIZED_VIEWS_UP)


def downgrade() -> None:
    op.execute(MATERIALIZED_VIEWS_DOWN)
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
