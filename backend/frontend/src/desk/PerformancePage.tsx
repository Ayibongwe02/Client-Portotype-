/**
 * Phase 4 — Performance page
 * Equity curve placeholder, win rate by pattern/session/pair, calibration.
 * Backtest vs live clearly separated.
 */
import { useEffect, useState } from "react";
import { BarChart3, Loader2 } from "lucide-react";
import { cn } from "./utils";
import * as api from "./api";

interface Summary {
  live?: {
    wins: number;
    losses: number;
    pending: number;
    win_rate: number;
    expectancy?: number;
  };
  backtest?: {
    trades: number;
    win_rate: number;
    expectancy?: number;
  };
  by_pattern?: Array<{ pattern: string; n: number; win_rate: number; expectancy_r?: number; gate?: string }>;
  breakeven_win_rate?: number | null;
  by_pair?: Array<{ pair: string; n: number; win_rate: number }>;
}

export default function PerformancePage() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const data = await api.fetchPerformanceSummary();
        if (!cancelled) setSummary(data);
      } catch (e: any) {
        if (!cancelled) setError(e?.message || "Failed to load performance");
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
        <BarChart3 className="h-4 w-4 text-tv-blue" />
        <h2 className="text-desk font-semibold">Performance</h2>
        <span className="text-micro text-tv-muted">live · backtest · calibration</span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3 space-y-4">
        {loading && (
          <div className="flex items-center gap-2 text-tv-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading…
          </div>
        )}
        {error && <p className="text-caption text-tv-red">{error}</p>}

        {/* Live vs Backtest cards */}
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">Live (out-of-sample)</div>
            {summary?.live ? (
              <div className="mt-2 space-y-1 text-caption">
                <div>
                  W/L{" "}
                  <span className="text-tv-green">{summary.live.wins}</span>/
                  <span className="text-tv-red">{summary.live.losses}</span>
                  <span className="ml-2 text-tv-muted">({summary.live.pending} pending)</span>
                </div>
                <div>
                  Win rate{" "}
                  <span className="tv-mono text-tv-text">
                    {(summary.live.win_rate * 100).toFixed(1)}%
                  </span>
                </div>
                {summary.live.expectancy != null && (
                  <div>
                    Expectancy{" "}
                    <span
                      className={cn(
                        "tv-mono",
                        summary.live.expectancy >= 0 ? "text-tv-green" : "text-tv-red"
                      )}
                    >
                      {summary.live.expectancy.toFixed(2)} R
                    </span>
                  </div>
                )}
              </div>
            ) : (
              <p className="mt-2 text-caption text-tv-muted">No live outcomes yet</p>
            )}
          </div>

          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">
              Backtest (in-sample / walk-forward)
            </div>
            {summary?.backtest ? (
              <div className="mt-2 space-y-1 text-caption">
                <div>
                  Trades <span className="tv-mono">{summary.backtest.trades}</span>
                </div>
                <div>
                  Win rate{" "}
                  <span className="tv-mono">
                    {(summary.backtest.win_rate * 100).toFixed(1)}%
                  </span>
                </div>
                {summary.backtest.expectancy != null && (
                  <div>
                    Expectancy{" "}
                    <span className="tv-mono">{summary.backtest.expectancy.toFixed(2)} R</span>
                  </div>
                )}
              </div>
            ) : (
              <p className="mt-2 text-caption text-tv-muted">
                Run label factory (Phase 5) for richer backtest stats
              </p>
            )}
          </div>
        </div>

        {/* By pattern */}
        <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
          <div className="mb-2 text-micro font-semibold uppercase tracking-wider text-tv-dim">
            Win rate by pattern
          </div>
          {(summary?.by_pattern?.length ?? 0) === 0 ? (
            <p className="text-caption text-tv-muted">No pattern breakdown yet</p>
          ) : (
            <table className="w-full text-caption">
              <thead>
                <tr className="text-left text-micro text-tv-dim">
                  <th className="pb-1">Pattern</th>
                  <th className="pb-1">N</th>
                  <th className="pb-1">WR</th>
                  <th className="pb-1">Exp (R)</th>
                  <th className="pb-1">Gate</th>
                </tr>
              </thead>
              <tbody>
                {summary!.by_pattern!.map((row) => (
                  <tr key={row.pattern} className="border-t border-tv-border/50">
                    <td className="py-1">{row.pattern}</td>
                    <td className="tv-mono py-1">{row.n}</td>
                    <td className="tv-mono py-1">{(row.win_rate * 100).toFixed(0)}%</td>
                    <td className="tv-mono py-1">
                      {row.expectancy_r === undefined ? "—" : `${row.expectancy_r >= 0 ? "+" : ""}${row.expectancy_r.toFixed(2)}`}
                    </td>
                    <td className="py-1">
                      {row.gate === "allow" ? "★ allow" : row.gate === "block" ? "blocked" : row.gate === "insufficient" ? "need data" : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Calibration placeholder */}
        <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
          <div className="mb-1 text-micro font-semibold uppercase tracking-wider text-tv-dim">
            Calibration (reliability)
          </div>
          <p className="text-caption text-tv-muted">
            Reliability curve and Brier score will appear after the calibrated ensemble lands
            (Phase 5). Until then only out-of-sample counts above are shown — never claim
            accuracy numbers that are not OOS.
          </p>
          <div className="mt-3 flex h-32 items-end gap-1 rounded-lg bg-black/10 p-2">
            {[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9].map((x) => (
              <div key={x} className="flex flex-1 flex-col items-center gap-0.5">
                <div
                  className="w-full rounded-t-sm bg-tv-blue/40"
                  style={{ height: `${x * 90}%` }}
                  title={`bin ${x}`}
                />
                <span className="text-[9px] text-tv-dim">{x.toFixed(1)}</span>
              </div>
            ))}
          </div>
          <p className="mt-1 text-micro text-tv-dim">placeholder diagonal — real curve post Phase 5</p>
        </div>
      </div>
    </div>
  );
}
