# Changelog

All notable changes to this plugin are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

(Draft your CHANGELOG entry here BEFORE writing code. See `PLAN.md` for the SOP.)

## [0.2.1] — Fix: Returning-users tile crashed the Organic Pages dashboard

### Fixed

- **`organic_returning_pct` panel failed with a SQL syntax error** — the CTE
  aliased a column as `returning`, a reserved SQL keyword, so the panel (and
  with it the tile on the Organic Pages dashboard) never rendered since
  v0.2.0. Alias renamed to `returning_users`. Found by running every
  dashboard panel against a real Postgres 16 scratch database; all 25 panels
  across the five dashboards now execute, and both migrations apply up and
  down.

---

## [0.2.0] — SEO Phase 1: Organic Landing Page Performance dashboard

First SEO dashboard, built on the `ga_seo_landing_daily` table from v0.1.7. Scoped to organic search traffic (`channel_group = 'Organic Search'`).

### Added

- **New "Organic Pages" dashboard tab** (`/plugin/google-analytics/organic_landing`):
  - **8 KPI tiles** (last 30 days, organic): Organic sessions · Engaged sessions · Engagement rate · Avg engagement time · Conversions (key events) · Conversion rate · Returning users % · Scroll rate %.
  - **Top organic landing pages** bar chart (top 25 by sessions).
  - **Organic landing-page performance table** — the headline view. Per landing page: sessions, engaged sessions, engagement rate, avg engagement time, conversions, conversion rate, scroll rate, returning %. Sortable for spotting traffic pages, converting pages, weak pages, and hidden gems.
  - **Organic daily sessions trend** line chart (90 days).
- All rates derived in SQL from the sum-able base metrics, so no double-averaging.

### Notes

- **Conversions = `key_events`** throughout (affiliate property, no revenue).
- **Depends on the v0.1.7 SEO sync having run.** If `ga_seo_landing_daily` is empty (no sync yet, or the SEO report errored against your property), the dashboard renders empty until a clean sync populates it. Check `health-check.seo_rows_count`.
- **Scroll rate** depends on GA4 Enhanced Measurement "scroll" being enabled; reads 0 if not.

---

## [0.1.7] — SEO milestone Phase 0: sync expansion

First step of the GA4 SEO dashboard milestone (see `ga4_seo_dashboard_ideas.md`). This release is **data groundwork only — no new dashboards yet**.

### Added

- **New table `ga_seo_landing_daily`** (migration 002) — a second, SEO-tuned daily fact table alongside `ga_sessions_daily`. Dimensions: date × landing page × channel group × device × new-vs-returning. Metrics (all sum-able base values so dashboards derive ratios correctly): sessions, engaged sessions, key events, user engagement duration, screen page views, scrolled users, total users, new users, bounce rate.
- **Second `runReport` in the sync** populates the new table over the same date window as the main report. This unblocks the SEO dashboards coming in v0.2.0+: organic landing-page performance, content quality/decay, topic clusters, device/UX, returning visitors, anomalies.
- **`seo_rows_count`** added to the `/health-check` response.

### Why a separate table

The existing `ga_sessions_daily` cube is already at 7 dimensions + 7 metrics. GA4's Data API caps a single report at 9 dimensions / 10 metrics, and the SEO dimensions + metrics would exceed the metric cap. A separate report/table also means **zero regression risk** to the working LLM Traffic / Non-LLM / Demographics dashboards.

### Operator notes

- **A re-sync is required** to populate the new table — it's empty until the first sync after upgrade runs (backfills 90 days).
- The SEO report is **non-fatal**: if GA4 rejects the dimension/metric combo (the `landingPage × newVsReturning × scrolledUsers` mix is unproven), the sync logs a warning, records `seo_report_error` in sync state, and continues — the LLM cube still syncs. Watch `/system/logs` (source=sync) after the first sync.
- **Scroll depth** (`scrolled_users`) requires GA4 Enhanced Measurement "scroll" to be enabled (on by default). If disabled, scroll columns will read 0 — a config gap, not a plugin bug.
- This property has **no revenue tracking** (affiliate site), so `key_events` is the value metric across all SEO work — no revenue columns were added.

---

## [0.1.6] — Hotfix: quadrant widget YAML shape

### Fixed

- **LLM Traffic dashboard no longer crashes** with `Cannot read properties of undefined (reading 'component')`. The v0.1.5 quadrant panel had `component: LLMLandingPagesQuadrant` at the top level of the `widgets:[]` entry, but the renderer reads `widget.config.component`. Pattern fixed to nest `component:` inside `config:`, matching the canonical pattern in `plugin-beehiiv-analytics/dashboards/overview.yaml`. Top-level `component:` is only valid inside the `panels:` block (single-panel dashboards like `dashboards/connect.yaml`).

