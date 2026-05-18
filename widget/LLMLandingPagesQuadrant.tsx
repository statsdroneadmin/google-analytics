/// <reference path="./nousviz_widget_types.d.ts" />
//
// LLMLandingPagesQuadrant — quality-vs-engagement quadrant bubble chart.
//
// Complement to (not replacement for) the "Landing pages by LLM
// referrer" table below it on LLM Traffic. Each bubble is one
// (landing_page × referrer) row:
//   x = bounce rate %, y = avg session duration sec, size = sessions,
//   color = referrer. Bottom-left is the sweet spot (engaged + not
//   bouncing), top-right is junk traffic, bubbles in between are
//   trade-offs.
//
// Backed by GET /api/plugins/google-analytics/llm-landing-pages-quality.

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";

type QualityRow = {
  landing_page: string;
  llm_referrer: string;
  sessions: number;
  engaged_sessions: number;
  key_events: number;
  avg_session_duration: number;
  bounce_rate: number;
  engagement_rate: number;
};

type Status =
  | { kind: "loading" }
  | { kind: "ok"; rows: QualityRow[] }
  | { kind: "error"; message: string };

const { apiFetch } = window.NousViz.widgets;

// Brand-ish palette per LLM referrer. Unknowns cycle through the
// fallback colors so a brand-new referrer still gets a stable, distinct
// hue (assigned by sorted-name order so it doesn't shift across renders).
const BRAND_COLORS: Record<string, string> = {
  ChatGPT: "#10A37F",
  Gemini: "#4285F4",
  "Perplexity AI": "#20808D",
  Claude: "#DA7756",
  "You.com": "#EF4444",
  Phind: "#6366F1",
  Copilot: "#00A2ED",
};

const FALLBACK_PALETTE = [
  "#A855F7",
  "#EAB308",
  "#06B6D4",
  "#F97316",
  "#84CC16",
  "#EC4899",
];

function colorFor(referrer: string, fallbackIndex: number): string {
  return BRAND_COLORS[referrer] ?? FALLBACK_PALETTE[fallbackIndex % FALLBACK_PALETTE.length];
}

type TooltipProps = {
  active?: boolean;
  payload?: Array<{ payload: QualityRow }>;
};

function QuadrantTooltip({ active, payload }: TooltipProps) {
  if (!active || !payload?.length) return null;
  const r = payload[0].payload;
  return (
    <div className="rounded-md border border-border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
      <div className="font-medium truncate max-w-[280px]">{r.landing_page}</div>
      <div className="text-muted-foreground mb-1.5">{r.llm_referrer}</div>
      <div className="grid grid-cols-2 gap-x-3 gap-y-0.5">
        <span className="text-muted-foreground">Sessions</span>
        <span className="text-right">{r.sessions}</span>
        <span className="text-muted-foreground">Engaged</span>
        <span className="text-right">{r.engaged_sessions}</span>
        <span className="text-muted-foreground">Key events</span>
        <span className="text-right">{r.key_events}</span>
        <span className="text-muted-foreground">Duration</span>
        <span className="text-right">{r.avg_session_duration}s</span>
        <span className="text-muted-foreground">Bounce</span>
        <span className="text-right">{r.bounce_rate}%</span>
        <span className="text-muted-foreground">Engagement</span>
        <span className="text-right">{r.engagement_rate}%</span>
      </div>
    </div>
  );
}

export default function LLMLandingPagesQuadrant({ pluginId }: CustomWidgetProps) {
  const [status, setStatus] = useState<Status>({ kind: "loading" });

  const load = useCallback(async () => {
    setStatus({ kind: "loading" });
    try {
      const r = await apiFetch(
        `/api/plugins/${pluginId}/llm-landing-pages-quality`,
      );
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data: { rows: QualityRow[] } = await r.json();
      setStatus({ kind: "ok", rows: data.rows ?? [] });
    } catch (e) {
      setStatus({
        kind: "error",
        message: (e as Error).message,
      });
    }
  }, [pluginId]);

  useEffect(() => {
    void load();
  }, [load]);

  // Group rows by referrer for one <Scatter> per group (gets us the
  // native recharts legend + per-group color).
  const groups = useMemo(() => {
    if (status.kind !== "ok") return [];
    const byReferrer = new Map<string, QualityRow[]>();
    for (const row of status.rows) {
      const key = row.llm_referrer || "(unknown)";
      const bucket = byReferrer.get(key) ?? [];
      bucket.push(row);
      byReferrer.set(key, bucket);
    }
    return Array.from(byReferrer.entries())
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([name, rows], i) => ({
        name,
        rows,
        color: colorFor(name, i),
      }));
  }, [status]);

  const totalRows = status.kind === "ok" ? status.rows.length : 0;

  return (
    <div className="flex h-full flex-col p-4">
      <header className="mb-2 flex items-baseline justify-between">
        <div>
          <h3 className="text-sm font-semibold">
            Landing page quality quadrant (last 30 days)
          </h3>
          <p className="text-xs text-muted-foreground">
            Each bubble = one (landing page × LLM referrer). Bottom-left
            corner is the sweet spot: low bounce + long sessions. Bubble
            size = sessions.
          </p>
        </div>
        {status.kind === "ok" && totalRows > 0 ? (
          <span className="text-xs text-muted-foreground">
            {totalRows} row{totalRows === 1 ? "" : "s"}
          </span>
        ) : null}
      </header>

      {status.kind === "loading" ? (
        <div className="flex h-[360px] items-center justify-center text-sm text-muted-foreground">
          Loading…
        </div>
      ) : status.kind === "error" ? (
        <div className="flex h-[360px] items-center justify-center text-sm text-red-600 dark:text-red-400">
          Could not load quadrant: {status.message}
        </div>
      ) : totalRows === 0 ? (
        <div className="flex h-[360px] items-center justify-center text-sm text-muted-foreground">
          No LLM landing-page traffic in the last 30 days. Run a sync and
          come back.
        </div>
      ) : (
        <div className="h-[400px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <ScatterChart margin={{ top: 10, right: 20, bottom: 36, left: 20 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(127,127,127,0.2)" />
              <XAxis
                type="number"
                dataKey="bounce_rate"
                name="Bounce rate"
                unit="%"
                domain={[0, 100]}
                tick={{ fontSize: 11 }}
                label={{
                  value: "Bounce rate (lower is better →)",
                  position: "bottom",
                  offset: 12,
                  style: { fontSize: 11, fill: "currentColor" },
                }}
              />
              <YAxis
                type="number"
                dataKey="avg_session_duration"
                name="Avg session duration"
                unit="s"
                tick={{ fontSize: 11 }}
                label={{
                  value: "Avg session duration (sec)",
                  angle: -90,
                  position: "insideLeft",
                  offset: 0,
                  style: { fontSize: 11, fill: "currentColor", textAnchor: "middle" },
                }}
              />
              <ZAxis
                type="number"
                dataKey="sessions"
                range={[40, 600]}
                name="Sessions"
              />
              <Tooltip content={<QuadrantTooltip />} cursor={{ strokeDasharray: "3 3" }} />
              <Legend wrapperStyle={{ fontSize: 12, paddingTop: 8 }} />
              {groups.map((group) => (
                <Scatter
                  key={group.name}
                  name={group.name}
                  data={group.rows}
                  fill={group.color}
                  fillOpacity={0.75}
                  stroke={group.color}
                  strokeWidth={1}
                />
              ))}
            </ScatterChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  );
}
