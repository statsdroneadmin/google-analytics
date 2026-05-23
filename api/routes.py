"""
api/routes.py — HTTP routes for google-analytics.

Routes:
  GET  /health-check                — version + counts (analyst auth)
  POST /auth/start                  — kicks off OAuth dance, returns Google's consent URL
  POST /sync-now                    — enqueue a manual sync (analyst)
  GET  /properties                  — list GA4 properties the connected user has access to
  POST /properties/{id}/select      — set a property as the current sync target

OAuth dance flow (v0.1.2+, core-owned callback per B312):
  1. Operator clicks "Connect with Google" → POSTs to /auth/start
  2. We mint state via nousviz_sdk.start_oauth_flow (single-use, slug-bound,
     10-min TTL, hashed on the core side), build Google's auth URL with the
     state= parameter, return URL in the response
  3. Frontend opens that URL in a new tab
  4. User authorizes; Google redirects to NousViz core's public callback at
     GET /api/oauth/callback/google-analytics (NOT this plugin's API surface)
  5. Core validates state, imports api.oauth:handle_callback per the manifest,
     stores returned credentials encrypted, 302s the browser back to
     /plugin/google-analytics/settings with ?oauth=connected (or
     ?oauth_error=<code> on failure)

Reference: docs/03-data-and-routes.md, B312 plugin-author docs (§5.12).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from nousviz_sdk import (
    get_pg_conn,
    DictCursor,
    get_credential,
    log_event,
    start_oauth_flow,
)
from nousviz_sdk.settings import get_connection_field


_PLUGIN_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_PLUGIN_SRC) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_SRC))


router = APIRouter()
PLUGIN_SLUG = "google-analytics"
BASE = f"/plugins/{PLUGIN_SLUG}"


def _require_analyst(request: Request) -> str:
    identity = getattr(request.state, "user_identity", None)
    if not identity:
        raise HTTPException(status_code=401, detail="Auth required")
    return identity


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_action_run(*, job_id: str, status: str, duration_ms: int, detail: dict[str, Any]) -> None:
    try:
        with get_pg_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO job_runs (
                    job_id, status, source, started_at, completed_at,
                    duration_ms, details
                )
                VALUES (%s, %s, 'manual', now(), now(), %s, %s::jsonb)
                """,
                (job_id, status, duration_ms, json.dumps(detail)),
            )
            conn.commit()
    except Exception as exc:
        log_event("warning", f"Failed to write job_runs row for {job_id}", detail={"error": str(exc)})


# ── Health ──────────────────────────────────────────────────────────────────


