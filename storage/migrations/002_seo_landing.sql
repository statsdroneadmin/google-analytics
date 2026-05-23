-- 002_seo_landing.sql
--
-- SEO milestone Phase 0 (plugin v0.1.7).
--
-- Adds ga_seo_landing_daily — a second, SEO-tuned daily fact table
-- alongside ga_sessions_daily. The existing cube can't carry these
-- metrics: it already has 7 dimensions + 7 metrics, and GA4's Data API
-- caps a single report at 9 dimensions / 10 metrics. Splitting into a
-- second report/table keeps both under the cap and isolates the LLM
-- dashboards from any SEO-report instability.
--
-- All metrics are stored as SUM-able base values (counts / totals), NOT
-- pre-computed averages. Dashboards derive ratios at query time:
--   engagement rate          = engaged_sessions / sessions
--   avg engagement time      = user_engagement_duration / sessions
--   pages per session        = screen_page_views / sessions
--   scroll rate              = scrolled_users / total_users
--   returning users          = total_users - new_users
-- bounce_rate is the one exception — GA4 returns it as a 0–1 ratio, so
-- it's stored as-is and sessions-weighted in SQL (same convention as
-- ga_sessions_daily.bounce_rate).
--
-- channel_group is GA4's sessionDefaultChannelGroup ("Organic Search",
-- "Direct", "Referral", "Organic Social", "Paid Search", ...). SEO
-- dashboards filter channel_group = 'Organic Search'.
-- new_vs_returning is GA4's newVsReturning ("new" | "returning" | "").

CREATE TABLE IF NOT EXISTS ga_seo_landing_daily (
    property_id              TEXT NOT NULL,
    date                     DATE NOT NULL,
    landing_page             TEXT NOT NULL DEFAULT '',
    channel_group            TEXT NOT NULL DEFAULT '',
    device_category          TEXT NOT NULL DEFAULT '',
    new_vs_returning         TEXT NOT NULL DEFAULT '',

    -- Sum-able base metrics (GA4 names in comments)
    sessions                 INTEGER NOT NULL DEFAULT 0,        -- sessions
    engaged_sessions         INTEGER NOT NULL DEFAULT 0,        -- engagedSessions
    key_events               INTEGER NOT NULL DEFAULT 0,        -- keyEvents (the value metric — no revenue on this property)
    user_engagement_duration NUMERIC(16, 4) NOT NULL DEFAULT 0, -- userEngagementDuration (total seconds)
    screen_page_views        INTEGER NOT NULL DEFAULT 0,        -- screenPageViews
    scrolled_users           INTEGER NOT NULL DEFAULT 0,        -- scrolledUsers (needs Enhanced Measurement scroll)
    total_users              INTEGER NOT NULL DEFAULT 0,        -- totalUsers
    new_users                INTEGER NOT NULL DEFAULT 0,        -- newUsers
    bounce_rate              NUMERIC(8, 4) NOT NULL DEFAULT 0,  -- bounceRate (0–1 ratio; sessions-weighted in SQL)

    last_synced_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (property_id, date, landing_page, channel_group, device_category, new_vs_returning)
);

CREATE INDEX IF NOT EXISTS idx_ga_seo_landing_daily_date
    ON ga_seo_landing_daily (property_id, date DESC);

-- Organic Search is the dominant filter for every SEO dashboard.
CREATE INDEX IF NOT EXISTS idx_ga_seo_landing_daily_channel
    ON ga_seo_landing_daily (property_id, channel_group, date DESC);
