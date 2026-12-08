/**
 * Phase 4 — Risk & Calendar
 * Open exposure, daily trade count, upcoming high-impact events.
 */
import { useEffect, useState } from "react";
import { Calendar, Loader2, Shield } from "lucide-react";
import { cn } from "./utils";
import * as api from "./api";

interface RiskData {
  open_count?: number;
  daily_trade_count?: number;
  exposure_note?: string;
  open_pairs?: string[];
}

interface CalEvent {
  ts: string;
  currency: string;
  title: string;
  impact: "high" | "medium" | "low";
}

export default function RiskCalendarPage() {
  const [risk, setRisk] = useState<RiskData | null>(null);
  const [events, setEvents] = useState<CalEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [calNote, setCalNote] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const [r, c] = await Promise.all([api.fetchRisk(), api.fetchCalendar()]);
        if (!cancelled) {
          setRisk(r);
          setEvents(Array.isArray(c?.events) ? c.events : []);
          if (c?.unavailable) setCalNote("Calendar unavailable — fail-open");
        }
      } catch (e: any) {
        if (!cancelled) setCalNote(e?.message || "Calendar/risk fetch failed");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="page-root flex h-full min-h-0 flex-col overflow-hidden">
      <div className="flex items-center gap-2 border-b border-tv-border bg-tv-panel px-3 py-2">
        <Shield className="h-4 w-4 text-tv-blue" />
        <h2 className="text-desk font-semibold">Risk & Calendar</h2>
        <span className="text-micro text-tv-muted">exposure · daily count · high-impact events</span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3 space-y-4">
        {loading && (
          <div className="flex items-center gap-2 text-tv-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading…
          </div>
        )}

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">
              Open setups
            </div>
            <div className="mt-1 text-2xl font-semibold tv-mono text-tv-text">
              {risk?.open_count ?? "—"}
            </div>
          </div>
          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">
              Trades today
            </div>
            <div className="mt-1 text-2xl font-semibold tv-mono text-tv-text">
              {risk?.daily_trade_count ?? "—"}
            </div>
          </div>
          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">
              Note
            </div>
            <p className="mt-1 text-caption text-tv-muted">
              {risk?.exposure_note || "Warnings only — never block scanning"}
            </p>
          </div>
        </div>

        {risk?.open_pairs && risk.open_pairs.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {risk.open_pairs.map((p) => (
              <span
                key={p}
                className="rounded-lg border border-tv-border bg-tv-panel-2 px-2 py-0.5 text-micro"
              >
                {p}
              </span>
            ))}
          </div>
        )}

        <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
          <div className="mb-2 flex items-center gap-2">
            <Calendar className="h-4 w-4 text-tv-muted" />
            <span className="text-micro font-semibold uppercase tracking-wider text-tv-dim">
              Upcoming high-impact
            </span>
          </div>
          {calNote && <p className="mb-2 text-caption text-tv-amber">{calNote}</p>}
          {events.length === 0 ? (
            <p className="text-caption text-tv-muted">
              No events loaded. Phase 6 wires a free calendar feed (fail-open).
            </p>
          ) : (
            <ul className="space-y-2">
              {events.map((ev, i) => (
                <li
                  key={`${ev.ts}-${i}`}
                  className="flex flex-wrap items-center gap-2 border-t border-tv-border/40 pt-2 text-caption first:border-0 first:pt-0"
                >
                  <span
                    className={cn(
                      "rounded-lg px-1.5 py-0.5 text-micro font-semibold uppercase",
                      ev.impact === "high"
                        ? "bg-tv-red/20 text-tv-red"
                        : ev.impact === "medium"
                          ? "bg-tv-amber/20 text-tv-amber"
                          : "bg-tv-panel-2 text-tv-muted"
                    )}
                  >
                    {ev.impact}
                  </span>
                  <span className="font-medium">{ev.currency}</span>
                  <span className="text-tv-text">{ev.title}</span>
                  <span className="ml-auto tv-mono text-micro text-tv-muted">
                    {new Date(ev.ts).toLocaleString()}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