### Notes

- No widget rebuild needed — the bundle is unchanged; only the manifest pointer moved.

---

## [0.1.5] — Landing-page quality quadrant widget

### Added

- **Quality-vs-engagement quadrant bubble chart** on the LLM Traffic dashboard, positioned above the existing "Landing pages by LLM referrer" table. Each bubble is one (landing page × LLM referrer) row:
  - **X-axis**: bounce rate (lower-left = better)
  - **Y-axis**: avg session duration (higher = more engaged)
  - **Bubble size**: sessions (volume)
  - **Color**: LLM referrer — brand-ish palette (ChatGPT, Gemini, Perplexity, Claude, etc.)
  - **Hover**: tooltip with full row metrics
- **New route** `GET /api/plugins/google-analytics/llm-landing-pages-quality` — analyst-gated — backs the widget with the same data the table shows (top 100 LLM rows, last 30 days).
- **`recharts ^2.13.0`** added to widget dependencies (matches avizo-jira).

### Notes

- The quadrant complements the existing dense table — it doesn't replace it. The table stays for sortable/filterable lookups; the quadrant gives at-a-glance "which landing pages are pulling high-quality LLM traffic" intuition.
- All bundled JS deps (recharts included) ship as a single `widget/dist/LLMLandingPagesQuadrant.js` file. React stays externalized to host runtime per CLAUDE.md hygiene.

---

## [0.1.4] — LLM × GEO panels, quality KPIs, Non-LLM Traffic dashboard

### Added

- **LLM Traffic — new GEO panels**:
  - "LLM Sessions by country (top 25, last 30 days)" — bar chart filtered to `is_llm_referrer = true`. Answers "where do my ChatGPT/Gemini/Perplexity visitors live?".
  - "LLM sessions by country × referrer (last 30 days)" — table with country, referrer label, sessions, engaged sessions, key events, avg session duration, bounce rate. Lets you compare e.g. ChatGPT-from-US to Perplexity-from-Germany side by side.
- **LLM Traffic — new quality KPI tiles**:
  - **LLM Bounce Rate (%)** — sessions-weighted average of `bounce_rate` for LLM rows.
  - **LLM Engagement Rate (%)** — `engaged_sessions / sessions × 100` for LLM rows.
- **Existing LLM landing-pages table** now also shows `bounce_rate` and `engagement_rate` columns alongside the previous sessions / engaged / key-events / duration columns.
- **New "Non-LLM Traffic" dashboard tab** (`/plugin/google-analytics/non_llm_traffic`):
  - 7 KPI tiles mirroring LLM Traffic (Sessions, Engaged, Key events, Key-event rate, Avg session duration, Bounce rate, Engagement rate) — all `WHERE is_llm_referrer = false`.
  - "Top traffic sources" bar chart by `session_source` (the meaningful dimension for non-LLM, since `llm_referrer_label` is empty).
  - "Non-LLM Sessions by country" bar chart.
  - "Non-LLM sessions by country × source" table with quality metrics.
  - Daily-trend line chart over 90 days.
  - "Top landing pages (non-LLM)" table with quality metrics.
- **Navigation now**: Property | LLM Traffic | Non-LLM Traffic | Demographics | Settings.

### Notes

- The Non-LLM Traffic dashboard is a **stopgap** until v0.2.0 ships the proper "All / LLM / Non-LLM" filter toggle widget on Demographics — at which point the standalone tab is retired and the comparison happens within a single dashboard via filter pills. PLAN.md v0.2.0+ entry tracks this.
- All v0.1.4 additions are declarative SQL against `ga_sessions_daily` and `ga_landing_pages_daily` — no schema change, no new sync, no new code path beyond a health-check version bump.
- Spot-check arithmetic: `LLM Traffic.Sessions(30d) + Non-LLM Traffic.Sessions(30d)` should approximately equal Demographics' total. Small gaps are expected because Demographics panels drop rows where `country = ''`.

---

## [0.1.3] — Property picker widget + OAuth start tightening

### Added

