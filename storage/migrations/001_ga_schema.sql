-- 001_ga_schema.sql
--
-- Schema for plugin-google-analytics v0.1.0.
--
-- Tracks GA4 traffic with a focus on LLM-referrer breakdown (dash1-3
-- mockups: LLM Sessions / Engaged / Key events / Avg session duration,
-- LLM-referrer table, landing pages by LLM referrer, country breakdown).
--
-- Storage shape:
--   ga_properties              — list of GA4 properties the operator's
--                                Google account has access to (populated
--                                after OAuth completes via /accountSummaries)
--   ga_oauth_state             — short-lived CSRF tokens for OAuth dance
--   ga_sessions_daily          — wide row per (date, property_id, dimension
--                                tuple). Single source of truth for the
--                                dashboards; pivoted in SQL at query time.
--   ga_landing_pages_daily     — daily landing-page × LLM-referrer rollup
--   ga_sync_state              — kv (last_sync_at, sync stats)
--
-- Tokens are stored via the SDK's encrypted credential layer
-- (set_credential), NOT in any of these tables. Plain plugin tables
-- never hold secrets.

-- ── GA properties (workspace structure) ─────────────────────────────────────

CREATE TABLE IF NOT EXISTS ga_properties (
    property_id      TEXT PRIMARY KEY,         -- numeric string, e.g. "496125730"
    account_id       TEXT NOT NULL,
    account_name     TEXT,
    property_name    TEXT,
    create_time      TIMESTAMPTZ,
    is_selected      BOOLEAN NOT NULL DEFAULT false,  -- one row at a time
    raw_data         JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_synced_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ga_properties_selected
    ON ga_properties (is_selected) WHERE is_selected;


-- ── OAuth state (short-lived CSRF tokens) ───────────────────────────────────

CREATE TABLE IF NOT EXISTS ga_oauth_state (
    state_token      TEXT PRIMARY KEY,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_identity    TEXT
);

CREATE INDEX IF NOT EXISTS idx_ga_oauth_state_created
    ON ga_oauth_state (created_at);


-- ── Daily session metrics (the core fact table) ────────────────────────────
-- Rows are wide: each row is a unique (date, property, dimension-tuple).
-- Dimensions chosen to match the dashboard filter chips:
-- landing_page · country · device_category · session_source / referrer.
-- Rolling up to KPI cards is GROUP BY date.

CREATE TABLE IF NOT EXISTS ga_sessions_daily (
    property_id            TEXT NOT NULL,
    date                   DATE NOT NULL,
    landing_page           TEXT NOT NULL DEFAULT '',
    country                TEXT NOT NULL DEFAULT '',
    device_category        TEXT NOT NULL DEFAULT '',
    session_source         TEXT NOT NULL DEFAULT '',
    session_medium         TEXT NOT NULL DEFAULT '',
    session_referrer       TEXT NOT NULL DEFAULT '',

    -- Metrics (GA4 names)
    sessions               INTEGER NOT NULL DEFAULT 0,
    engaged_sessions       INTEGER NOT NULL DEFAULT 0,
    key_events             INTEGER NOT NULL DEFAULT 0,
    total_users            INTEGER NOT NULL DEFAULT 0,
    active_users           INTEGER NOT NULL DEFAULT 0,
    average_session_duration NUMERIC(12, 4) NOT NULL DEFAULT 0,
    bounce_rate            NUMERIC(8, 4) NOT NULL DEFAULT 0,

    -- Computed at sync time so dashboard SQL stays simple
    is_llm_referrer        BOOLEAN NOT NULL DEFAULT false,
    llm_referrer_label     TEXT NOT NULL DEFAULT '',  -- 'ChatGPT' | 'Gemini' | 'Perplexity AI' | ''

    last_synced_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (property_id, date, landing_page, country, device_category, session_source, session_medium, session_referrer)
);

CREATE INDEX IF NOT EXISTS idx_ga_sessions_daily_date
    ON ga_sessions_daily (property_id, date DESC);
CREATE INDEX IF NOT EXISTS idx_ga_sessions_daily_llm
    ON ga_sessions_daily (property_id, is_llm_referrer, date DESC) WHERE is_llm_referrer;


-- ── Landing page rollup (Drives the dash3 table) ───────────────────────────
-- Lighter than ga_sessions_daily — pre-aggregated to (date, page,
-- llm_referrer) so the dashboard table doesn't need to scan the full
-- fact table.

CREATE TABLE IF NOT EXISTS ga_landing_pages_daily (
    property_id              TEXT NOT NULL,
    date                     DATE NOT NULL,
    landing_page             TEXT NOT NULL,
    llm_referrer_label       TEXT NOT NULL DEFAULT '',
    sessions                 INTEGER NOT NULL DEFAULT 0,
    engaged_sessions         INTEGER NOT NULL DEFAULT 0,
    key_events               INTEGER NOT NULL DEFAULT 0,
    average_session_duration NUMERIC(12, 4) NOT NULL DEFAULT 0,
    last_synced_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (property_id, date, landing_page, llm_referrer_label)
);

CREATE INDEX IF NOT EXISTS idx_ga_landing_pages_daily_date
    ON ga_landing_pages_daily (property_id, date DESC);


-- ── Sync state (kv) ─────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS ga_sync_state (
    key         TEXT PRIMARY KEY,
    value       JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
