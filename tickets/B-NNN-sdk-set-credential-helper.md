# B-NNN — SDK helper to write encrypted credentials from plugin code

**Reporter**: john@statsdrone.com
**Filed**: 2026-05-09
**Status**: ✅ **Resolved 2026-05-18 — superseded by B312** (NousViz core v0.10.3). Core now owns the OAuth callback at `/api/oauth/callback/{plugin_slug}` and persists `OAuthCallbackResult.credentials` returned by the plugin's `callback_handler` into the encrypted `credentials` table. Plugins no longer need a direct `set_credential` for the OAuth use case. If a non-OAuth write path is needed later (e.g. plugin-initiated credential rotation outside the OAuth dance), file a fresh ticket.
**Severity**: medium — tractable workaround, but every OAuth-using plugin makes the same wrong choice without it
**Component**: NousViz core SDK (`nousviz_sdk.credentials`)

---

## Summary

`nousviz_sdk.credentials` exposes `get_credential(plugin_id, key)` for reading from the encrypted `credentials` table, but no symmetric write helper. Plugins that complete an OAuth dance and need to persist `{access_token, refresh_token, expiry}` have no documented way to put them in the encrypted store. They either invent their own table (storage in plain Postgres, not encrypted at rest) or skip persistence and re-OAuth on every sync (terrible UX).

## Affected plugins

- **`google-analytics` v0.1.0** (this repo) — currently stores tokens in `ga_sync_state` (plain JSONB). Scoped to the plugin's Postgres role so cross-plugin reads aren't possible, but a SQL dump exposes them.
- Any future plugin that uses OAuth will hit the same wall. The skeleton's `_secret_routing` doc + appendix-gotchas G-28 explicitly call out OAuth refresh tokens as the kind of value `secret: true` exists for — but only on the *write* side via the operator pasting into a manifest field. There's no equivalent for the plugin programmatically saving a value.

## Reproduction

1. Plugin completes the OAuth callback handler — `code` query-param exchanged for `{access_token, refresh_token, expires_in}` from Google's token endpoint.
2. Plugin needs to persist the tokens server-side so subsequent sync runs can use them.
3. `from nousviz_sdk import set_credential` → `ImportError`. No such symbol.
4. `nousviz_sdk.credentials` module exposes `get_credential`, `CredentialBrokerUnavailable`, `CredentialBrokerError` only.
5. Plugin author writes tokens to a plugin-owned table (this plugin: `ga_sync_state.value` JSONB) and documents the gap.

## Expected SDK surface

```python
from nousviz_sdk import set_credential

set_credential(
    plugin_id="google-analytics",
    key="oauth_refresh_token",
    value="1//0gT...",
)
```

Round-trips cleanly with `get_credential("google-analytics", "oauth_refresh_token")`. Encrypted at rest the same way operator-pasted Client Secret already is. Audited the same way (the Settings UI never re-displays the saved value, just shows ●●●●●●).

## Suggested API shape

- `set_credential(plugin_id: str, key: str, value: str) -> None` — write/upsert.
- `delete_credential(plugin_id: str, key: str) -> None` — for "revoke OAuth" flows where the operator wants to forget tokens server-side.
- Both should be plugin-role-scoped — a plugin can only write/delete keys under its own slug.

## Workaround in place

`google-analytics` v0.1.0 stores OAuth tokens in `ga_sync_state` (plain JSONB column). Scoped to the plugin's Postgres role — cross-plugin reads not possible without admin DB access — but the values aren't encrypted at rest. A SQL dump or DB backup file exposes them. The plugin will migrate to the SDK helper once it ships.

## Off-limits boundary

Per CLAUDE.md "Never modify NousViz core from a plugin repo" — not patching plugin-side. The fix has to live in the SDK alongside `get_credential`.

---

**Plugin author contact**: john@statsdrone.com
**Repo**: `git@github.com:statsdroneadmin/google-analytics.git`
