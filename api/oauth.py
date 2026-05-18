"""
api/oauth.py — Plugin-side OAuth callback handler.

NousViz core's public OAuth callback (B312, core v0.10.3+) at
`GET /api/oauth/callback/google-analytics` lives in core, not this
plugin. Core validates the state token (single-use, slug-bound, 10-min
TTL, hashed), then imports the dotted path declared in
`plugin.yaml -> oauth.callback_handler` and calls the function below
with `(code, user_id)`.

Return value: an OAuthCallbackResult whose `credentials` dict is stored
in core's encrypted credentials table for this plugin. Sync reads back
with `nousviz_sdk.get_credential(PLUGIN_SLUG, "<key>")`.

Side effect: we also fetch /accountSummaries from GA's Admin API and
upsert into `ga_properties` so the property dropdown on Settings is
populated by the time the operator's browser lands back on the page.
If that fetch fails, we still return credentials successfully — the
operator can re-fetch via the `/properties` route later.

Failure UX is owned by core: any exception raised here results in a
302 to the `return_to` URL with `?oauth_error=handler_failed`. The
exception text is logged server-side only — don't depend on the URL
carrying provider error text.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from nousviz_sdk import get_credential, get_pg_conn, log_event
from nousviz_sdk.oauth import OAuthCallbackResult
from nousviz_sdk.settings import get_connection_field


# Make src/ importable so we can pull in the slug-prefixed Google
# Analytics client without colliding with sibling plugins (G-1).
_PLUGIN_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_PLUGIN_SRC) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_SRC))


PLUGIN_SLUG = "google-analytics"


def handle_callback(code: str, user_id: str) -> OAuthCallbackResult:
    from google_analytics_client import (
        AdminClient,
        GoogleAnalyticsError,
        exchange_code_for_tokens,
    )

    client_id     = get_connection_field(PLUGIN_SLUG, "client_id")
    client_secret = get_credential(PLUGIN_SLUG, "client_secret")
    redirect_uri  = get_connection_field(PLUGIN_SLUG, "redirect_uri")
    if not client_id or not client_secret or not redirect_uri:
        raise RuntimeError(
            "OAuth client_id / client_secret / redirect_uri missing — "
            "save them on the Settings tab before clicking Connect with Google."
        )

    tokens = exchange_code_for_tokens(
        code=code,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
    )

    refresh_token = tokens.get("refresh_token") or ""
    access_token  = tokens.get("access_token") or ""
    if not refresh_token:
        # Google only returns refresh_token on first consent with
        # access_type=offline + prompt=consent. The plugin's auth URL
        # asks for both, so absence here means Google rejected something
        # silently — surface as handler_failed.
        raise RuntimeError(
            "Google did not return a refresh_token. Re-consent with "
            "access_type=offline + prompt=consent."
        )

    # Fetch property list so the Settings dropdown is populated by the
    # time the operator's browser lands on /plugin/google-analytics/settings.
    # Non-fatal — the /properties route can re-fetch later if this fails.
    if access_token:
        try:
            summaries = AdminClient(access_token=access_token).list_account_summaries()
            _store_account_summaries(summaries)
        except GoogleAnalyticsError as e:
            log_event(
                "warning",
                "OAuth callback fetched tokens but accountSummaries failed",
                detail={"error": str(e), "status": e.status_code, "user_id": user_id},
            )

    log_event("info", "OAuth dance completed via core callback", detail={"user_id": user_id})

    return OAuthCallbackResult(
        credentials={
            "google_refresh_token": refresh_token,
            "google_access_token":  access_token,
            "google_scope":         tokens.get("scope", ""),
        },
        credential_type="oauth2",
    )


def _store_account_summaries(summaries: list[dict[str, Any]]) -> None:
    """Walk /accountSummaries response, upsert ga_properties rows.
    Mirrors the helper that used to live in api/routes.py before B312
    pulled callback intake into core."""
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
        conn.commit()