@router.get(f"{BASE}/health-check")
def health_check(_: str = Depends(_require_analyst)) -> dict[str, Any]:
    """Liveness + version + row counts. Auth-gated per v0.3.5 SDK guidance
    (skeleton health_check needs Depends(_require_analyst) — even diagnostic
    routes can leak telemetry to unauthenticated callers)."""
    try:
        with get_pg_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT count(*) FROM ga_properties")
            (props_n,) = cur.fetchone()
            cur.execute("SELECT count(*) FROM ga_sessions_daily")
            (rows_n,) = cur.fetchone()
            cur.execute("SELECT count(*) FROM ga_seo_landing_daily")
            (seo_rows_n,) = cur.fetchone()
            cur.execute("""
                SELECT property_id FROM ga_properties WHERE is_selected LIMIT 1
            """)
            sel = cur.fetchone()
        return {
            "plugin": PLUGIN_SLUG,
            "version": "0.1.7",
            "ok": True,
            "properties_count": props_n,
            "sessions_rows_count": rows_n,
            "seo_rows_count": seo_rows_n,
            "selected_property_id": sel[0] if sel else None,
            "as_of": _now_iso(),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Health check failed: {e}")


# ── OAuth: start ────────────────────────────────────────────────────────────


@router.post(f"{BASE}/auth/start")
def auth_start(request: Request, identity: str = Depends(_require_analyst)) -> dict[str, Any]:
    """First leg of the OAuth dance — mint a state token via the SDK helper
    (core-side storage, 10-min TTL, slug-bound, hashed), build Google's
    consent URL, return the URL for the frontend to open in a new tab."""
    from google_analytics_client import build_auth_url

    client_id    = get_connection_field(PLUGIN_SLUG, "client_id")
    redirect_uri = get_connection_field(PLUGIN_SLUG, "redirect_uri")
    if not client_id or not redirect_uri:
        return {
            "ok": False,
            "level": "warning",
            "toast": "OAuth Client ID + Redirect URI must be saved before clicking Connect.",
        }

    # start_oauth_flow stores user_id as a FK to users.id (UUID). Passing
    # the auth-identity string (email/username) silently produces a state
    # row that core's callback can't reconcile → invalid_state with no
    # log trail. Fail fast here instead.
    real_user_id = getattr(request.state, "real_user_id", None)
    if not real_user_id:
        raise HTTPException(
            status_code=401,
            detail="real_user_id missing — request must carry X-Session-Token",
        )

    state = start_oauth_flow(
        plugin_slug=PLUGIN_SLUG,
        user_id=real_user_id,
        return_to=f"/plugin/{PLUGIN_SLUG}/settings",
    )

    url = build_auth_url(client_id=client_id, redirect_uri=redirect_uri, state=state)
    log_event("info", "OAuth dance started", detail={"user": identity})
    return {
        "ok": True,
        "level": "info",
        "toast": "Opening Google's consent screen…",
        "navigate": url,   # frontend handles opening in a new tab if needed
    }


# ── Properties (for the dropdown on Settings) ──────────────────────────────


@router.get(f"{BASE}/properties")
def list_properties(_: str = Depends(_require_analyst)) -> dict[str, Any]:
    """Returns GA4 properties + the current selection. Powers a dropdown
    on the Settings tab. Empty list before OAuth completes."""
    with get_pg_conn() as conn:
        cur = DictCursor(conn.cursor())
        cur.execute("""
            SELECT property_id, account_id, account_name, property_name, is_selected
            FROM ga_properties
            ORDER BY account_name, property_name
        """)
        rows = [dict(r) for r in cur.fetchall()]
    return {"properties": rows, "as_of": _now_iso()}


@router.post(f"{BASE}/properties/{{property_id}}/select")
def select_property(property_id: str, _: str = Depends(_require_analyst)) -> dict[str, Any]:
    """Mark one property as the current sync target. is_selected is
    cleared on all others — single-property sync in v0.1.0."""
    with get_pg_conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE ga_properties SET is_selected = false WHERE is_selected")
        cur.execute(
            "UPDATE ga_properties SET is_selected = true WHERE property_id = %s RETURNING property_name",
            (property_id,),
        )
        row = cur.fetchone()
        conn.commit()
    if not row:
        raise HTTPException(status_code=404, detail=f"Property {property_id} not found")
    return {
        "ok": True,
        "level": "info",
        "toast": f"Selected '{row[0]}'. Click Run sync to pull data.",
        "selected_property_id": property_id,
    }


@router.post(f"{BASE}/properties/refresh")
def refresh_properties(_: str = Depends(_require_analyst)) -> dict[str, Any]:
    """Re-fetch GA4 accountSummaries from Google using the stored refresh
    token and upsert ga_properties. Useful when the initial OAuth
    callback's summaries fetch failed silently, or when the operator
    added a new GA4 property in Google and wants it to show up here.

    Reads `google_refresh_token` from encrypted credentials (stored
    during the OAuth dance via api/oauth.py:handle_callback).
    """
    from google_analytics_client import (
        AdminClient,
        GoogleAnalyticsError,
        refresh_access_token,
    )

    client_id     = get_connection_field(PLUGIN_SLUG, "client_id")
    client_secret = get_credential(PLUGIN_SLUG, "client_secret")
    refresh_token = get_credential(PLUGIN_SLUG, "google_refresh_token")
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=400,
            detail="OAuth Client ID + Secret must be saved on the Settings tab.",
        )
    if not refresh_token:
        raise HTTPException(
            status_code=400,
            detail="Not connected to Google. Click 'Connect with Google' on the Settings tab first.",
        )

    try:
        new_tokens = refresh_access_token(
            refresh_token=refresh_token,
            client_id=client_id,
            client_secret=client_secret,
        )
        access_token = new_tokens["access_token"]
        admin = AdminClient(access_token=access_token)
        summaries = admin.list_account_summaries()
    except GoogleAnalyticsError as e:
        log_event("error", "Properties refresh failed", detail={"error": str(e), "status": e.status_code})
        raise HTTPException(status_code=502, detail=f"Google API error: {e}")

    count = _upsert_account_summaries(summaries)
    log_event("info", "Properties refreshed from Google", detail={"count": count})
    return {
        "ok": True,
        "level": "info",
        "count": count,
        "toast": f"Refreshed — {count} GA4 propert{'y' if count == 1 else 'ies'} available.",
    }


