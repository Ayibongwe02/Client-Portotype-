/**
 * Phase 4 — Glance mode
 * High-level action cards sorted by urgency + pair×timeframe heatmap.
 * Keyboard shortcut G toggles; preference persisted in localStorage.
 */
import { useMemo } from "react";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Crosshair,
  Eye,
  Flame,
  Radio,
  ShieldAlert,
  Timer,
} from "lucide-react";
import type { PairBias, Signal } from "./types";
import { cn, displayPair } from "./utils";

export type AlertState =
  | "ABANDON"
  | "ENTER"
  | "GET_READY"
  | "ACTIVE"
  | "WEAKENING"
  | "WATCHING"
  | "MISSED"
  | "EXPIRED"
  | "TP_HIT"
  | "SL_HIT"
  | "UNKNOWN";

const STATE_ORDER: AlertState[] = [
  "ABANDON",
  "ENTER",
  "GET_READY",
  "ACTIVE",
  "WEAKENING",
  "WATCHING",
  "MISSED",
  "EXPIRED",
  "TP_HIT",
  "SL_HIT",
  "UNKNOWN",
];

const STATE_META: Record<
  AlertState,
  { label: string; color: string; bg: string; Icon: typeof Flame }
> = {
  ABANDON: { label: "ABANDON", color: "text-tv-red", bg: "bg-[color-mix(in_oklab,var(--tv-red)_18%,transparent)]", Icon: ShieldAlert },
  ENTER: { label: "ENTER", color: "text-tv-green", bg: "bg-[color-mix(in_oklab,var(--tv-green)_18%,transparent)]", Icon: Flame },
  GET_READY: { label: "GET READY", color: "text-tv-amber", bg: "bg-[color-mix(in_oklab,var(--tv-amber)_18%,transparent)]", Icon: Radio },
  ACTIVE: { label: "ACTIVE", color: "text-tv-blue", bg: "bg-[color-mix(in_oklab,var(--tv-blue)_14%,transparent)]", Icon: Crosshair },
  WEAKENING: { label: "WEAKENING", color: "text-tv-amber", bg: "bg-[color-mix(in_oklab,var(--tv-amber)_12%,transparent)]", Icon: AlertTriangle },
  WATCHING: { label: "WATCHING", color: "text-tv-muted", bg: "bg-tv-panel-2", Icon: Eye },
  MISSED: { label: "MISSED", color: "text-tv-dim", bg: "bg-tv-panel-2", Icon: Timer },
  EXPIRED: { label: "EXPIRED", color: "text-tv-dim", bg: "bg-tv-panel-2", Icon: Timer },
  TP_HIT: { label: "TP HIT", color: "text-tv-green", bg: "bg-tv-panel-2", Icon: ArrowUpRight },
  SL_HIT: { label: "SL HIT", color: "text-tv-red", bg: "bg-tv-panel-2", Icon: ArrowDownRight },
  UNKNOWN: { label: "—", color: "text-tv-muted", bg: "bg-tv-panel-2", Icon: Eye },
};

function deriveState(s: Signal): AlertState {
  // Prefer explicit state from alert state machine if present on meta or live_status
  const fromMeta = (s.meta as any)?.alert_state as string | undefined;
  if (fromMeta && fromMeta in STATE_META) return fromMeta as AlertState;
  if (s.outcome === "win") return "TP_HIT";
  if (s.outcome === "loss") return "SL_HIT";
  if (s.outcome) return "EXPIRED";
  const score = Math.abs(s.final_score ?? 0);
  const noise = s.live_noise ?? s.live_status?.noise?.state;
  if (noise === "adverse") return "WEAKENING";
  if (s.fired) return "ACTIVE";
  if (score >= 70) return "GET_READY";
  if (score >= 50) return "WATCHING";
  return "WATCHING";
}

function distToEntryAtr(s: Signal): number | null {
  const atr = s.live_status?.atr ?? (s.meta as any)?.atr;
  const price = s.live_status?.current_price;
  if (atr == null || atr <= 0 || price == null || s.entry == null) return null;
  return Math.abs(price - s.entry) / atr;
}

function winProb(s: Signal): { p: number | null; band: [number, number] | null } {
  const p =
    s.live_prob_win ??
    s.ml_prob_win ??
    s.live_status?.prob_win ??
    (typeof s.final_score === "number" ? Math.min(0.95, Math.max(0.05, 0.5 + s.final_score / 200)) : null);
  if (p == null) return { p: null, band: null };
  // crude uncertainty band until conformal arrives (Phase 5)
  const half = 0.08 + (1 - Math.abs(p - 0.5) * 2) * 0.06;
  return { p, band: [Math.max(0.02, p - half), Math.min(0.98, p + half)] };
}

