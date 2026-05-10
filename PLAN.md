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

### v0.2.0+ — Future polish (not yet ticketed)

- Custom React widgets matching avizo-jira-style: TrendCards strip with sparklines + deltas (the dash1 cards have sparklines already), recharts trend chart with bars colored vs trailing average.
- World-map widget for Sessions-by-country (currently a horizontal bar — dash4 shows a bubble map).
- LLM-Referrer filter pills at the top of LLM Traffic tab (filter every panel by ChatGPT / Gemini / etc).
- Multi-property sync — currently single-property. v0.2.0 could maintain `is_selected` per-account and sync all selected.
- Real-time / live data via the GA Realtime API (different endpoint family).
- Custom event reporting beyond `key_events` — needs an event-config UI on Settings.
- Once SDK ships `set_credential` (B-NNN), migrate OAuth tokens off `ga_sync_state` into the encrypted credential broker.

---

<!--
Template for subsequent versions — copy-paste and fill in.
-->
