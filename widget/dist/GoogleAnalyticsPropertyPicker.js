// GoogleAnalyticsPropertyPicker.tsx
import { useCallback, useEffect, useState } from "/api/widget-runtime/react.js";
import { jsx, jsxs } from "/api/widget-runtime/react-jsx-runtime.js";
var { apiFetch, cn } = window.NousViz.widgets;
function GoogleAnalyticsPropertyPicker({
  pluginId
}) {
  const [properties, setProperties] = useState([]);
  const [status, setStatus] = useState({ kind: "loading" });
  const load = useCallback(async () => {
    setStatus({ kind: "loading" });
    try {
      const r = await apiFetch(`/api/plugins/${pluginId}/properties`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      setProperties(data.properties);
      setStatus({ kind: "idle" });
    } catch (e) {
      setStatus({
        kind: "error",
        message: `Could not load properties: ${e.message}`
      });
    }
  }, [pluginId]);
  useEffect(() => {
    void load();
  }, [load]);
  const selected = properties.find((p) => p.is_selected)?.property_id ?? "";
  const byAccount = properties.reduce(
    (acc, p) => {
      const key = p.account_name || p.account_id || "(no account)";
      (acc[key] || (acc[key] = [])).push(p);
      return acc;
    },
    {}
  );
  const onSelect = async (propertyId) => {
    if (!propertyId) return;
    setStatus({ kind: "saving" });
    try {
      const r = await apiFetch(
        `/api/plugins/${pluginId}/properties/${encodeURIComponent(propertyId)}/select`,
        { method: "POST" }
      );
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      setProperties(
        (prev) => prev.map((p) => ({ ...p, is_selected: p.property_id === propertyId }))
      );
      setStatus({
        kind: "ok",
        message: data.toast ?? "Property selected."
      });
    } catch (e) {
      setStatus({
        kind: "error",
        message: `Could not select property: ${e.message}`
      });
    }
  };
  const onRefresh = async () => {
    setStatus({ kind: "refreshing" });
    try {
      const r = await apiFetch(`/api/plugins/${pluginId}/properties/refresh`, {
        method: "POST"
      });
      if (!r.ok) {
        const body = await r.text();
        throw new Error(`HTTP ${r.status}: ${body.slice(0, 200)}`);
      }
      const data = await r.json();
      await load();
      setStatus({
        kind: "ok",
        message: data.toast ?? `Refreshed \u2014 ${data.count ?? properties.length} properties.`
      });
    } catch (e) {
      setStatus({
        kind: "error",
        message: `Refresh failed: ${e.message}`
      });
    }
  };
  const isBusy = status.kind === "loading" || status.kind === "saving" || status.kind === "refreshing";
  const accountGroups = Object.entries(byAccount).sort(
    ([a], [b]) => a.localeCompare(b)
  );
  return /* @__PURE__ */ jsxs("div", { className: "flex flex-col gap-4 p-6", children: [
    /* @__PURE__ */ jsxs("header", { className: "flex flex-col gap-1", children: [
      /* @__PURE__ */ jsx("h2", { className: "text-lg font-semibold", children: "GA4 property" }),
      /* @__PURE__ */ jsx("p", { className: "text-sm text-muted-foreground", children: "Pick the property whose data this plugin should sync. Only one property syncs at a time in v0.1.x." })
    ] }),
    properties.length === 0 && status.kind !== "loading" ? /* @__PURE__ */ jsxs("div", { className: "rounded-md border border-dashed p-4 text-sm", children: [
      "No GA4 properties found yet. Make sure you've clicked",
      " ",
      /* @__PURE__ */ jsx("strong", { children: "Connect with Google" }),
      " on the Settings tab, then click",
      " ",
      /* @__PURE__ */ jsx("strong", { children: "Refresh from Google" }),
      " below to fetch the property list."
    ] }) : /* @__PURE__ */ jsxs("label", { className: "flex flex-col gap-2", children: [
      /* @__PURE__ */ jsx("span", { className: "text-sm font-medium", children: "Property" }),
      /* @__PURE__ */ jsxs(
        "select",
        {
          value: selected,
          disabled: isBusy || properties.length === 0,
          onChange: (e) => void onSelect(e.target.value),
          className: cn(
            "rounded-md border border-input bg-background px-3 py-2 text-sm",
            "focus:outline-none focus:ring-2 focus:ring-ring",
            isBusy && "opacity-60"
          ),
          children: [
            /* @__PURE__ */ jsx("option", { value: "", disabled: true, children: status.kind === "loading" ? "Loading\u2026" : "Select a property\u2026" }),
            accountGroups.map(([account, rows]) => /* @__PURE__ */ jsx("optgroup", { label: account, children: rows.map((p) => /* @__PURE__ */ jsxs("option", { value: p.property_id, children: [
              p.property_name,
              " (",
              p.property_id,
              ")"
            ] }, p.property_id)) }, account))
          ]
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "flex items-center gap-3", children: [
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          onClick: () => void onRefresh(),
          disabled: isBusy,
          className: cn(
            "rounded-md border border-input bg-background px-3 py-2 text-sm",
            "hover:bg-accent hover:text-accent-foreground",
            "focus:outline-none focus:ring-2 focus:ring-ring",
            isBusy && "opacity-60"
          ),
          children: status.kind === "refreshing" ? "Refreshing\u2026" : "Refresh from Google"
        }
      ),
      selected ? /* @__PURE__ */ jsxs("span", { className: "text-xs text-muted-foreground", children: [
        "Selected: ",
        selected
      ] }) : null
    ] }),
    status.kind === "ok" ? /* @__PURE__ */ jsx("div", { className: "text-sm text-emerald-600 dark:text-emerald-400", children: status.message }) : null,
    status.kind === "error" ? /* @__PURE__ */ jsx("div", { className: "text-sm text-red-600 dark:text-red-400", children: status.message }) : null
  ] });
}
export {
  GoogleAnalyticsPropertyPicker as default
};