interface GlanceCardProps {
  signal: Signal;
  state: AlertState;
  onSelect: (s: Signal) => void;
}

function GlanceCard({ signal: s, state, onSelect }: GlanceCardProps) {
  const meta = STATE_META[state];
  const Icon = meta.Icon;
  const dirLong = (s.direction ?? 0) >= 0;
  const dist = distToEntryAtr(s);
  const { p, band } = winProb(s);
  const inv = s.sl;
  const ageH = s.live_time_in_trade_hours ?? s.live_status?.time_in_trade_hours;
  const feedAge = (s.meta as any)?.feed_age_sec as number | undefined;
  const stale = feedAge != null && feedAge > 120;

  return (
    <button
      type="button"
      onClick={() => onSelect(s)}
      className={cn(
        "group flex w-full flex-col gap-2 rounded-xl border border-tv-border p-3 text-left transition-colors duration-150",
        "hover:border-tv-blue/60 hover:bg-tv-panel-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-tv-blue",
        meta.bg
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span
            className={cn(
              "inline-flex items-center gap-1 rounded-lg px-1.5 py-0.5 text-micro font-semibold uppercase tracking-wider",
              meta.color,
              "bg-black/20"
            )}
          >
            <Icon className="h-3 w-3" aria-hidden />
            {meta.label}
          </span>
          <span className="truncate text-desk font-semibold">{displayPair(s.pair)}</span>
          <span className="text-micro text-tv-muted">{s.timeframe}</span>
        </div>
        <span
          className={cn(
            "inline-flex items-center gap-0.5 text-caption font-medium",
            dirLong ? "text-tv-green" : "text-tv-red"
          )}
        >
          {dirLong ? <ArrowUpRight className="h-3.5 w-3.5" /> : <ArrowDownRight className="h-3.5 w-3.5" />}
          {dirLong ? "LONG" : "SHORT"}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-x-3 gap-y-1 text-caption sm:grid-cols-4">
        <div>
          <div className="text-micro text-tv-dim">Dist entry</div>
          <div className="tv-mono text-tv-text">
            {dist != null ? `${dist.toFixed(2)} ATR` : "—"}
            {s.entry != null && (
              <span className="ml-1 text-tv-muted">@{Number(s.entry).toFixed(s.pair.includes("JPY") ? 3 : 5)}</span>
            )}
          </div>
        </div>
        <div>
          <div className="text-micro text-tv-dim">Win prob</div>
          <div className="tv-mono">
            {p != null ? (
              <>
                <span className={p >= 0.55 ? "text-tv-green" : p <= 0.45 ? "text-tv-red" : "text-tv-text"}>
                  {(p * 100).toFixed(0)}%
                </span>
                {band && (
                  <span className="ml-1 text-micro text-tv-dim">
                    [{(band[0] * 100).toFixed(0)}–{(band[1] * 100).toFixed(0)}]
                  </span>
                )}
              </>
            ) : (
              "—"
            )}
          </div>
        </div>
        <div>
          <div className="text-micro text-tv-dim">Invalidation</div>
          <div className="tv-mono text-tv-text">
            {inv != null ? Number(inv).toFixed(s.pair.includes("JPY") ? 3 : 5) : "—"}
          </div>
        </div>
        <div>
          <div className="text-micro text-tv-dim">In state</div>
          <div className="tv-mono text-tv-text">
            {ageH != null ? `${ageH.toFixed(1)}h` : "—"}
            {stale && <span className="ml-1 text-tv-amber">stale</span>}
          </div>
        </div>
      </div>

      {/* Mini sparkline placeholder — Phase 4 keeps bundle small; real spark later */}
      <div className="flex h-6 items-end gap-px overflow-hidden rounded-lg bg-black/10 px-0.5">
        {Array.from({ length: 24 }).map((_, i) => {
          const h = 20 + ((s.id * 17 + i * 13) % 60);
          return (
            <div
              key={i}
              className={cn("w-full rounded-t-sm", dirLong ? "bg-tv-green/50" : "bg-tv-red/50")}
              style={{ height: `${h}%` }}
            />
          );
        })}
      </div>

      <div className="flex items-center justify-between text-micro text-tv-muted">
        <span className="truncate">{s.pattern}</span>
        <span className="tv-mono">score {Math.abs(s.final_score ?? 0).toFixed(0)}</span>
      </div>
    </button>
  );
}

interface HeatCell {
  pair: string;
  tf: string;
  state: AlertState;
  bias: string;
}

interface Props {
  actNow: Signal[];
  watch: Signal[];
  pairBias: PairBias[];
  onSelect: (s: Signal) => void;
  simulation?: boolean;
  feedStale?: boolean;
}

export default function GlancePage({
  actNow,
  watch,
  pairBias,
  onSelect,
  simulation = false,
  feedStale = false,
}: Props) {
  const cards = useMemo(() => {
    // Monitored/open only; hide under 45% win probability
    const all = [...actNow, ...watch].filter((s) => {
      const open = !s.outcome || s.outcome === "pending";
      if (!open) return false;
      const { p } = winProb(s);
      if (p != null && p < 0.45) return false;
      return true;
    });
    const enriched = all.map((s) => ({ signal: s, state: deriveState(s) }));
    enriched.sort((a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state));
    return enriched;
  }, [actNow, watch]);

  const heatmap = useMemo(() => {
    const tfs = ["1h", "4h"];
    const pairs = Array.from(new Set([...actNow, ...watch].map((s) => s.pair))).slice(0, 12);
    if (pairs.length === 0) {
      return (pairBias ?? []).slice(0, 8).flatMap((b) =>
        tfs.map((tf) => ({
          pair: b.pair,
          tf,
          state: "WATCHING" as AlertState,
          bias: b.bias,
        }))
      );
    }
    const byKey = new Map<string, HeatCell>();
    for (const s of [...actNow, ...watch]) {
      const st = deriveState(s);
      byKey.set(`${s.pair}|${s.timeframe}`, {
        pair: s.pair,
        tf: s.timeframe,
        state: st,
        bias: pairBias.find((b) => b.pair === s.pair)?.bias ?? "neutral",
      });
    }
    return pairs.flatMap((p) =>
      tfs.map((tf) => {
        const hit = byKey.get(`${p}|${tf}`);
        return (
          hit ?? {
            pair: p,
            tf,
            state: "WATCHING" as AlertState,
            bias: pairBias.find((b) => b.pair === p)?.bias ?? "neutral",
          }
        );
      })
    );
  }, [actNow, watch, pairBias]);

  return (
    <div className="page-root flex h-full min-h-0 flex-col overflow-hidden">
      {/* Banners */}
      {(simulation || feedStale) && (
        <div className="flex flex-wrap gap-2 border-b border-tv-border bg-tv-panel px-3 py-2">
          {simulation && (
            <span className="rounded-lg bg-tv-amber px-2 py-0.5 text-micro font-bold uppercase tracking-wider text-black">
              SIMULATION — not live prices
            </span>
          )}
          {feedStale && (
            <span className="rounded-lg bg-tv-red/90 px-2 py-0.5 text-micro font-bold uppercase tracking-wider text-white">
              Price feed stale — alerts suppressed
            </span>
          )}
        </div>
      )}

      {/* Heatmap */}
      <div className="border-b border-tv-border bg-tv-panel px-3 py-2">
        <div className="mb-1.5 flex items-center justify-between">
          <span className="text-micro font-semibold uppercase tracking-wider text-tv-dim">
            Pair × TF heatmap
          </span>
          <span className="text-micro text-tv-muted">state · bias</span>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {heatmap.map((cell) => {
            const m = STATE_META[cell.state];
            return (
              <div
                key={`${cell.pair}-${cell.tf}`}
                className={cn(
                  "flex min-w-[88px] flex-col rounded-lg border border-tv-border px-1.5 py-1",
                  m.bg
                )}
                title={`${displayPair(cell.pair)} ${cell.tf}: ${m.label} · bias ${cell.bias}`}
              >
                <span className="text-micro font-medium text-tv-text">
                  {displayPair(cell.pair)} <span className="text-tv-muted">{cell.tf}</span>
                </span>
                <span className={cn("text-micro font-semibold uppercase", m.color)}>{m.label}</span>
              </div>
            );
          })}
          {heatmap.length === 0 && (
            <span className="text-caption text-tv-muted">No active setups — run a scan</span>
          )}
        </div>
      </div>

      {/* Action cards */}
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-desk font-semibold">Action cards</h2>
          <span className="text-micro text-tv-muted">
            monitored · ≥45% · {cards.length} open
          </span>
        </div>
        {cards.length === 0 ? (
          <div className="flex h-40 flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-tv-border text-tv-muted">
            <Eye className="h-6 w-6 opacity-50" />
            <p className="text-caption">No monitored trades ≥45% win prob. Scan or open the Monitor.</p>
          </div>
        ) : (
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {cards.map(({ signal, state }) => (
              <GlanceCard key={signal.id} signal={signal} state={state} onSelect={onSelect} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
