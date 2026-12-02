# PLAN.md

The SOP for this plugin. Every change goes through these gates **before** code is written:

1. **Ticket** — what's broken / what's missing, with specific evidence
2. **Plan** — 3-5 lines of how
3. **Test plan** — what success looks like
4. **CHANGELOG stub** — draft the user-facing entry

Reference: see `docs/08-sop-and-discipline.md` in the parent `nousviz-plugin-authoring` guide.

---

## Implementation phases

### v0.1.0 — Initial release: GA4 + LLM referrer analytics with OAuth

**Ticket.** Operator wants Google Analytics 4 data inside NousViz with a focus on LLM referrer traffic (ChatGPT, Gemini, Perplexity AI). They tried service-account auth first (downloaded a JSON key, created the service account email `nousviz-ga-reader@ga-connector-495302.iam.gserviceaccount.com`), but Google Analytics rejected the email at both Account-level and Property-level access management with `"This email doesn't match a Google Account"` — the GA workspace has an organization restriction blocking non-domain accounts. OAuth user-delegation flow is the workaround: operator clicks "Connect with Google" in the plugin, signs in as themselves (which already has GA access), tokens are stored encrypted-ish, sync runs against GA4 Data API.

Dashboard mockups in `~/devhub/sdk-plugins/google-analytics-dashboard/dash1-5.jpg` define the UI shape: LLM Traffic tab (5 KPI cards + LLM referrer table + trend line) and Demographics tab (sessions by country + performance metrics table + device breakdown).

**Plan.**
1. **Schema** (`storage/migrations/001_ga_schema.sql` + paired `_down.sql`):
   - `ga_properties` — GA4 properties from `/accountSummaries`. PK `property_id`. `is_selected` flag for the current sync target.
   - `ga_oauth_state` — short-lived CSRF state tokens for the OAuth dance.
   - `ga_sessions_daily` — wide fact table: PK is `(property_id, date, landing_page, country, device_category, session_source, session_medium, session_referrer)`. 7 metrics columns. `is_llm_referrer` + `llm_referrer_label` computed at sync time.
   - `ga_landing_pages_daily` — pre-aggregated rollup for the dash3 Landing Pages × LLM referrer table.
   - `ga_sync_state` — kv. **Also** holds the OAuth `{access_token, refresh_token, expiry, scope}` blob since the SDK has no `set_credential` write helper (see B-ticket below).
