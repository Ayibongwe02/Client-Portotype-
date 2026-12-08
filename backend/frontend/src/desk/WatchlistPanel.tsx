import { TrendingDown, TrendingUp, Minus, Sparkles, Crosshair } from "lucide-react";
import type { PairBias, Signal } from "./types";
import { biasColor, cn, displayPair, formatPrice } from "./utils";
import { useDeskStore } from "./store";

interface Props {
  activePair: string;
  onSelectPair: (p: string) => void;
  pairBias: PairBias[];
  forecasted: Signal[];
  fired: Signal[];
  onSelectSignal?: (s: Signal) => void;
}

function winProb(s: Signal): number | null {
  const p =
    s.live_prob_win ??
    s.ml_prob_win ??
    s.live_status?.prob_win ??
    (typeof s.final_score === "number"
      ? Math.min(0.95, Math.max(0.05, 0.5 + s.final_score / 200))
      : null);
  return p;
}

export default function WatchlistPanel({
  activePair,
  onSelectPair,
  pairBias,
  forecasted,
  fired,
  onSelectSignal,
}: Props) {
  const feed = useDeskStore((s) => s.feed);
  const biasMap = Object.fromEntries((pairBias || []).map((b) => [b.pair, b]));

  const byPair = new Map<string, Signal>();
  for (const s of forecasted) {
    const prev = byPair.get(s.pair);
    if (!prev || Math.abs(s.final_score) > Math.abs(prev.final_score)) byPair.set(s.pair, s);
  }
  const rows = Array.from(byPair.values()).sort(
    (a, b) => Math.abs(b.final_score) - Math.abs(a.final_score)
  );

  const firedPairs = new Set(fired.map((s) => s.pair));
  const overlap = rows.filter((s) => firedPairs.has(s.pair)).length;
  const onlyForecast = Math.max(0, rows.length - overlap);
  const onlyFired = Math.max(0, fired.length - overlap);

  return (
    <div className="flex h-full min-h-0 flex-col bg-tv-panel" data-feed={feed}>
      <div className="flex items-center justify-between border-b border-tv-border px-3 py-2">
        <div className="flex items-center gap-1.5">
          <Sparkles className="h-3.5 w-3.5 text-tv-blue" />
          <div className="text-caption font-semibold uppercase tracking-wider text-tv-muted">
            Forecasted trades
          </div>
        </div>
        <span className="text-micro text-tv-dim">{rows.length}</span>
      </div>

      <div className="border-b border-tv-border px-3 py-2">
        <div className="mb-1.5 flex items-center gap-1.5 text-micro font-semibold uppercase tracking-wider text-tv-dim">
          <Crosshair className="h-3 w-3" />
          Forecast vs Fired
        </div>
        <div className="grid grid-cols-3 gap-1.5 text-center">
          <div className="rounded-lg border border-tv-border bg-tv-panel-2 px-1.5 py-1.5">
            <div className="tv-mono text-desk font-semibold text-tv-blue">{onlyForecast}</div>
            <div className="text-micro text-tv-dim">forecast only</div>
          </div>
          <div className="rounded-lg border border-tv-border bg-tv-panel-2 px-1.5 py-1.5">
            <div className="tv-mono text-desk font-semibold text-tv-amber">{overlap}</div>
            <div className="text-micro text-tv-dim">both</div>
          </div>
          <div className="rounded-lg border border-tv-border bg-tv-panel-2 px-1.5 py-1.5">
            <div className="tv-mono text-desk font-semibold text-tv-green">{onlyFired}</div>
            <div className="text-micro text-tv-dim">fired only</div>
          </div>
        </div>
        <p className="mt-1.5 text-micro leading-snug text-tv-dim">
          Forecasted = high-score setups not yet (or just becoming) fired. Fired =
          open trades the monitor is tracking.
        </p>
      </div>

      <div className="grid grid-cols-[1fr_auto_auto] gap-x-2 border-b border-tv-border px-3 py-1 text-micro uppercase tracking-wider text-tv-dim">
        <span>Pair · side</span>
        <span className="text-right">Entry</span>
        <span className="w-12 text-right">Prob</span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {rows.length === 0 && (
          <div className="px-3 py-6 text-center text-caption text-tv-muted">
            No forecasted setups yet. Run a scan.
          </div>
        )}
        {rows.map((s) => {
          const pair = s.pair;
          const bias = biasMap[pair];
          const isActive = activePair === pair;
          const biasStr = (bias?.bias || "neutral").toLowerCase();
          const isAlsoFired = firedPairs.has(pair);
          const p = winProb(s);

          return (
            <button
              key={`${s.id}-${pair}`}
              onClick={() => {
                onSelectPair(pair);
                onSelectSignal?.(s);
              }}
              className={cn(
                "w-full border-b border-tv-border px-3 py-2 text-left transition-colors duration-150",
                isActive
                  ? "border-l-2 border-l-tv-blue bg-[color-mix(in_oklab,var(--tv-blue)_12%,transparent)]"
                  : "border-l-2 border-l-transparent hover:bg-tv-hover"
              )}
            >
              <div className="grid grid-cols-[1fr_auto_auto] items-baseline gap-x-2">
                <span className="min-w-0 truncate text-desk font-semibold">
                  {displayPair(pair)}
                  <span className="ml-1 text-micro text-tv-muted">{s.timeframe}</span>
                  {isAlsoFired && (
                    <span className="ml-1 rounded bg-[color-mix(in_oklab,var(--tv-green)_20%,transparent)] px-1 text-micro text-tv-green">
                      live
                    </span>
                  )}
                </span>
                <span className="tv-mono text-caption text-tv-text">{formatPrice(s.entry, pair)}</span>
                <span
                  className={cn(
                    "tv-mono w-12 text-right text-micro font-medium",
                    p != null && p >= 0.55 ? "text-tv-green" : p != null && p <= 0.45 ? "text-tv-red" : "text-tv-muted"
                  )}
                >
                  {p != null ? `${(p * 100).toFixed(0)}%` : "—"}
                </span>
              </div>
              <div className="mt-1 flex items-center gap-2">
                <span className="tv-mono text-micro text-tv-dim">
                  {s.direction > 0 ? "LONG" : "SHORT"} {Math.abs(Number(s.final_score)).toFixed(0)}
                </span>
                <BiasIcon bias={biasStr} />
                <span className="text-micro capitalize" style={{ color: biasColor(biasStr) }}>
                  {biasStr}
                </span>
                {bias?.aligned && <span className="text-micro text-tv-green">aligned</span>}
                <span className="ml-auto truncate text-micro font-medium text-tv-muted">
                  {s.pattern?.replace(/_/g, " ")}
                </span>
              </div>
            </button>
          );
        })}
      </div>

      <div className="border-t border-tv-border px-3 py-2 text-micro text-tv-dim">
        Forecasted setups · versus open fired trades on the right.
      </div>
    </div>
  );
}

function BiasIcon({ bias }: { bias: string }) {
  if (bias.includes("bull")) return <TrendingUp className="h-3 w-3 text-tv-green" />;
  if (bias.includes("bear")) return <TrendingDown className="h-3 w-3 text-tv-red" />;
  return <Minus className="h-3 w-3 text-tv-muted" />;
}
