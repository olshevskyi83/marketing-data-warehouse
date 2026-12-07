# PROJECT_SPEC.md

## Overview
`marketing-data-warehouse` is a multi-tenant marketing analytics warehouse and ETL service that consolidates ad and CRM data, computes first-touch and last-touch attribution, and syncs aggregated daily metrics to Signalboard (`client-analytics-portal`).

## Attribution Methodology
- **First-Touch**: 100% of `closed_won` `crm_deals.amount` is attributed to `crm_contacts.first_touch_campaign_id`.
- **Last-Touch**: 100% of `closed_won` `crm_deals.amount` is attributed to `crm_contacts.last_touch_campaign_id`.
- **ROAS & CPA**: Computed from summed totals (`SUM(revenue) / NULLIF(SUM(spend), 0)` and `SUM(spend) / NULLIF(SUM(conversions), 0)`) in PostgreSQL materialized views.

## Portal Integration Contract
- Target: `POST {PORTAL_URL}/api/import` with `x-api-key: {PORTAL_IMPORT_API_KEY}`
- Payload: `{ tenantSlug, campaign, channel, date, spend, revenue, impressions, clicks, conversions }`