2. **GA API client** (`src/google_analytics_client.py`): two HTTP-only classes — `AdminClient` (just `/accountSummaries` for property discovery) and `DataClient` (just `:runReport`). Plus stateless OAuth helpers: `make_state_token`, `build_auth_url`, `exchange_code_for_tokens`, `refresh_access_token`. Plus `llm_referrer_label(source, referrer) -> str` mapping GA's source/referrer pairs to canonical LLM labels (ChatGPT / Gemini / Perplexity AI / Claude / You.com / Phind / Copilot).
3. **Sync script** (`src/google_analytics_sync.py`, `BaseSyncScript` subclass): read OAuth credentials → refresh access_token if needed → look up selected property → determine sync window (90-day backfill on first run, 7-day overlap on incrementals) → `:runReport` for the full dimension cube → upsert to `ga_sessions_daily` with LLM-referrer detection → roll up to `ga_landing_pages_daily` → checkpoint.
4. **Routes** (`api/routes.py`):
   - `GET /health-check` — analyst-auth (per v0.3.5 SDK guidance, even diagnostic routes shouldn't leak telemetry to unauth callers).
   - `POST /auth/start` — analyst-auth — mints CSRF state, returns Google's consent URL for the frontend to navigate to.
   - `GET /auth/callback` — **no auth** (Google's redirect, validated via state token) — exchanges code for tokens, fetches accountSummaries, redirects browser back to Settings.
   - `GET /properties` + `POST /properties/{id}/select` — analyst-auth — drives the property dropdown.
   - `POST /sync-now` — analyst-auth — enqueues a sync job.
5. **Manifest**: `connections.fields[]` with `client_id` (text), `client_secret` (password / secret), `redirect_uri` (text, default `https://nousviz.online/api/plugins/google-analytics/auth/callback`). `actions[]` with `Connect with Google` + `Run sync`. Two dashboards: `llm_traffic` and `demographics`.
6. **Dashboards**: `dashboards/llm_traffic.yaml` (5 stat tiles + bar chart + line trend + landing pages table — mirrors dash1-3) and `dashboards/demographics.yaml` (3 stat tiles + country bar + country table + device bar + daily sessions trend — mirrors dash4).

**Test plan.**
- [ ] `git ls-remote --tags origin` shows `v0.1.0`
- [ ] `plugin.yaml` `version:` matches the tag
- [ ] `scripts/smoke-test.sh` passes
- [ ] `scripts/preflight.sh` passes (including v0.3.4 check 9 — migration filenames conform)
- [ ] Install on nousviz.online completes without 500
- [ ] Settings tab: 3 fields shown (Client ID / Client Secret / Redirect URI), Save works
- [ ] Click **Connect with Google** → opens Google's consent screen → operator authorizes → browser returns to Settings, URL has `?oauth=connected`
- [ ] After OAuth: dropdown of GA4 properties appears (driven by `/properties`); operator selects one
- [ ] Click **Run sync** → completes within ~2 minutes for a 90-day backfill on a small property
- [ ] `/api/plugins/google-analytics/health-check` returns `"version":"0.1.0"`, `properties_count > 0`, `sessions_rows_count > 0`, `selected_property_id` set
- [ ] LLM Traffic tab: 5 KPI tiles populated; bar chart shows ChatGPT/Gemini/Perplexity if any LLM traffic in last 30 days; landing pages table has rows
- [ ] Demographics tab: 3 KPI tiles + country bar + country table + device bar + daily trend all populated
- [ ] No browser console errors

**Open contract gap (filed).** SDK has no `set_credential` write helper — only `get_credential` reads from the encrypted `credentials` table. OAuth tokens are sensitive and should be encrypted at rest the same way Client Secret is. Until that ships, tokens go in `ga_sync_state` (plain JSONB, scoped to the plugin's Postgres role). Tracking: `tickets/B-NNN-sdk-set-credential-helper.md`.

**CHANGELOG stub.** See `CHANGELOG.md` "[0.1.0]".

---

### v0.1.2 — Adopt core-owned OAuth callback (B312)

**Ticket.** NousViz core v0.10.3 shipped B312: a public, core-owned OAuth callback at `GET /api/oauth/callback/{plugin_slug}`. The route is on core's middleware allowlist + RBAC public list, so Google's redirect lands without a session token. Core validates state (single-use, slug-bound, 10-min TTL, hashed in DB), imports the plugin's declared `callback_handler`, calls it, stores returned credentials in core's encrypted `credentials` table, then 302s to the `return_to` minted at flow start. Failure UX is a 302 to `return_to` with `?oauth_error=<code>` (`invalid_request | invalid_state | provider_error | no_handler | handler_failed`).

This replaces v0.1.1's `/auth/finish` paste-URL workaround AND the original `/auth/callback` route. Both made obsolete by B312. Per the previous developer's note, the live auth code from the in-flight v0.1.1 attempt is already dead (Google considers it consumed) — operator re-clicks "Connect with Google" after v0.1.2 installs.

Also note: the previous developer flagged that the curl example drafted earlier used `-b "session=..."` cookie auth; that path was removed from core for CSRF reasons — session auth is `X-Session-Token` header only. The cookie example is moot here because the route it targeted is being deleted in this release.

**Plan.**
1. **Manifest** (`plugin.yaml`):
   - Bump `version:` 0.1.1 → 0.1.2.
   - Add top-level block (sibling of `connections:` / `hooks:`):
     ```yaml
     oauth:
       callback_handler: "api.oauth:handle_callback"
     ```
   - Change the `connections.fields[].redirect_uri` default to `https://nousviz.online/api/oauth/callback/google-analytics`.
   - Update `long_description` setup-step text to the new URI.
2. **New handler** (`api/oauth.py` — matches `api.oauth:handle_callback`): exports `handle_callback(code: str, user_id: str) -> OAuthCallbackResult`. Reads `client_id` + `client_secret` + `redirect_uri` from settings, calls the existing `exchange_code_for_tokens(...)`, fetches `accountSummaries` to populate `ga_properties` (so the Settings dropdown still works), returns `OAuthCallbackResult(credentials={"google_refresh_token": ..., "google_access_token": ..., "google_scope": ...}, credential_type="oauth2")`. Imports from `nousviz_sdk.oauth` for `OAuthCallbackResult`.
3. **Routes** (`api/routes.py`):
   - Rewrite `/auth/start` to mint state via `start_oauth_flow(plugin_slug="google-analytics", user_id=..., return_to="/plugin/google-analytics/settings")` and build the Google consent URL with `redirect_uri=https://nousviz.online/api/oauth/callback/google-analytics`. Drop the local `ga_oauth_state` insert and the stale-state sweep.
   - Delete `/auth/callback`, `/auth/finish`, and the `_complete_oauth` shared helper.
   - Keep `/health-check`, `/properties`, `/properties/{id}/select`, `/sync-now`; bump version string to `"0.1.2"`.
4. **Sync** (`src/google_analytics_sync.py`):
   - Read `refresh_token` via `get_credential(PLUGIN_SLUG, "google_refresh_token")` instead of `_read_oauth_tokens()`.
   - Always call `refresh_access_token(...)` at run start; don't cache the access_token (refresh tokens are long-lived; sync runs are 12 h apart anyway).
   - Delete `_read_oauth_tokens()`, `_write_oauth_tokens()`, the `ga_sync_state` `oauth_tokens` key references, and the `time`-based expiry plumbing.
5. **Leave `ga_oauth_state` table in place** — now unused (core owns state storage), but dropping it adds migration churn for zero functional gain. Mark deprecated in the schema comment; remove in a follow-up release.
6. **Resolve B-NNN credential helper ticket** — close `tickets/B-NNN-sdk-set-credential-helper.md` as superseded by B312 (writes happen through core's callback path now, not a direct `set_credential`).

**Test plan.**
- [ ] `scripts/preflight.sh` passes (or note absence if scaffold doesn't ship one)
- [ ] `scripts/smoke-test.sh` passes
- [ ] `git ls-remote --tags origin` shows `v0.1.2` after release
- [ ] Operator updates the Google Cloud OAuth client's Authorized redirect URIs to `https://nousviz.online/api/oauth/callback/google-analytics` (and removes the old `/api/plugins/google-analytics/auth/callback` entry)
- [ ] Install v0.1.2 on nousviz.online — `GET /api/plugins/google-analytics` shows `load_status.routes_registered: true` and no exception
- [ ] `GET /api/plugins/google-analytics/health-check` returns `"version":"0.1.2"`
- [ ] Click **Connect with Google** → Google consent screen → browser lands on `/plugin/google-analytics/settings` with no `?oauth_error` query param
- [ ] Properties dropdown populates (handler fetched account summaries during callback)
- [ ] `Run sync` succeeds (refresh token is read from encrypted credentials; access token is freshly minted)
- [ ] Tamper-test: visit `https://nousviz.online/api/oauth/callback/google-analytics?state=garbage&code=garbage` → 302 to settings with `?oauth_error=invalid_state`
- [ ] Settings page reads `?oauth_error=<code>` and renders an inline banner (handler exceptions are server-side only — don't depend on URL-carried provider error text)

**CHANGELOG stub.** See `CHANGELOG.md` `[0.1.2]`.

---

### v0.1.3 — Property picker widget + auth tightening

**Ticket.** v0.1.0's test plan called for a property-selector dropdown on the Settings tab ("After OAuth: dropdown of GA4 properties appears (driven by `/properties`); operator selects one") but the manifest only declared form fields + `settings_tab_footer` action buttons — no widget UI was ever built. After successful OAuth the operator has no path to mark a property `is_selected = true`, so sync raises "No GA4 property selected." Confirmed via stuck install on nousviz.online after v0.1.2 OAuth completed cleanly.

Auto-generated Settings page has no widget injection slot (only `settings_tab_footer` + `plugin_page_header` per `plugin-skeleton`), so the picker lives on a new dashboard reached from nav.

Also bundling the previous developer's `real_user_id` tightening (per [[oauth-user-id-shape]] memory): the latent `or identity` fallback in `/auth/start` was the root cause of the `invalid_state` round during the v0.1.2 rollout. One small Python change kills the silent-failure mode.

**Plan.**
1. **Widget pipeline** — new `widget/` directory modeled exactly on `~/devhub/sdk-plugins/plugin-avizo-jira/widget/`:
   - `widget/package.json` — react 18 @types, esbuild ^0.21, typescript ^5.4. No lucide/recharts (just a `<select>`).
   - `widget/tsconfig.json` — copy avizo-jira's strict config.
   - `widget/nousviz_widget_types.d.ts` — copy verbatim (declares `CustomWidgetProps` + `window.NousViz.widgets`).
   - `widget/build.sh` — copy verbatim (esbuild with `--alias` + `--external` for react and react/jsx-runtime).
   - `widget/GoogleAnalyticsPropertyPicker.tsx` — single component: fetches `GET /api/plugins/google-analytics/properties` on mount, renders `<select>` grouped by account, fires `POST /api/plugins/google-analytics/properties/{id}/select` on change, shows toast feedback + current selection. Includes a "Refresh from Google" button that calls `POST /api/plugins/google-analytics/properties/refresh`.
2. **New dashboard** `dashboards/connect.yaml` — single-panel `type: custom, component: GoogleAnalyticsPropertyPicker`.
3. **Manifest** (`plugin.yaml`):
   - Bump `version: 0.1.3`.
   - Add navigation entry "Property" (icon `Database`) pointing to `/plugin/google-analytics/connect`, positioned **before** LLM Traffic so it's the first thing operators see post-OAuth.
   - Add dashboard entry `connect`.
   - Add `frontend.components[]` block declaring `GoogleAnalyticsPropertyPicker` → `widget/dist/GoogleAnalyticsPropertyPicker.js`.
   - Update `setup_checklist` text on the `oauth_connected` step to direct operators to the Property tab.
4. **New route** `POST /properties/refresh` in `api/routes.py` — uses stored `google_refresh_token`, mints fresh access_token, re-runs `accountSummaries`, upserts `ga_properties`. Returns count + property names.
5. **Tighten `/auth/start`** — drop the `or identity` fallback. Read `request.state.real_user_id` directly; raise `HTTPException(401, "real_user_id missing — request must carry X-Session-Token")` if missing.
6. **Health-check version** → `"0.1.3"`.

**Test plan.**
- `cd widget && npm install` succeeds
- `npm run typecheck` clean
- `./build.sh` produces `widget/dist/GoogleAnalyticsPropertyPicker.js`
- Hygiene greps pass:
  - `grep -c ReactCurrentDispatcher widget/dist/*.js` → 0
  - `grep -c "/api/widget-runtime/" widget/dist/*.js` → ≥ 2 per file
  - `grep -Eoc 'from\s*"react"' widget/dist/*.js` → 0
- `git ls-remote --tags origin` shows `v0.1.3`
- Install v0.1.3 on nousviz.online — `load_status.routes_registered: true`
- `health-check` returns `"version":"0.1.3"`
- Navigation now shows: **Property | LLM Traffic | Demographics | Settings**
- Open `/plugin/google-analytics/connect` → property dropdown renders with the GA4 properties already populated by the v0.1.2 OAuth callback
- Pick a property → toast confirms selection → `is_selected` flag flips in `ga_properties`
- Click **Run sync** on Settings tab → succeeds, pulls 90 days of data
- (Negative) Clear `google_refresh_token` from credentials → "Refresh from Google" button surfaces a clear error toast, not a silent failure
- (Negative) `/auth/start` without `real_user_id` returns 401 with the expected message (hard to provoke without core access; document only)

**CHANGELOG stub.** See `CHANGELOG.md` `[0.1.3]`.

---

### v0.1.4 — LLM × GEO panels, quality KPIs, Non-LLM Traffic dashboard

**Ticket.** Operator observation: the GEO data on the Demographics tab covers all traffic; the LLM Traffic tab covers LLM-filtered data but doesn't break out by country. Quality-of-LLM-traffic metrics (bounce rate, engagement rate) are synced (`ga_sessions_daily.bounce_rate`, `engaged_sessions`) but not surfaced anywhere. Goal: let the operator answer "where are my ChatGPT visitors coming from?" and "how engaged is LLM traffic vs. non-LLM?" without leaving the plugin.

The "All / LLM / Non-LLM" toggle the operator asked for would ideally be a filter widget on Demographics, but declarative dashboards can't host runtime filter pills — that's v0.2.0 widget work (already in PLAN.md). Pragmatic v0.1.4 alternative: ship a parallel **Non-LLM Traffic** dashboard so the operator has three side-by-side comparison points (Demographics = All, LLM Traffic = LLM-only, Non-LLM Traffic = inverse). When v0.2.0 ships the toggle, retire the Non-LLM mirror dashboard.

**Plan.**
1. **LLM Traffic dashboard** (`dashboards/llm_traffic.yaml`):
   - Add 2 new KPI stat tiles: **LLM Bounce Rate (%)** and **LLM Engagement Rate (%)**.
   - Add new bar-chart panel: **"LLM Sessions by country (top 25, last 30 days)"** — WHERE is_llm_referrer = true, GROUP BY country.
   - Add new table panel: **"LLM sessions by country × referrer (last 30 days)"** — country, llm_referrer_label, sessions, engaged_sessions, key_events, avg_session_duration, bounce_rate. Lets operator slice "ChatGPT from US vs Perplexity from Germany".
   - Enrich the existing landing-pages-by-referrer table with `bounce_rate` and `engagement_rate` columns.
2. **New Non-LLM Traffic dashboard** (`dashboards/non_llm_traffic.yaml`):
   - 7 KPI tiles: Sessions / Engaged sessions / Key events / Session key event rate / Avg session duration / Bounce rate / Engagement rate, all WHERE is_llm_referrer = false.
   - Bar chart: "Top traffic sources (session_source)" — since `llm_referrer_label` is empty for non-LLM rows, source/medium is the meaningful dimension.
   - Bar chart: "Non-LLM Sessions by country (top 25)".
   - Table: "Non-LLM sessions by country × source" with quality metrics.
   - Line chart: "Non-LLM daily sessions trend (last 90 days)".
   - Table: "Top landing pages (non-LLM)" with quality metrics.
3. **Manifest** (`plugin.yaml`):
   - Bump `version: 0.1.4`.
   - Add navigation entry "Non-LLM Traffic" (icon `TrendingUp`) between LLM Traffic and Demographics.
   - Add `dashboards[]` entry `non_llm_traffic`.
4. **`api/routes.py`** — bump health-check version string to `"0.1.4"`.
5. **PLAN/CHANGELOG**: this entry + paired CHANGELOG `[0.1.4]`. Note in CHANGELOG that the Non-LLM dashboard is a stopgap until v0.2.0's filter toggle widget retires it.

**Test plan.**
- YAML parses for both `llm_traffic.yaml` and `non_llm_traffic.yaml`
- `git ls-remote --tags origin` shows `v0.1.4`
- Install v0.1.4 → `health-check` reports `"version":"0.1.4"`
- Left nav: **Property | LLM Traffic | Non-LLM Traffic | Demographics | Settings**
- LLM Traffic shows the two new KPI tiles + the country bar + the country × referrer table populated with real data
- Non-LLM Traffic populates all 7 KPI tiles + the source/country panels
- Spot-check arithmetic: `LLM Traffic.Sessions(30d) + Non-LLM Traffic.Sessions(30d) ≈ Demographics.Sessions(30d)` (small discrepancy possible because Demographics drops rows where country='')
- Spot-check quality metrics: bounce rate values fall in 0–100% range; engagement rate complements bounce rate roughly

**CHANGELOG stub.** See `CHANGELOG.md` `[0.1.4]`.

---

### v0.1.5 — Landing-page quality quadrant widget

**Ticket.** The "Landing pages by LLM referrer" table is dense — eight columns of numbers means the operator has to scan-and-compare to find which landing pages are pulling high-quality LLM traffic. Operator asked for "data viz to make this lively". Add a quadrant bubble chart above the existing table so signal jumps out at a glance.

**Plan.**
1. **New route** `GET /api/plugins/google-analytics/llm-landing-pages-quality` — analyst-auth — returns the same rows the existing table query produces (`landing_page`, `llm_referrer_label`, `sessions`, `engaged_sessions`, `key_events`, `avg_session_duration`, `bounce_rate`, `engagement_rate`), top 100 by sessions, last 30 days, `is_llm_referrer = true`. JSON shape: `{rows: [...], as_of: "..."}`.
2. **New widget** `widget/LLMLandingPagesQuadrant.tsx`:
   - recharts ScatterChart, ResponsiveContainer.
   - X-axis = bounce_rate (0–100), Y-axis = avg_session_duration (sec). Both axes have clear labels.
   - Z-axis = sessions (bubble area scale).
   - Color by LLM referrer (one `<Scatter>` per referrer for native legend support). Use brand-ish palette: ChatGPT green, Gemini blue, Perplexity teal, Claude orange, etc., with a fallback color cycle for unknowns.
   - Custom Tooltip shows landing page + all metrics.
   - Empty state: "No LLM traffic yet — run a sync."
   - Loading + error states.
   - No quadrant tinting (would clutter); rely on axis labels.
3. **Add recharts ^2.13.0 to `widget/package.json` dependencies** (avizo-jira parity).
4. **Wire into `dashboards/llm_traffic.yaml`** — new panel `type: custom, component: LLMLandingPagesQuadrant`, positioned in `row: 3, col: 0..4` (full width), **above** the existing landing-pages table (which moves to row 4).
5. **Manifest** — bump `version: 0.1.5`, add `frontend.components[]` entry for `LLMLandingPagesQuadrant` → `widget/dist/LLMLandingPagesQuadrant.js`.
6. **Health-check version** → `"0.1.5"`.

**Test plan.**
- `npm run typecheck` clean
- `./build.sh` produces `widget/dist/LLMLandingPagesQuadrant.js`
- Bundle hygiene greps pass on both bundles (existing + new)
- Install v0.1.5 — `health-check` returns `"0.1.5"`, `routes_registered: true`
- LLM Traffic dashboard renders the bubble chart above the table
- Hovering a bubble shows landing page + full metrics
- Multiple referrers show as distinct colors in the legend
- Empty-data state renders cleanly if no LLM traffic

**CHANGELOG stub.** See `CHANGELOG.md` `[0.1.5]`.

---

### v0.1.6 — Hotfix: quadrant widget YAML shape

**Ticket.** v0.1.5 shipped with `component: LLMLandingPagesQuadrant` at the top level of a `widgets:[]` entry instead of nested under `config:`. Result: LLM Traffic dashboard crashed with `Cannot read properties of undefined (reading 'component')` — the renderer reads `widget.config.component`, found `widget.config` undefined, crashed. The working pattern in `plugin-beehiiv-analytics/dashboards/overview.yaml` puts `component:` inside `config:`. Top-level `component:` only works under `panels:` (single-panel dashboard pattern used by `dashboards/connect.yaml`).

**Plan.**
1. `dashboards/llm_traffic.yaml` — wrap `component: LLMLandingPagesQuadrant` in `config:`. Leave a comment explaining the gotcha.
2. Bump `version: 0.1.6` and health-check.

**Test plan.**
- `health-check` returns `"version":"0.1.6"`
- LLM Traffic dashboard renders without the crash banner
- Quadrant bubble chart appears between row-2 panels and the existing table

**CHANGELOG stub.** See `CHANGELOG.md` `[0.1.6]`.

---

### v0.1.7 — SEO milestone Phase 0: sync expansion (data groundwork)

**Ticket.** Operator dropped `~/devhub/ga4_seo_dashboard_ideas.md` — a 10-dashboard GA4-only SEO roadmap (organic landing-page performance, content quality/decay, SEO funnel, topic clusters, conversion intelligence, engagement depth, returning visitors, device/UX, anomalies). Decision (2026-05-23): build these as **dashboards inside this plugin** (not a separate plugin — reuses OAuth/sync/schema). Operator's GA4 is an **affiliate property with no revenue tracking**, so `key_events` is the value metric throughout — skip `totalRevenue` and all revenue-shaped panels.

Phase 0 is data groundwork: the existing `ga_sessions_daily` cube can't carry the SEO metrics (it already has 7 dims + 7 metrics; GA4's Data API caps a report at 9 dims / 10 metrics, and the SEO dims+metrics would exceed the metric cap). So add a **second SEO-tuned report + table** alongside the existing cube. Zero regression risk to the working LLM dashboards. No new dashboards in this release — those are Phase 1+ (v0.2.0+).

**Plan.**
1. **Migration `002_seo_landing.sql`** (+ `_down`): new table `ga_seo_landing_daily`.
   - Dimensions (PK): `property_id, date, landing_page, channel_group, device_category, new_vs_returning`.
   - Metrics, all stored as **sum-able base values** so dashboard SQL can derive ratios correctly (never store pre-computed averages we'd have to re-average): `sessions, engaged_sessions, key_events, user_engagement_duration` (total seconds), `screen_page_views, scrolled_users, total_users, new_users`, plus `bounce_rate` (GA4 ratio, sessions-weighted in SQL like the existing cube).
   - Indexes: `(property_id, date DESC)` and a partial index on `channel_group` for the dominant organic filter.
2. **Sync** (`src/google_analytics_sync.py`): after the existing LLM report + rollup, run a **second `run_report`** with:
   - `SEO_DIMENSIONS = ["date","landingPage","sessionDefaultChannelGroup","deviceCategory","newVsReturning"]`
   - `SEO_METRICS = ["sessions","engagedSessions","keyEvents","userEngagementDuration","screenPageViews","scrolledUsers","bounceRate","totalUsers","newUsers"]`
   - Same date window as the main report; upsert into `ga_seo_landing_daily`.
   - **Wrap the SEO report in try/except** (GA4 system boundary): `landingPage` × `newVsReturning` × `scrolledUsers` is an unproven combo that may return a GA4 "incompatible dimensions/metrics" error. If it fails, log a clear warning + record `seo_report_error` in `ga_sync_state` and continue — the LLM sync must not break. Sync logs surface in `/system/logs` (source=sync), so the operator can see the failure.
3. **Manifest** — register `ga_seo_landing_daily` in `databases.postgres.tables`; bump `version: 0.1.7`.
4. **Health-check** — bump to `"0.1.7"`, add `seo_rows_count`.

**Test plan.**
- `git ls-remote --tags origin` shows `v0.1.7`
- Install v0.1.7, run migration (operator may need to re-run the migration / reinstall)
- **Run a sync, then watch `/system/logs` (source=sync)**: confirm no `seo_report_error`. If GA4 returns an incompatibility error, the warning will name the offending combo — we drop/split the metric in a follow-up.
- `health-check` → `"version":"0.1.7"`, `seo_rows_count > 0`
- Spot-check `ga_seo_landing_daily`: `SELECT channel_group, count(*) FROM ga_seo_landing_daily GROUP BY 1` shows expected channels incl. "Organic Search"
- Confirm scroll data is non-zero IF the GA4 property has enhanced-measurement "scroll" enabled (else `scrolled_users` will be 0 — caveat, not a bug)
- **Re-sync caveat**: new table is empty until a sync runs; the first sync backfills 90 days into it

**Caveats / known follow-ups.**
- `scrolledUsers` requires GA4 Enhanced Measurement "scroll" event (on by default). If disabled, scroll dashboards will be empty.
- Bounce-rate display inconsistency carried from v0.1.4: GA4 `bounceRate` is a 0–1 ratio, but the LLM landing-pages table shows it raw under a "(%)" header (e.g. 0.13 = 13%). Engagement rate is correctly ×100. Worth a small display-consistency fix in a patch — tracked here, not fixed in Phase 0.

**CHANGELOG stub.** See `CHANGELOG.md` `[0.1.7]`.

---

### v0.2.0 — SEO Phase 1: Organic Landing Page Performance dashboard

**Ticket.** First SEO dashboard (idea #1 from `ga4_seo_dashboard_ideas.md`), built on the `ga_seo_landing_daily` table from v0.1.7. The headline "decision dashboard": a sortable organic landing-page performance table plus KPI tiles, scoped to `channel_group = 'Organic Search'`. Goal — surface traffic pages, conversion pages, weak-converting pages, and hidden gems. No revenue (affiliate property), so `key_events` is the conversion/value metric.

**Plan.**
1. **New dashboard** `dashboards/organic_landing.yaml`:
   - KPI tiles (Organic Search, last 30 days): Organic sessions · Engaged sessions · Engagement rate % · Avg engagement time (sec) · Conversions (key_events) · Conversion rate % · Returning users % · Scroll rate %.
   - Bar chart: Top organic landing pages by sessions (top 25).
   - **Headline sortable table**: per landing page — sessions, engaged sessions, engagement rate, avg engagement time, conversions, conversion rate, scroll rate, returning %.
   - Line chart: Organic daily sessions trend (90 days).
   - All ratios derived in SQL from the sum-able base metrics (engagement rate = engaged/sessions, avg engagement time = user_engagement_duration/sessions, scroll rate = scrolled_users/total_users, returning % = (total_users-new_users)/total_users, conversion rate = key_events/sessions).
2. **Manifest**: bump `version: 0.2.0`; add nav entry "Organic Pages" (icon `Search`) after Demographics; add `organic_landing` dashboard entry.
3. **Health-check** → `"0.2.0"`.

**Test plan.**
- YAML parses
- `git ls-remote --tags origin` shows `v0.2.0`
- Install v0.2.0 → `health-check` `"version":"0.2.0"`
- Nav shows "Organic Pages"
- **Depends on v0.1.7 SEO sync having populated `ga_seo_landing_daily`** — if `seo_rows_count = 0`, the dashboard renders empty (fallback_empty) until a clean sync runs
- KPI tiles populate; engagement rate / conversion rate / returning % / scroll rate all fall in 0–100% range
- Table sorts by sessions; spot-check a known landing page against the LLM table where they overlap (organic ≠ LLM, so not identical, but sanity)

**Caveat.** Returning-users and scroll metrics depend on GA4 data quality (new_vs_returning attribution; Enhanced Measurement scroll). If scroll is disabled, scroll-rate column reads 0.

**CHANGELOG stub.** See `CHANGELOG.md` `[0.2.0]`.

---

### v0.2.x+ — Remaining SEO dashboards & polish (not yet ticketed)

Remaining roadmap dashboards (build order TBD with operator): #3 Content Decay, #5 Topic Clusters, #6 Conversion Intelligence (scatter), #9 Device & UX, #10 Anomaly. Plus:

- Custom React widgets matching avizo-jira-style: TrendCards strip with sparklines + deltas (the dash1 cards have sparklines already), recharts trend chart with bars colored vs trailing average.
- World-map widget for Sessions-by-country (currently a horizontal bar — dash4 shows a bubble map).
- LLM-Referrer filter pills at the top of LLM Traffic tab (filter every panel by ChatGPT / Gemini / etc).
- **All / LLM / Non-LLM filter toggle widget on Demographics** (retires v0.1.4's stand-alone Non-LLM Traffic dashboard once shipped). Single-tab dynamic filter pills, fetches via a new endpoint that takes a `filter=llm|non_llm|all` query param. Eliminates the dashboard-multiplication trade-off accepted in v0.1.4.
- Multi-property sync — currently single-property. v0.2.0 could maintain `is_selected` per-account and sync all selected.
- Real-time / live data via the GA Realtime API (different endpoint family).
- Custom event reporting beyond `key_events` — needs an event-config UI on Settings.
- ~~Once SDK ships `set_credential` (B-NNN), migrate OAuth tokens off `ga_sync_state` into the encrypted credential broker.~~ Done in v0.1.2 via B312 (core-owned OAuth callback path).
- Drop the now-unused `ga_oauth_state` table in a dedicated migration (left in place by v0.1.2 to avoid migration churn).

---

<!--
Template for subsequent versions — copy-paste and fill in.
-->