- **GA4 property picker widget** — new React component `GoogleAnalyticsPropertyPicker` rendered on a new "Property" dashboard tab (`/plugin/google-analytics/connect`). Lists every GA4 property the connected Google account has access to (grouped by account), lets the operator pick one as the sync target. Closes the v0.1.0 UI gap that left operators unable to select a property after OAuth completed.
- **`POST /api/plugins/google-analytics/properties/refresh`** — re-runs Google's `accountSummaries` using the stored OAuth refresh token and upserts `ga_properties`. Surfaced as a "Refresh from Google" button on the Property tab; useful when the initial callback's silent summaries fetch fell short.
- **Navigation entry "Property"** — first item in the plugin's left nav, so it's the next click after Connect-with-Google. (Order: Property → LLM Traffic → Demographics → Settings.)
- **Widget pipeline** — new `widget/` directory: TypeScript + esbuild + the standard NousViz widget runtime bindings (`window.NousViz.widgets.apiFetch`, etc.). Bundle is committed to `widget/dist/`.

### Changed

- **`POST /auth/start` now hard-fails with 401 if `request.state.real_user_id` is missing**, instead of silently falling back to the auth-identity string. The fallback was the root cause of the `invalid_state` round during v0.1.2 rollout — `start_oauth_flow` expects a UUID FK to `users.id`, and an email-shaped string produced a state row that core couldn't reconcile at callback time. Future operators on instances where `real_user_id` isn't populated get a clear 401 instead of a confusing `invalid_state` redirect with no log trail.
- **Setup checklist `oauth_connected` step** copy now directs operators to the Property tab after Connect-with-Google instead of vaguely "the Settings dropdown."

### Notes

- Auto-generated Settings page can't host the picker directly — core only exposes `settings_tab_footer` and `plugin_page_header` slots for plugin-shipped UI. Property selection therefore lives on its own dashboard tab. If a future core release adds a `settings_tab_body` widget slot, the picker can be lifted onto Settings and the standalone tab retired.

---

## [0.1.2] — Adopt core-owned OAuth callback (B312)

### Required operator action

- **Update your Google Cloud OAuth client's Authorized redirect URI** to:
  `https://nousviz.online/api/oauth/callback/google-analytics`
  Remove the old `https://nousviz.online/api/plugins/google-analytics/auth/callback` entry — it's no longer used.
- After updating the URI and installing v0.1.2, click **Connect with Google** fresh. The OAuth attempt left in flight from v0.1.1 is dead (Google considers the auth code consumed/expired).

### Changed

- **OAuth callback now lives in NousViz core**, not the plugin. Core's `GET /api/oauth/callback/{plugin_slug}` (shipped in core v0.10.3, B312) is on the middleware allowlist + RBAC public list, so Google's redirect lands without a NousViz session token. Core validates state (single-use, slug-bound, 10-min TTL, hashed), invokes the plugin's declared `callback_handler`, stores returned credentials in the encrypted `credentials` table, then 302s back to the `return_to` minted at flow start.
- **`plugin.yaml` declares the handler**:
  ```yaml
  oauth:
    callback_handler: "api.oauth:handle_callback"
  ```
- **`POST /auth/start` now mints state via `nousviz_sdk.start_oauth_flow(...)`** instead of inserting into the plugin's `ga_oauth_state` table. Returned state token is round-tripped through Google's `&state=` parameter as before; core validates it on the callback.
- **OAuth tokens are now stored in the encrypted credentials table** (returned from `handle_callback` as `OAuthCallbackResult.credentials`), read by the sync script with `nousviz_sdk.get_credential(...)`. Replaces the `ga_sync_state` `oauth_tokens` JSON blob from v0.1.0/v0.1.1.
- **Sync script always refreshes the access token at run start.** Only the refresh token persists in encrypted storage (refresh tokens are long-lived, sync runs are 12 h apart, access tokens last 1 h — caching them adds no value).

### Removed

- **`GET /auth/callback`** — replaced by core's `/api/oauth/callback/google-analytics`. Operators using the old redirect URI will see Google reject the consent flow until they update the URI in Google Cloud Console.
- **`GET /auth/finish`** — the v0.1.1 paste-URL workaround. Made redundant by B312.
- **`_complete_oauth(...)` helper in `api/routes.py`** — logic moved to `api/oauth.py:handle_callback`.
- **`_read_oauth_tokens()` / `_write_oauth_tokens()` in `src/google_analytics_sync.py`** and all `ga_sync_state` `oauth_tokens` key references.

### Failure UX

Callback failures redirect to `/plugin/google-analytics/settings?oauth_error=<code>` where `<code>` is one of: `invalid_request | invalid_state | provider_error | no_handler | handler_failed`. Handler exceptions are not echoed to the URL — only logged server-side. The Settings page reads `?oauth_error` and renders an inline banner.

### Notes

- The `ga_oauth_state` table is now unused but left in place to avoid migration churn. Dropping it is queued for a follow-up release.
- The B-NNN `set_credential` SDK ticket is closed as superseded by B312: writes happen through core's callback path now, not via a direct `set_credential` call.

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
