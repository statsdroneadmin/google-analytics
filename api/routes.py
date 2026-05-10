"""
api/routes.py — HTTP routes for google-analytics.

Routes:
  GET  /health-check                — version + counts (analyst auth)
  POST /auth/start                  — kicks off OAuth dance, returns Google's consent URL
  GET  /auth/callback               — Google redirects here after user authorizes
  POST /sync-now                    — enqueue a manual sync (analyst)
  GET  /properties                  — list GA4 properties the connected user has access to
  POST /properties/{id}/select      — set a property as the current sync target

OAuth dance flow:
  1. Operator clicks "Connect with Google" → POSTs to /auth/start
  2. We mint a CSRF state token, save in ga_oauth_state, build Google's
     auth URL with state= parameter, return URL in the response
  3. Frontend opens that URL in a new tab
  4. User authorizes, Google redirects browser to /auth/callback?code=...&state=...
  5. We validate state, exchange code for tokens, store tokens in
     ga_sync_state, fetch accountSummaries, write to ga_properties,
     redirect browser back to /plugin/google-analytics/settings

Reference: docs/03-data-and-routes.md, google_analytics_integration_requirements.docx
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from nousviz_sdk import (
    get_pg_conn,
    DictCursor,
    get_credential,
    log_event,
)
from nousviz_sdk.settings import get_connection_field


_PLUGIN_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_PLUGIN_SRC) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_SRC))


router = APIRouter()
PLUGIN_SLUG = "google-analytics"
BASE = f"/plugins/{PLUGIN_SLUG}"

# Discard OAuth state tokens older than this. Long enough for the operator
# to take a coffee break mid-OAuth, short enough that an attacker can't
# replay a stolen state token a week later.
OAUTH_STATE_TTL_SECONDS = 600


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
            cur.execute("""
                SELECT property_id FROM ga_properties WHERE is_selected LIMIT 1
            """)
            sel = cur.fetchone()
        return {
            "plugin": PLUGIN_SLUG,
            "version": "0.1.1",
            "ok": True,
            "properties_count": props_n,
            "sessions_rows_count": rows_n,
            "selected_property_id": sel[0] if sel else None,
            "as_of": _now_iso(),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Health check failed: {e}")


# ── OAuth: start ────────────────────────────────────────────────────────────


@router.post(f"{BASE}/auth/start")
def auth_start(request: Request, identity: str = Depends(_require_analyst)) -> dict[str, Any]:
    """First leg of the OAuth dance — mint a CSRF state token, save it,
    build Google's consent URL, return the URL for the frontend to open."""
    from google_analytics_client import build_auth_url, make_state_token

    client_id    = get_connection_field(PLUGIN_SLUG, "client_id")
    redirect_uri = get_connection_field(PLUGIN_SLUG, "redirect_uri")
    if not client_id or not redirect_uri:
        return {
            "ok": False,
            "level": "warning",
            "toast": "OAuth Client ID + Redirect URI must be saved before clicking Connect.",
        }

    state = make_state_token()
    with get_pg_conn() as conn:
        cur = conn.cursor()
        # Sweep stale state tokens before insert.
        cur.execute(
            "DELETE FROM ga_oauth_state WHERE created_at < now() - interval '%s seconds'",
            (OAUTH_STATE_TTL_SECONDS,),
        )
        cur.execute(
            "INSERT INTO ga_oauth_state (state_token, user_identity) VALUES (%s, %s)",
            (state, identity),
        )
        conn.commit()

    url = build_auth_url(client_id=client_id, redirect_uri=redirect_uri, state=state)
    log_event("info", "OAuth dance started", detail={"user": identity})
    return {
        "ok": True,
        "level": "info",
        "toast": "Opening Google's consent screen…",
        "navigate": url,   # frontend handles opening in a new tab if needed
    }


# ── OAuth: callback ─────────────────────────────────────────────────────────


