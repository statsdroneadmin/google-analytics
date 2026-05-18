/// <reference path="./nousviz_widget_types.d.ts" />
//
// GoogleAnalyticsPropertyPicker — picks the GA4 property to sync.
//
// v0.1.0 wired GET /properties + POST /properties/{id}/select routes
// but never built the UI to invoke them. After Connect with Google,
// `ga_properties` is populated by api/oauth.py:handle_callback during
// the OAuth dance but no property has is_selected=true, so sync raises
// "No GA4 property selected." This widget closes that gap.
//
// Layout: a single panel rendered as the sole tile on the "Property"
// dashboard tab. Lists every property grouped by account in a <select>;
// selecting a row POSTs to /properties/{id}/select; a "Refresh from
// Google" button re-runs accountSummaries via the stored refresh token.

import { useCallback, useEffect, useState } from "react";

type GAProperty = {
  property_id: string;
  account_id: string;
  account_name: string;
  property_name: string;
  is_selected: boolean;
};

type Status =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "saving" }
  | { kind: "refreshing" }
  | { kind: "ok"; message: string }
  | { kind: "error"; message: string };

const { apiFetch, cn } = window.NousViz.widgets;

export default function GoogleAnalyticsPropertyPicker({
  pluginId,
}: CustomWidgetProps) {
  const [properties, setProperties] = useState<GAProperty[]>([]);
  const [status, setStatus] = useState<Status>({ kind: "loading" });

  const load = useCallback(async () => {
    setStatus({ kind: "loading" });
    try {
      const r = await apiFetch(`/api/plugins/${pluginId}/properties`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data: { properties: GAProperty[] } = await r.json();
      setProperties(data.properties);
      setStatus({ kind: "idle" });
    } catch (e) {
      setStatus({
        kind: "error",
        message: `Could not load properties: ${(e as Error).message}`,
      });
    }
  }, [pluginId]);

  useEffect(() => {
    void load();
  }, [load]);

  const selected = properties.find((p) => p.is_selected)?.property_id ?? "";

  // Properties may span multiple GA accounts; group for <optgroup>.
  const byAccount = properties.reduce<Record<string, GAProperty[]>>(
    (acc, p) => {
      const key = p.account_name || p.account_id || "(no account)";
      (acc[key] ||= []).push(p);
      return acc;
    },
    {},
  );

  const onSelect = async (propertyId: string) => {
    if (!propertyId) return;
    setStatus({ kind: "saving" });
    try {
      const r = await apiFetch(
        `/api/plugins/${pluginId}/properties/${encodeURIComponent(propertyId)}/select`,
        { method: "POST" },
      );
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data: { toast?: string; selected_property_id?: string } = await r.json();
      setProperties((prev) =>
        prev.map((p) => ({ ...p, is_selected: p.property_id === propertyId })),
      );
      setStatus({
        kind: "ok",
        message: data.toast ?? "Property selected.",
      });
    } catch (e) {
      setStatus({
        kind: "error",
        message: `Could not select property: ${(e as Error).message}`,
      });
    }
  };

  const onRefresh = async () => {
    setStatus({ kind: "refreshing" });
    try {
      const r = await apiFetch(`/api/plugins/${pluginId}/properties/refresh`, {
        method: "POST",
      });
      if (!r.ok) {
        const body = await r.text();
        throw new Error(`HTTP ${r.status}: ${body.slice(0, 200)}`);
      }
      const data: { count?: number; toast?: string } = await r.json();
      await load();
      setStatus({
        kind: "ok",
        message:
          data.toast ?? `Refreshed — ${data.count ?? properties.length} properties.`,
      });
    } catch (e) {
      setStatus({
        kind: "error",
        message: `Refresh failed: ${(e as Error).message}`,
      });
    }
  };

  const isBusy =
    status.kind === "loading" ||
    status.kind === "saving" ||
    status.kind === "refreshing";

  const accountGroups = Object.entries(byAccount).sort(([a], [b]) =>
    a.localeCompare(b),
  );

  return (
    <div className="flex flex-col gap-4 p-6">
      <header className="flex flex-col gap-1">
        <h2 className="text-lg font-semibold">GA4 property</h2>
        <p className="text-sm text-muted-foreground">
          Pick the property whose data this plugin should sync. Only one
          property syncs at a time in v0.1.x.
        </p>
      </header>

      {properties.length === 0 && status.kind !== "loading" ? (
        <div className="rounded-md border border-dashed p-4 text-sm">
          No GA4 properties found yet. Make sure you've clicked{" "}
          <strong>Connect with Google</strong> on the Settings tab, then click{" "}
          <strong>Refresh from Google</strong> below to fetch the property list.
        </div>
      ) : (
        <label className="flex flex-col gap-2">
          <span className="text-sm font-medium">Property</span>
          <select
            value={selected}
            disabled={isBusy || properties.length === 0}
            onChange={(e) => void onSelect(e.target.value)}
            className={cn(
              "rounded-md border border-input bg-background px-3 py-2 text-sm",
              "focus:outline-none focus:ring-2 focus:ring-ring",
              isBusy && "opacity-60",
            )}
          >
            <option value="" disabled>
              {status.kind === "loading"
                ? "Loading…"
                : "Select a property…"}
            </option>
            {accountGroups.map(([account, rows]) => (
              <optgroup key={account} label={account}>
                {rows.map((p) => (
                  <option key={p.property_id} value={p.property_id}>
                    {p.property_name} ({p.property_id})
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
      )}

      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={() => void onRefresh()}
          disabled={isBusy}
          className={cn(
            "rounded-md border border-input bg-background px-3 py-2 text-sm",
            "hover:bg-accent hover:text-accent-foreground",
            "focus:outline-none focus:ring-2 focus:ring-ring",
            isBusy && "opacity-60",
          )}
        >
          {status.kind === "refreshing" ? "Refreshing…" : "Refresh from Google"}
        </button>

        {selected ? (
          <span className="text-xs text-muted-foreground">
            Selected: {selected}
          </span>
        ) : null}
      </div>

      {status.kind === "ok" ? (
        <div className="text-sm text-emerald-600 dark:text-emerald-400">
          {status.message}
        </div>
      ) : null}
      {status.kind === "error" ? (
        <div className="text-sm text-red-600 dark:text-red-400">
          {status.message}
        </div>
      ) : null}
    </div>
  );
}
