# Changelog

All notable changes to this plugin are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

(Draft your CHANGELOG entry here BEFORE writing code. See `PLAN.md` for the SOP.)

---

## [0.1.1] — `/auth/finish` workaround for middleware-blocked OAuth callback

### Added

- **`GET /auth/finish?state=...&code=...`** — auth-gated mirror of `/auth/callback`. Workaround for NousViz core's auth middleware blocking the unauthenticated Google redirect at `/auth/callback`. Operator copies the URL Google sent them to (which returned `401 Authentication required`), changes `/auth/callback` → `/auth/finish`, opens it in their logged-in browser tab. Same logic as the original callback; auth check is satisfied by the operator's own session cookie attaching to a same-origin GET. State token TTL (10 min) still applies — get the URL from the browser bar and visit `/auth/finish` quickly.
- The `/auth/callback` route stays in place. When core ships a public-route exemption for plugin OAuth callbacks, that route will start working and `/auth/finish` becomes deprecated.

### Notes

- Single shared `_complete_oauth(code, state, error)` helper drives both routes — same state validation, code exchange, token storage, account summary fetch.

---

## [0.1.0] — Initial release: GA4 + LLM referrer analytics

### Added

- **Google Analytics 4 integration** via OAuth user-delegation flow. Operator pastes Client ID + Client Secret from their Google Cloud OAuth client, clicks "Connect with Google", authorizes in Google's consent screen, lands back on Settings. Tokens stored server-side, refreshed automatically on expiry.
- **Service-account auth was tried first and intentionally not shipped** — operator's GA workspace blocks non-domain accounts at access management ("This email doesn't match a Google Account"). OAuth side-steps because the operator signs in as themselves with their own GA access.
- **Schema** (5 tables under `ga_` prefix):
  - `ga_properties` — GA4 properties from `/accountSummaries` (account_id, property_id, name, is_selected flag).
  - `ga_oauth_state` — short-lived CSRF state tokens for the OAuth dance.
  - `ga_sessions_daily` — wide fact table: 1 row per (date × property × landing_page × country × device × source × medium × referrer). 7 metrics columns. `is_llm_referrer` + `llm_referrer_label` computed at sync time so dashboards filter by `WHERE is_llm_referrer = true`.
  - `ga_landing_pages_daily` — pre-aggregated rollup driving the Landing Pages × LLM referrer table.
  - `ga_sync_state` — kv. Holds last-sync checkpoint AND the OAuth `{access_token, refresh_token, expiry}` blob (until SDK ships `set_credential` — see B-NNN ticket).
- **GA API client** (`src/google_analytics_client.py`):
  - `AdminClient.list_account_summaries()` — picks up GA4 properties so the operator can pick one from a dropdown after OAuth.
  - `DataClient.run_report(...)` — the only Data API endpoint we use; everything (KPIs, breakdowns, trend lines) is one `:runReport` call with the right dimensions + metrics.
  - OAuth helpers: `make_state_token`, `build_auth_url`, `exchange_code_for_tokens`, `refresh_access_token`.
  - `llm_referrer_label(source, referrer)` — maps GA's source/referrer pairs to canonical LLM labels (ChatGPT / Gemini / Perplexity AI / Claude / You.com / Phind / Copilot). Extend the `LLM_REFERRER_PATTERNS` list as new LLM browsers/referrers appear in real data.
- **Sync script** (`src/google_analytics_sync.py`): refresh access_token if expired → look up selected property → 90-day backfill on first run, 7-day overlap on incrementals → `:runReport` for the full dimension cube → upsert with LLM-referrer detection → roll up to landing_pages_daily.
- **Routes**: `GET /health-check`, `POST /auth/start`, `GET /auth/callback`, `GET /properties`, `POST /properties/{id}/select`, `POST /sync-now`. All analyst-auth except `/auth/callback` (Google's redirect, validated via CSRF state token).
- **LLM Traffic dashboard** — 5 KPI tiles (LLM Sessions, LLM Engaged sessions, Key events from LLMs, Session key event rate, Avg session duration) + bar chart (Traffic metrics by LLM referrer) + line chart (LLM Session trend over time) + Landing pages × LLM referrer table. Mirrors `dash1`-`dash3` mockups.
- **Demographics dashboard** — 3 KPI tiles + Sessions by country bar (top 25) + Performance metrics by country table + Sessions by device category bar + Daily sessions trend. Mirrors `dash4` mockup (world-map widget deferred to v0.2.0).
- **Twice-daily sync schedule** (3 AM + 3 PM UTC). GA4 data settles within 24-48 hours; even daily would be fine, but twice-daily catches same-day data faster.

### Operator workflow on first install

1. **Google Cloud Console** — already done if you followed the integration spec. Confirm:
   - OAuth Consent Screen configured (External) with you added as a Test User.
   - OAuth 2.0 Client ID created with redirect URI `https://nousviz.online/api/plugins/google-analytics/auth/callback` registered.
   - Analytics Data API + Analytics Admin API enabled.
2. Install via "Install from Git" with `git@github.com:statsdroneadmin/google-analytics.git`.
3. Settings tab → paste Client ID + Client Secret (from the OAuth client JSON Google gave you) → Save.
4. Click **Connect with Google** → Google consent screen opens → authorize. Browser returns to Settings (`?oauth=connected` in the URL).
5. Pick your GA4 property from the dropdown that appears.
6. Click **Run sync** → first run pulls 90 days of daily data. Takes a few minutes for an active property.
7. Open **LLM Traffic** to see ChatGPT / Gemini / Perplexity referrer breakdown; **Demographics** for country + device.

### Notes / known limitations

- **OAuth tokens stored unencrypted at rest** in `ga_sync_state` — the SDK doesn't expose a `set_credential` write helper as of NousViz core v0.9.11.26.2. Tokens are scoped to this plugin's Postgres role (no cross-plugin read), but a SQL dump exposes them. Tracked in `tickets/B-NNN-sdk-set-credential-helper.md`. Once the SDK ships the helper, we'll migrate.
- **Single-property sync** — v0.1.0 syncs one GA4 property at a time. Switching properties wipes nothing, just re-syncs into the same fact table. Multi-property is a v0.2.0 task.
- **Sessions-by-country is a horizontal bar, not a world map** — the dash4 mockup shows bubble-on-map; that needs a custom React widget. Held for v0.2.0.
- **No real-time data** — GA4 has a separate Realtime API; v0.1.0 uses the standard reporting API only.
- **LLM referrer detection is pattern-match-based** — extend `LLM_REFERRER_PATTERNS` in `src/google_analytics_client.py` as new LLM browsers appear in real GA traffic.