def _complete_oauth(code: str, state: str, error: str | None):
    """Shared OAuth completion logic — used by both /auth/callback (the
    direct Google-redirect path, currently blocked by core's auth
    middleware) and /auth/finish (workaround the operator visits
    themselves from a logged-in browser tab).
    """
    from google_analytics_client import (
        AdminClient,
        GoogleAnalyticsError,
        exchange_code_for_tokens,
    )
    from google_analytics_sync import _write_oauth_tokens

    if error:
        log_event("warning", "OAuth callback returned error", detail={"error": error})
        return RedirectResponse(
            url=f"/plugin/{PLUGIN_SLUG}/settings?oauth_error={error}",
            status_code=303,
        )

    # Validate + consume the state token
    with get_pg_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            DELETE FROM ga_oauth_state
            WHERE state_token = %s
              AND created_at >= now() - interval '%s seconds'
            RETURNING user_identity
            """,
            (state, OAUTH_STATE_TTL_SECONDS),
        )
        row = cur.fetchone()
        conn.commit()
    if not row:
        log_event("warning", "OAuth callback received unknown / stale state token")
        return RedirectResponse(
            url=f"/plugin/{PLUGIN_SLUG}/settings?oauth_error=invalid_state",
            status_code=303,
        )

    # Exchange code for tokens
    client_id     = get_connection_field(PLUGIN_SLUG, "client_id")
    client_secret = get_credential(PLUGIN_SLUG, "client_secret")
    redirect_uri  = get_connection_field(PLUGIN_SLUG, "redirect_uri")
    if not client_id or not client_secret or not redirect_uri:
        return RedirectResponse(
            url=f"/plugin/{PLUGIN_SLUG}/settings?oauth_error=missing_credentials",
            status_code=303,
        )

    try:
        tokens = exchange_code_for_tokens(
            code=code,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
        )
    except GoogleAnalyticsError as e:
        log_event("error", "OAuth code exchange failed", detail={"error": str(e), "status": e.status_code})
        return RedirectResponse(
            url=f"/plugin/{PLUGIN_SLUG}/settings?oauth_error=token_exchange_failed",
            status_code=303,
        )

    expiry = time.time() + int(tokens.get("expires_in", 3600))
    _write_oauth_tokens({
        "access_token":  tokens.get("access_token", ""),
        "refresh_token": tokens.get("refresh_token", ""),
        "expiry":        expiry,
        "scope":         tokens.get("scope", ""),
        "token_type":    tokens.get("token_type", "Bearer"),
    })

    # Pull account summaries so the operator can pick a property next
    try:
        admin = AdminClient(access_token=tokens["access_token"])
        summaries = admin.list_account_summaries()
        _store_account_summaries(summaries)
    except GoogleAnalyticsError as e:
        log_event("warning", "Could not fetch accountSummaries on callback", detail={"error": str(e)})
        # Not fatal — operator can re-fetch via /properties later

    log_event("info", "OAuth dance completed successfully")
    return RedirectResponse(
        url=f"/plugin/{PLUGIN_SLUG}/settings?oauth=connected",
        status_code=303,
    )


@router.get(f"{BASE}/auth/callback")
def auth_callback(
    code: str = Query(...),
    state: str = Query(...),
    error: str | None = Query(None),
):
    """Direct Google-redirect path. Currently blocked by NousViz core's
    auth middleware (Google's redirect doesn't carry a session cookie).
    Use /auth/finish as a workaround until core ships a public-route
    exemption for plugin OAuth callbacks."""
    return _complete_oauth(code=code, state=state, error=error)


@router.get(f"{BASE}/auth/finish")
def auth_finish(
    code: str = Query(...),
    state: str = Query(...),
    error: str | None = Query(None),
    _: str = Depends(_require_analyst),
):
    """Workaround for the middleware blocking /auth/callback.

    Operator copies the URL Google redirected them to (which 401'd),
    changes `/auth/callback` → `/auth/finish`, opens it in their
    logged-in browser tab. Same logic as /auth/callback, but
    auth-gated so middleware accepts the request, and the operator's
    own session cookie satisfies the auth check.

    Will be removed once tickets/B-NNN-oauth-callback-public-route.md
    ships in core."""
    return _complete_oauth(code=code, state=state, error=error)


def _store_account_summaries(summaries: list[dict[str, Any]]) -> None:
    """Walk /accountSummaries response, upsert ga_properties rows."""
    with get_pg_conn() as conn:
        cur = conn.cursor()
        for acc in summaries:
            account_id = acc.get("name", "").replace("accountSummaries/", "")
            account_name = acc.get("displayName", "")
            for prop in acc.get("propertySummaries") or []:
                # property name comes back as "properties/123456789" — we
                # store just the numeric ID since that's what runReport wants.
                prop_full = prop.get("property", "")
                prop_id = prop_full.replace("properties/", "")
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
        conn.commit()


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
