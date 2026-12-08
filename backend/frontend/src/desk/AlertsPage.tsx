/**
 * Phase 4 — Alerts history page
 * Full alert history, post-alert outcomes, journal notes.
 */
import { useEffect, useState } from "react";
import { Bell, Check, Loader2 } from "lucide-react";
import { cn } from "./utils";
import WaveField from "./WaveField";
import * as api from "./api";

interface AlertEvent {
  id: string;
  ts: string;
  signal_id?: number;
  pair?: string;
  timeframe?: string;
  direction?: string;
  state?: string;
  prev_state?: string;
  sound?: string;
  price?: number;
  entry?: number;
  stop?: number;
  target?: number;
  atr?: number;
  dist_atr?: number;
  reason?: string;
  feed_age_sec?: number;
  acked?: boolean;
}

export default function AlertsPage() {
  const [alerts, setAlerts] = useState<AlertEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>(() => {
    try {
      return JSON.parse(localStorage.getItem("mayi-alert-notes") || "{}");
    } catch {
      return {};
    }
  });

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const data = await api.fetchAlerts();
        if (!cancelled) setAlerts(Array.isArray(data) ? data : data?.alerts ?? []);
      } catch (e: any) {
        if (!cancelled) setError(e?.message || "Failed to load alerts");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const saveNote = (id: string, text: string) => {
    const next = { ...notes, [id]: text };
    setNotes(next);
    try {
      localStorage.setItem("mayi-alert-notes", JSON.stringify(next));
    } catch {
      /* ignore */
    }
  };

  const ack = async (id: string) => {
    try {
      await api.ackAlert(id);
      setAlerts((prev) => prev.map((a) => (a.id === id ? { ...a, acked: true } : a)));
    } catch {
      /* ignore */
    }
  };

  return (
    <div className="page-root flex h-full min-h-0 flex-col overflow-hidden">
      <div className="flex items-center gap-2 border-b border-tv-border bg-tv-panel px-3 py-2">
        <Bell className="h-4 w-4 text-tv-blue" />
        <h2 className="text-desk font-semibold">Alert history</h2>
        <span className="text-micro text-tv-muted">what fired · what happened next · journal</span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {loading && (
          <div className="flex items-center gap-2 text-tv-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading alerts…
          </div>
        )}
        {error && <p className="text-caption text-tv-red">{error}</p>}
        {!loading && !error && alerts.length === 0 && (
          <p className="text-caption text-tv-muted">
            No alerts yet. When the state machine emits GET_READY / ENTER / ABANDON they appear here.
          </p>
        )}
        <ul className="space-y-2">
          {alerts.map((a) => (
            <li
              key={a.id}
              className={cn(
                "action-card relative isolate overflow-hidden rounded-xl border border-tv-border p-4",
                a.acked && "opacity-70"
              )}
            >
              <WaveField className="pointer-events-none absolute inset-0 -z-10 opacity-50" gap={13} amplitude={0.16} />
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-lg bg-tv-panel-2 px-1.5 py-0.5 text-micro font-semibold uppercase text-tv-amber">
                  {a.state || a.sound || "alert"}
                </span>
                <span className="text-desk font-medium">{a.pair}</span>
                <span className="text-micro text-tv-muted">{a.timeframe}</span>
                <span className="text-micro text-tv-dim">{a.direction}</span>
                <span className="ml-auto tv-mono text-micro text-tv-muted">
                  {a.ts ? new Date(a.ts).toLocaleString() : "—"}
                </span>
              </div>
              <p className="mt-1 text-caption text-tv-text">{a.reason || "—"}</p>
              <div className="mt-1 flex flex-wrap gap-3 text-micro text-tv-muted">
                {a.price != null && <span>px {a.price}</span>}
                {a.entry != null && <span>entry {a.entry}</span>}
                {a.dist_atr != null && <span>{a.dist_atr.toFixed(2)} ATR</span>}
                {a.feed_age_sec != null && <span>feed {a.feed_age_sec}s</span>}
              </div>
              <div className="mt-2 flex items-start gap-2">
                <textarea
                  className="min-h-[48px] flex-1 rounded-lg border border-tv-border bg-tv-bg px-2 py-1 text-caption text-tv-text placeholder:text-tv-dim"
                  placeholder="Journal note…"
                  value={notes[a.id] || ""}
                  onChange={(e) => saveNote(a.id, e.target.value)}
                />
                {!a.acked && (
                  <button
                    type="button"
                    onClick={() => void ack(a.id)}
                    className="flex items-center gap-1 rounded-lg border border-tv-border px-2 py-1 text-micro text-tv-muted hover:text-tv-text"
                  >
                    <Check className="h-3 w-3" /> Ack
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
