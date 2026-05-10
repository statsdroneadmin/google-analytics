"""
src/google_analytics_client.py — Google Analytics 4 (GA4) client.

Two GA APIs in play:

  Admin API     https://analyticsadmin.googleapis.com/v1beta
                — list accounts and properties via /accountSummaries

  Data API      https://analyticsdata.googleapis.com/v1beta
                — runReport for the actual metrics + dimensions

Plus Google's OAuth 2.0 endpoints for the user-delegation token flow
(no service account in v0.1.0 — operator's GA workspace blocked
service-account emails, see PLAN.md v0.1.0 ticket).

Slug-prefixed filename to avoid sys.modules collisions with sibling
plugins (G-1).
"""

from __future__ import annotations

import secrets
import time
from typing import Any
from urllib.parse import urlencode

import requests


OAUTH_AUTH_URL  = "https://accounts.google.com/o/oauth2/v2/auth"
OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
ADMIN_BASE      = "https://analyticsadmin.googleapis.com/v1beta"
DATA_BASE       = "https://analyticsdata.googleapis.com/v1beta"

# Read-only scope is enough for v0.1.0 (we only call runReport +
# accountSummaries, both readonly). If we ever start writing data
# (custom events, audiences) the scope would need to change — and
# Google would re-prompt the user for consent on the new scope.
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"

DEFAULT_TIMEOUT = 30


class GoogleAnalyticsError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


# ── OAuth flow helpers ─────────────────────────────────────────────────────


def make_state_token() -> str:
    """CSRF-safe random token. Stored in ga_oauth_state and round-tripped
    via the &state= query param on the Google redirect."""
    return secrets.token_urlsafe(32)


def build_auth_url(client_id: str, redirect_uri: str, state: str) -> str:
    """First leg of the OAuth dance — URL the operator's browser opens
    so they see Google's consent screen."""
    params = {
        "client_id":      client_id,
        "redirect_uri":   redirect_uri,
        "response_type":  "code",
        "scope":          SCOPE,
        "state":          state,
        "access_type":    "offline",      # gets us a refresh_token
        "prompt":         "consent",      # forces refresh_token even on re-consent
        "include_granted_scopes": "true",
    }
    return f"{OAUTH_AUTH_URL}?{urlencode(params)}"


def exchange_code_for_tokens(
    *, code: str, client_id: str, client_secret: str, redirect_uri: str,
) -> dict[str, Any]:
    """Second leg — exchange the authorization code Google's redirect
    delivered for an access_token + refresh_token. Returns the full
    token envelope: access_token, refresh_token, expires_in, scope,
    token_type."""
    r = requests.post(
        OAUTH_TOKEN_URL,
        data={
            "grant_type":    "authorization_code",
            "code":          code,
            "client_id":     client_id,
            "client_secret": client_secret,
            "redirect_uri":  redirect_uri,
        },
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code >= 400:
        raise GoogleAnalyticsError(
            f"Token exchange failed: HTTP {r.status_code}: {r.text[:300]}",
            status_code=r.status_code,
            body=r.text[:1000],
        )
    return r.json()


def refresh_access_token(
    *, refresh_token: str, client_id: str, client_secret: str,
) -> dict[str, Any]:
    """Use the refresh_token to mint a fresh access_token. Google's
    refresh tokens are long-lived (don't expire unless revoked or
    unused for 6 months); access_tokens last 1 hour."""
    r = requests.post(
        OAUTH_TOKEN_URL,
        data={
            "grant_type":    "refresh_token",
            "refresh_token": refresh_token,
            "client_id":     client_id,
            "client_secret": client_secret,
        },
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code >= 400:
        raise GoogleAnalyticsError(
            f"Token refresh failed: HTTP {r.status_code}: {r.text[:300]}",
            status_code=r.status_code,
            body=r.text[:1000],
        )
    return r.json()


# ── GA Admin API client (account / property discovery) ─────────────────────


class AdminClient:
    """Thin wrapper over GA Admin v1beta — used only for listing
    accountSummaries so the operator can pick a property after OAuth."""

    def __init__(self, access_token: str, timeout: int = DEFAULT_TIMEOUT):
        self._token = access_token
        self._timeout = timeout
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "User-Agent": "nousviz-plugin-google-analytics/0.1.0",
        })

    def list_account_summaries(self) -> list[dict[str, Any]]:
        """Returns one summary per GA account the user has access to,
        each containing nested propertySummaries (the actual GA4
        properties). Endpoint paginates with `pageToken`."""
        out: list[dict[str, Any]] = []
        params: dict[str, Any] = {"pageSize": 100}
        while True:
            r = self._session.get(f"{ADMIN_BASE}/accountSummaries", params=params, timeout=self._timeout)
            if r.status_code >= 400:
                raise GoogleAnalyticsError(
                    f"accountSummaries failed: HTTP {r.status_code}: {r.text[:200]}",
                    status_code=r.status_code,
                )
            data = r.json()
            out.extend(data.get("accountSummaries") or [])
            next_token = data.get("nextPageToken")
            if not next_token:
                return out
            params["pageToken"] = next_token


