"""
src/google_analytics_sync.py — Sync script for google-analytics.

Pipeline (one run):
  1. Read OAuth client_id (connection setting), client_secret + refresh_token
     (encrypted credentials, stored by core via api/oauth.py:handle_callback
     during the OAuth dance — see B312).
  2. Mint a fresh access_token from the refresh_token (Google access tokens
     last 1 h, syncs run 12 h apart — never worth caching).
  3. Look up the selected GA4 property from ga_properties.
  4. Determine the sync window:
       - First run → 90 days back
       - Incremental → last successful sync + 7-day overlap
       (GA4 data settles within 24-48h, overlap absorbs late attribution)
  5. runReport against the GA4 Data API for the dimension cube the
     dashboards consume (date × landing_page × country × device ×
     session_source × session_referrer × session_medium).
  6. Detect LLM referrer per row, write to ga_sessions_daily.
  7. Roll up to ga_landing_pages_daily for the dash3 table.
  8. Update sync state.

Reference: docs/06-sync-and-jobs.md, google_analytics_integration_requirements.docx
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from nousviz_sdk.sync import BaseSyncScript
from nousviz_sdk.jobs import heartbeat, check_cancelled
from nousviz_sdk import (
    get_pg_conn,
    get_credential,
    log_event,
)
from nousviz_sdk.settings import get_connection_field

# Slug-prefixed sibling import (G-1 isolation).
from google_analytics_client import (
    AdminClient,
    DataClient,
    GoogleAnalyticsError,
    refresh_access_token,
    llm_referrer_label,
)


PLUGIN_SLUG = "google-analytics"
INITIAL_BACKFILL_DAYS = 90
INCREMENTAL_OVERLAP_DAYS = 7

# GA4 dimension + metric tuples sent in runReport. These together form
# the cube ga_sessions_daily caches.
DIMENSIONS = [
    "date",
    "landingPage",
    "country",
    "deviceCategory",
    "sessionSource",
    "sessionMedium",
    "pageReferrer",       # full referrer URL — drives LLM detection
]
METRICS = [
    "sessions",
    "engagedSessions",
    "keyEvents",
    "totalUsers",
    "activeUsers",
    "averageSessionDuration",
    "bounceRate",
]

# SEO-tuned report (v0.1.7, Phase 0). Separate from the LLM cube above
# because GA4 caps a report at 9 dimensions / 10 metrics and the combined
# set would exceed it. Populates ga_seo_landing_daily. All metrics are
# sum-able base values — ratios are derived in dashboard SQL.
SEO_DIMENSIONS = [
    "date",
    "landingPage",
    "sessionDefaultChannelGroup",
    "deviceCategory",
    "newVsReturning",
]
SEO_METRICS = [
    "sessions",
    "engagedSessions",
    "keyEvents",
    "userEngagementDuration",
    "screenPageViews",
    "scrolledUsers",
    "totalUsers",
    "newUsers",
    "bounceRate",
]


class GoogleAnalyticsSync(BaseSyncScript):
    plugin_id = PLUGIN_SLUG

    def run(self, since: str | None = None) -> dict[str, Any]:
        # 1. Credentials
        client_id     = get_connection_field(PLUGIN_SLUG, "client_id")
        client_secret = get_credential(PLUGIN_SLUG, "client_secret")
        if not client_id or not client_secret:
            raise RuntimeError(
                "OAuth credentials not configured. Save Client ID + Client Secret "
                "on the Settings tab, then click 'Connect with Google'."
            )

        # 2. Refresh token (stored encrypted by core via api/oauth.py:handle_callback
        # during the OAuth dance — see B312). Always mint a fresh access_token;
        # caching it would buy nothing since syncs run 12 h apart and access
        # tokens expire after 1 h.
        refresh_token = get_credential(PLUGIN_SLUG, "google_refresh_token")
        if not refresh_token:
            raise RuntimeError(
                "Not connected to Google. Click 'Connect with Google' on the "
                "Settings tab to authorize the plugin."
            )

        log_event("info", "Minting GA access token from refresh token")
        new_tokens = refresh_access_token(
            refresh_token=refresh_token,
            client_id=client_id,
            client_secret=client_secret,
        )
        access_token = new_tokens["access_token"]

        # 3. Selected property
        property_id = self._read_selected_property()
        if not property_id:
            raise RuntimeError(
                "No GA4 property selected. Pick one from the dropdown on the "
                "Settings tab after connecting with Google."
            )
        log_event("info", f"GA sync starting for property {property_id}")
        heartbeat(progress={"phase": "credentials_ok", "property_id": property_id})

        # 4. Sync window
        last_sync = self._read_last_sync_date()
        if last_sync is None:
            start_date = (datetime.now(timezone.utc).date()
                          - timedelta(days=INITIAL_BACKFILL_DAYS))
            log_event("info", f"First run — backfilling {INITIAL_BACKFILL_DAYS} days from {start_date}")
        else:
            start_date = last_sync - timedelta(days=INCREMENTAL_OVERLAP_DAYS)
            log_event("info", f"Incremental sync from {start_date} (last_sync={last_sync})")
        end_date = datetime.now(timezone.utc).date()

        # 5. runReport
        if check_cancelled():
            return {"cancelled": True, "phase": "before_runreport"}
        client = DataClient(access_token=access_token)
        report = client.run_report(
            property_id=property_id,
            dimensions=DIMENSIONS,
            metrics=METRICS,
            date_ranges=[{"startDate": start_date.isoformat(), "endDate": end_date.isoformat()}],
        )
        rows = report.get("rows") or []
        log_event("info", f"GA returned {len(rows)} rows")
        heartbeat(progress={"phase": "report_fetched", "rows": len(rows)})

        # 6. Upsert ga_sessions_daily
        rows_written = 0
        for batch in self._batches(rows, size=500):
            if check_cancelled():
                return {"cancelled": True, "phase": "writing", "rows_written": rows_written}
            self._upsert_sessions_batch(property_id, batch)
            rows_written += len(batch)
            if rows_written % 5000 == 0:
                heartbeat(progress={"phase": "writing", "rows_written": rows_written})

        # 7. Roll up landing pages
        self._rollup_landing_pages(property_id, start_date, end_date)

        # 8. SEO report (Phase 0) — second runReport into ga_seo_landing_daily.
        # Non-fatal: a GA4 incompatible-dimensions/metrics error here must
        # not lose the LLM cube we already wrote above.
        seo_rows_written = self._sync_seo_landing(client, property_id, start_date, end_date)

        # 9. Sync state checkpoint
        self._update_sync_state({
            "last_sync_date": end_date.isoformat(),
            "rows_written": rows_written,
            "seo_rows_written": seo_rows_written,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        })

        log_event(
            "info",
            f"GA sync complete: {rows_written} session rows, {seo_rows_written} SEO rows for property {property_id}",
        )
        return {
            "property_id": property_id,
            "rows_written": rows_written,
            "rows_returned": len(rows),
            "seo_rows_written": seo_rows_written,
        }

    # ── SEO landing report (Phase 0) ─────────────────────────────────────

    def _sync_seo_landing(
        self, client: DataClient, property_id: str, start_date: date, end_date: date
    ) -> int:
        """Run the SEO-tuned report and upsert into ga_seo_landing_daily.

        Wrapped so a GA4 'incompatible dimensions/metrics' error (the
        landingPage × newVsReturning × scrolledUsers combo is unproven on
        arbitrary properties) degrades to a logged warning instead of
        failing the whole sync. The error is recorded in ga_sync_state so
        it's visible without scraping logs.
        """
        try:
            report = client.run_report(
                property_id=property_id,
                dimensions=SEO_DIMENSIONS,
                metrics=SEO_METRICS,
                date_ranges=[{"startDate": start_date.isoformat(), "endDate": end_date.isoformat()}],
            )
        except GoogleAnalyticsError as e:
            log_event(
                "warning",
                "SEO report failed — leaving ga_seo_landing_daily unchanged this run",
                detail={"error": str(e), "status": e.status_code},
            )
            self._record_seo_error(str(e))
            return 0

        rows = report.get("rows") or []
        log_event("info", f"SEO report returned {len(rows)} rows")
        heartbeat(progress={"phase": "seo_report_fetched", "rows": len(rows)})

        written = 0
        for batch in self._batches(rows, size=500):
            if check_cancelled():
                return written
            self._upsert_seo_batch(property_id, batch)
            written += len(batch)
        return written

    def _upsert_seo_batch(self, property_id: str, rows: list[dict[str, Any]]) -> None:
        with get_pg_conn() as conn:
            cur = conn.cursor()
            for row in rows:
                dims = [d.get("value", "") for d in row.get("dimensionValues") or []]
                mets = [m.get("value", "") for m in row.get("metricValues") or []]
                while len(dims) < len(SEO_DIMENSIONS):
                    dims.append("")
                while len(mets) < len(SEO_METRICS):
                    mets.append("0")

                date_str, landing_page, channel_group, device_category, new_vs_returning = dims[:5]
                try:
                    parsed_date = datetime.strptime(date_str, "%Y%m%d").date()
                except ValueError:
                    continue

                cur.execute(
                    """
                    INSERT INTO ga_seo_landing_daily (
                        property_id, date, landing_page, channel_group,
                        device_category, new_vs_returning,
                        sessions, engaged_sessions, key_events,
                        user_engagement_duration, screen_page_views, scrolled_users,
                        total_users, new_users, bounce_rate, last_synced_at
                    ) VALUES (
                        %s, %s, %s, %s,
                        %s, %s,
                        %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, now()
                    )
                    ON CONFLICT (property_id, date, landing_page, channel_group,
                                 device_category, new_vs_returning)
                    DO UPDATE SET
                        sessions                 = EXCLUDED.sessions,
                        engaged_sessions         = EXCLUDED.engaged_sessions,
                        key_events               = EXCLUDED.key_events,
                        user_engagement_duration = EXCLUDED.user_engagement_duration,
                        screen_page_views        = EXCLUDED.screen_page_views,
                        scrolled_users           = EXCLUDED.scrolled_users,
                        total_users              = EXCLUDED.total_users,
                        new_users                = EXCLUDED.new_users,
                        bounce_rate              = EXCLUDED.bounce_rate,
                        last_synced_at           = now()
                    """,
                    (
                        property_id, parsed_date, landing_page, channel_group,
                        device_category, new_vs_returning,
                        _safe_int(mets[0]), _safe_int(mets[1]), _safe_int(mets[2]),
                        _safe_float(mets[3]), _safe_int(mets[4]), _safe_int(mets[5]),
                        _safe_int(mets[6]), _safe_int(mets[7]), _safe_float(mets[8]),
                    ),
                )
            conn.commit()

    def _record_seo_error(self, message: str) -> None:
        with get_pg_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO ga_sync_state (key, value, updated_at)
                VALUES ('seo_report_error', %s::jsonb, now())
                ON CONFLICT (key) DO UPDATE SET
                    value = EXCLUDED.value,
                    updated_at = now()
                """,
                (json.dumps({"error": message, "at": datetime.now(timezone.utc).isoformat()}),),
            )
            conn.commit()

    # ── Database helpers ─────────────────────────────────────────────────

    def _read_selected_property(self) -> str | None:
        with get_pg_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT property_id FROM ga_properties WHERE is_selected LIMIT 1")
            row = cur.fetchone()
            return row[0] if row else None

    def _read_last_sync_date(self) -> date | None:
        with get_pg_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT value FROM ga_sync_state WHERE key = 'last_sync'")
            row = cur.fetchone()
            if not row:
                return None
            try:
                return datetime.fromisoformat(row[0]["last_sync_date"]).date()
            except (KeyError, TypeError, ValueError):
                return None

    def _upsert_sessions_batch(self, property_id: str, rows: list[dict[str, Any]]) -> None:
        # GA4 returns each row as {"dimensionValues": [{"value": "..."}, ...],
        # "metricValues": [{"value": "..."}, ...]} — positional, matches the
        # order of the DIMENSIONS / METRICS lists we sent.
        with get_pg_conn() as conn:
            cur = conn.cursor()
            for row in rows:
                dims = [d.get("value", "") for d in row.get("dimensionValues") or []]
                mets = [m.get("value", "") for m in row.get("metricValues") or []]

                # Defensive — if GA returns fewer fields than we asked for,
                # pad to avoid IndexError.
                while len(dims) < len(DIMENSIONS):
                    dims.append("")
                while len(mets) < len(METRICS):
                    mets.append("0")

                date_str, landing_page, country, device_category, source, medium, page_referrer = dims[:7]

                # Parse YYYYMMDD into a real DATE
                try:
                    parsed_date = datetime.strptime(date_str, "%Y%m%d").date()
                except ValueError:
                    continue  # skip bad date rows; shouldn't happen

                llm_label = llm_referrer_label(source, page_referrer)

                cur.execute(
                    """
                    INSERT INTO ga_sessions_daily (
                        property_id, date, landing_page, country, device_category,
                        session_source, session_medium, session_referrer,
                        sessions, engaged_sessions, key_events,
                        total_users, active_users,
                        average_session_duration, bounce_rate,
                        is_llm_referrer, llm_referrer_label, last_synced_at
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s,
                        %s, %s,
                        %s, %s,
                        %s, %s, now()
                    )
                    ON CONFLICT (property_id, date, landing_page, country, device_category,
                                 session_source, session_medium, session_referrer)
                    DO UPDATE SET
                        sessions                 = EXCLUDED.sessions,
                        engaged_sessions         = EXCLUDED.engaged_sessions,
                        key_events               = EXCLUDED.key_events,
                        total_users              = EXCLUDED.total_users,
                        active_users             = EXCLUDED.active_users,
                        average_session_duration = EXCLUDED.average_session_duration,
                        bounce_rate              = EXCLUDED.bounce_rate,
                        is_llm_referrer          = EXCLUDED.is_llm_referrer,
                        llm_referrer_label       = EXCLUDED.llm_referrer_label,
                        last_synced_at           = now()
                    """,
                    (
                        property_id, parsed_date, landing_page, country, device_category,
                        source, medium, page_referrer,
                        _safe_int(mets[0]), _safe_int(mets[1]), _safe_int(mets[2]),
                        _safe_int(mets[3]), _safe_int(mets[4]),
                        _safe_float(mets[5]), _safe_float(mets[6]),
                        bool(llm_label), llm_label,
                    ),
                )
            conn.commit()

    def _rollup_landing_pages(self, property_id: str, start_date: date, end_date: date) -> None:
        """Pre-aggregate (date × landing_page × llm_referrer_label) from the
        fact table into ga_landing_pages_daily. Lightweight — the dash3
        table queries this rolled-up table, not the full cube."""
        with get_pg_conn() as conn:
            cur = conn.cursor()
            # Wipe + reinsert the affected window. Idempotent and simple;
            # if the cube grew large we'd switch to per-row UPSERT.
            cur.execute(
                """
                DELETE FROM ga_landing_pages_daily
                WHERE property_id = %s AND date BETWEEN %s AND %s
                """,
                (property_id, start_date, end_date),
            )
            cur.execute(
                """
                INSERT INTO ga_landing_pages_daily
                    (property_id, date, landing_page, llm_referrer_label,
                     sessions, engaged_sessions, key_events, average_session_duration,
                     last_synced_at)
                SELECT
                    property_id, date, landing_page, llm_referrer_label,
                    SUM(sessions), SUM(engaged_sessions), SUM(key_events),
                    CASE WHEN SUM(sessions) > 0
                         THEN SUM(average_session_duration * sessions) / SUM(sessions)
                         ELSE 0 END,
                    now()
                FROM ga_sessions_daily
                WHERE property_id = %s AND date BETWEEN %s AND %s
                GROUP BY property_id, date, landing_page, llm_referrer_label
                """,
                (property_id, start_date, end_date),
            )
            conn.commit()

    def _update_sync_state(self, payload: dict[str, Any]) -> None:
        with get_pg_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO ga_sync_state (key, value, updated_at)
                VALUES ('last_sync', %s::jsonb, now())
                ON CONFLICT (key) DO UPDATE SET
                    value = EXCLUDED.value,
                    updated_at = now()
                """,
                (json.dumps(payload),),
            )
            conn.commit()

    @staticmethod
    def _batches(rows, size):
        for i in range(0, len(rows), size):
            yield rows[i:i + size]


# ── Helpers ────────────────────────────────────────────────────────────────


def _safe_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _safe_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


if __name__ == "__main__":
    GoogleAnalyticsSync().main()