def _upsert_account_summaries(summaries: list[dict[str, Any]]) -> int:
    """Walk a /accountSummaries response, upsert ga_properties rows, return count."""
    count = 0
    with get_pg_conn() as conn:
        cur = conn.cursor()
        for acc in summaries:
            account_id   = acc.get("name", "").replace("accountSummaries/", "")
            account_name = acc.get("displayName", "")
            for prop in acc.get("propertySummaries") or []:
                prop_full = prop.get("property", "")
                prop_id   = prop_full.replace("properties/", "")
                if not prop_id:
                    continue
                cur.execute(
                    """
                    INSERT INTO ga_properties
                        (property_id, account_id, account_name, property_name,
                         raw_data, last_synced_at)
                    VALUES (%s, %s, %s, %s, %s::jsonb, now())
                    ON CONFLICT (property_id) DO UPDATE SET
                        account_id     = EXCLUDED.account_id,
                        account_name   = EXCLUDED.account_name,
                        property_name  = EXCLUDED.property_name,
                        raw_data       = EXCLUDED.raw_data,
                        last_synced_at = now()
                    """,
                    (
                        prop_id,
                        account_id,
                        account_name,
                        prop.get("displayName", ""),
                        json.dumps(prop),
                    ),
                )
                count += 1
        conn.commit()
    return count


# ── LLM Landing Pages quality (backs the LLMLandingPagesQuadrant widget) ───


@router.get(f"{BASE}/llm-landing-pages-quality")
def llm_landing_pages_quality(_: str = Depends(_require_analyst)) -> dict[str, Any]:
    """Top 100 LLM (landing_page × referrer) rows over the last 30 days
    with quality metrics. Drives the quadrant bubble chart on LLM Traffic.

    Returns the same shape as the dashboard's `Landing pages by LLM
    referrer` table — kept consistent on purpose so the operator can
    cross-check the chart against the table without surprises.
    """
    sql = """
        SELECT
          landing_page,
          llm_referrer_label                                       AS llm_referrer,
          SUM(sessions)::int                                       AS sessions,
          SUM(engaged_sessions)::int                               AS engaged_sessions,
          SUM(key_events)::int                                     AS key_events,
          ROUND(
            SUM(average_session_duration * sessions) / NULLIF(SUM(sessions), 0)::numeric,
            1
          )::float                                                 AS avg_session_duration,
          ROUND(
            SUM(bounce_rate * sessions) / NULLIF(SUM(sessions), 0)::numeric,
            2
          )::float                                                 AS bounce_rate,
          ROUND(
            (SUM(engaged_sessions)::numeric / NULLIF(SUM(sessions), 0)::numeric) * 100,
            2
          )::float                                                 AS engagement_rate
        FROM ga_sessions_daily
        WHERE is_llm_referrer = true
          AND date >= CURRENT_DATE - INTERVAL '30 days'
        GROUP BY landing_page, llm_referrer_label
        ORDER BY sessions DESC
        LIMIT 100
    """
    with get_pg_conn() as conn:
        cur = DictCursor(conn.cursor())
        cur.execute(sql)
        rows = [dict(r) for r in cur.fetchall()]
    return {"rows": rows, "as_of": _now_iso()}


# ── Run sync ────────────────────────────────────────────────────────────────


@router.post(f"{BASE}/sync-now")
def sync_now(_: str = Depends(_require_analyst)) -> dict[str, Any]:
    job_id = f"sync:{PLUGIN_SLUG}"
    try:
        with get_pg_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM job_runs
                    WHERE job_id = %s
                      AND status IN ('queued', 'running', 'cancelling', 'paused')
                )
                """,
                (job_id,),
            )
            (active,) = cur.fetchone()
            if active:
                return {
                    "level": "warning",
                    "toast": "A sync is already running.",
                    "navigate": f"/plugin/{PLUGIN_SLUG}/llm_traffic",
                }
            cur.execute(
                """
                INSERT INTO job_runs (job_id, status, source, started_at, details)
                VALUES (%s, 'queued', 'manual', now(), %s::jsonb)
                RETURNING id
                """,
                (job_id, json.dumps({"via": "plugin_action"})),
            )
            row = cur.fetchone()
            if row is None:
                conn.rollback()
                raise RuntimeError("INSERT into job_runs returned no row")
            run_id = row[0]
            conn.commit()
        return {
            "level": "info",
            "toast": f"Sync queued (job #{run_id}). Initial backfill is 90 days; may take a few minutes.",
            "navigate": f"/plugin/{PLUGIN_SLUG}/llm_traffic",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not enqueue sync: {e}")