# ── GA Data API client (the runReport endpoint) ────────────────────────────


class DataClient:
    """GA4 Data API v1beta. The only endpoint we use is :runReport —
    everything (KPI numbers, breakdown tables, trend lines) is one
    runReport call with the right dimensions + metrics."""

    def __init__(self, access_token: str, timeout: int = DEFAULT_TIMEOUT):
        self._token = access_token
        self._timeout = timeout
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {access_token}",
            "Accept":        "application/json",
            "Content-Type":  "application/json",
            "User-Agent":    "nousviz-plugin-google-analytics/0.1.0",
        })

    def run_report(
        self,
        *,
        property_id: str,
        dimensions: list[str],
        metrics: list[str],
        date_ranges: list[dict[str, str]],
        limit: int = 100_000,
        order_bys: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """POST /v1beta/properties/{propertyId}:runReport.

        Args mirror the API request shape:
          dimensions  e.g. ["date", "landingPage", "country", "deviceCategory",
                            "sessionSource", "sessionMedium", "sessionDefaultChannelGroup"]
          metrics     e.g. ["sessions", "engagedSessions", "keyEvents",
                            "totalUsers", "activeUsers", "averageSessionDuration"]
          date_ranges e.g. [{"startDate": "30daysAgo", "endDate": "today"}]
        """
        url = f"{DATA_BASE}/properties/{property_id}:runReport"
        body: dict[str, Any] = {
            "dimensions": [{"name": d} for d in dimensions],
            "metrics":    [{"name": m} for m in metrics],
            "dateRanges": date_ranges,
            "limit":      str(limit),
        }
        if order_bys:
            body["orderBys"] = order_bys

        r = self._session.post(url, json=body, timeout=self._timeout)
        if r.status_code == 429:
            wait_s = int(r.headers.get("Retry-After", "5"))
            time.sleep(min(wait_s, 60))
            r = self._session.post(url, json=body, timeout=self._timeout)
        if r.status_code >= 400:
            raise GoogleAnalyticsError(
                f"runReport failed: HTTP {r.status_code}: {r.text[:300]}",
                status_code=r.status_code,
                body=r.text[:1000],
            )
        return r.json()


# ── LLM referrer detection ─────────────────────────────────────────────────
# Maps GA's session_source / session_referrer values to a canonical LLM
# label. Source-of-truth list — extend as new LLM browsers/referrers
# appear in real data. Match is case-insensitive substring.

LLM_REFERRER_PATTERNS: list[tuple[str, str]] = [
    ("chatgpt.com",    "ChatGPT"),
    ("chat.openai.com", "ChatGPT"),
    ("openai.com",     "ChatGPT"),
    ("gemini.google.com", "Gemini"),
    ("bard.google.com", "Gemini"),
    ("perplexity.ai",  "Perplexity AI"),
    ("claude.ai",      "Claude"),
    ("you.com",        "You.com"),
    ("phind.com",      "Phind"),
    ("copilot.microsoft.com", "Copilot"),
]


def llm_referrer_label(source: str, referrer: str) -> str:
    """Return the canonical LLM label for a (source, referrer) pair, or
    '' if the pair isn't an LLM. Case-insensitive substring match —
    GA reports `chatgpt.com / referral` for ChatGPT, etc."""
    haystack = f"{source} {referrer}".lower()
    for needle, label in LLM_REFERRER_PATTERNS:
        if needle in haystack:
            return label
    return ""
