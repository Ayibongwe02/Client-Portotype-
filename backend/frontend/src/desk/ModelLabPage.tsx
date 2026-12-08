/**
 * Phase 4 — Model Lab
 * Feature importance, champion vs challenger, drift, forecast status.
 */
import { useEffect, useState } from "react";
import { Brain, Loader2, Upload, RefreshCw } from "lucide-react";
import { cn } from "./utils";
import * as api from "./api";
import type { MlStatus } from "./types";

interface LabData {
  health?: string;
  n_samples?: number;
  feature_importance?: Array<{ feature: string; importance: number }>;
  champion?: { version?: string; metrics?: Record<string, number> };
  challenger?: { version?: string; metrics?: Record<string, number> } | null;
  drift?: { psi?: number; status?: string };
  forecast?: {
    enabled?: boolean;
    model_id?: string | null;
    available?: boolean;
    last_run?: string | null;
    state?: string;
    message?: string;
    packages?: Record<string, boolean>;
    cached_forecasts?: number;
    load_error?: string | null;
  };
  message?: string;
}

export default function ModelLabPage() {
  const [lab, setLab] = useState<LabData | null>(null);
  const [mlStatus, setMlStatus] = useState<MlStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [importing, setImporting] = useState(false);
  const [importMsg, setImportMsg] = useState<{ ok: boolean; message: string } | null>(null);
  const [retraining, setRetraining] = useState(false);

  const reloadLab = async () => {
    try {
      setLab(await api.fetchModelLab());
    } catch {
      /* ignore */
    }
  };

  const runRetrain = async () => {
    setRetraining(true);
    setImportMsg(null);
    try {
      const r = await api.retrainMl();
      const n = r.n_samples ?? (r as any).n_train;
      setImportMsg({
        ok: r.ok !== false,
        message:
          r.ok === false
            ? String(r.reason || "Retrain failed")
            : `Retrain complete${n != null ? ` · ${n} samples` : ""}`,
      });
      await reloadLab();
    } catch (e: any) {
      setImportMsg({ ok: false, message: e?.message || "Retrain failed" });
    } finally {
      setRetraining(false);
    }
  };

  const onImportFile = async (file: File | null) => {
    if (!file) return;
    setImporting(true);
    setImportMsg(null);
    try {
      const r = await api.importLabels(file, true);
      const n = r.imported ?? 0;
      const skipped = r.skipped ?? 0;
      const samples = r.retrain?.n_samples;
      setImportMsg({
        ok: !!r.ok,
        message: r.ok
          ? `Imported ${n} labels (${skipped} skipped)${samples != null ? ` · model now ${samples} samples` : " · retrained"}`
          : String(r.reason || "Import failed"),
      });
      await reloadLab();
    } catch (e: any) {
      setImportMsg({ ok: false, message: e?.message || "Upload failed" });
    } finally {
      setImporting(false);
    }
  };

  const runTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const r = await api.testForecaster();
      setTestResult({ ok: r.ok, message: r.ok ? `${r.message} (${r.seconds}s)` : `Failed at "${r.stage}": ${r.message}` });
      setLab(await api.fetchModelLab());
    } catch (e: any) {
      setTestResult({ ok: false, message: e?.message || "Test request failed" });
    } finally {
      setTesting(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const data = await api.fetchModelLab();
        if (!cancelled) setLab(data);
      } catch (e: any) {
        if (!cancelled) setError(e?.message || "Failed to load model lab");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const refreshStatus = async () => {
      try {
        const status = await api.fetchMlStatus();
        if (!cancelled) setMlStatus(status);
      } catch (e: any) {
        if (!cancelled) {
          setMlStatus({
            health: "unavailable",
            available: false,
            message: e?.message || "Could not load ML status.",
          });
        }
      }
    };
    void refreshStatus();
    const id = window.setInterval(() => void refreshStatus(), 5000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, []);

  const mlBusy = retraining || !!mlStatus?.training || !!mlStatus?.factory_generating;
  const mlState = !mlStatus
    ? "Checking status"
    : mlStatus.training || retraining
      ? "Training model"
      : mlStatus.factory_generating
        ? "Preparing historical labels"
        : mlStatus.available === false
          ? "Unavailable"
          : mlStatus.trained === false
            ? "Awaiting labels"
            : "Ready";
  const mlMessage = !mlStatus
    ? "Connecting to the learner…"
    : mlStatus.training || retraining
      ? "Fitting the model from resolved outcomes. This indicator updates until training finishes."
      : mlStatus.factory_generating
        ? "Generating labels from real historical candles. The model will need a retrain after this completes."
        : mlStatus.message || "The learner is ready.";

  return (
    <div className="page-root flex h-full min-h-0 flex-col overflow-hidden">
      <div className="flex items-center gap-2 border-b border-tv-border bg-tv-panel px-3 py-2">
        <Brain className="h-4 w-4 text-tv-blue" />
        <h2 className="text-desk font-semibold">Model Lab</h2>
        <span className="text-micro text-tv-muted">importance · champion · drift · forecast</span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3 space-y-4">
        <div className="rounded-xl border border-tv-border bg-tv-panel p-4">
          <div className="mb-2 flex items-center gap-2">
            {mlBusy || !mlStatus ? (
              <Loader2 className="h-4 w-4 animate-spin text-tv-blue" />
            ) : (
              <Brain className={cn("h-4 w-4", mlStatus.available === false ? "text-tv-red" : "text-tv-blue")} />
            )}
            <h3 className="text-desk font-semibold">ML readiness</h3>
            <span
              className={cn(
                "ml-auto text-caption font-medium",
                mlBusy ? "text-tv-blue" : mlStatus?.available === false ? "text-tv-red" : "text-tv-muted"
              )}
            >
              {mlState}
            </span>
          </div>
          <p className="text-caption text-tv-muted">{mlMessage}</p>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-micro text-tv-dim">
            <span>Trained samples: <span className="tv-mono">{mlStatus?.n_samples ?? "—"}</span></span>
            <span>Real-history labels: <span className="tv-mono">{mlStatus?.n_factory ?? 0}</span></span>
          </div>
        </div>

        {/* Labels / stale ML recovery */}
        <div className="rounded-xl border border-tv-border bg-tv-panel p-4">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <Upload className="h-4 w-4 text-tv-blue" />
            <h3 className="text-desk font-semibold">Feed labels · fix stale ML</h3>
            <span className="text-micro text-tv-muted">
              Learns from closed forecasted + fired trades · or upload history when scans go quiet
            </span>
          </div>
          <p className="mb-3 text-caption text-tv-muted leading-relaxed">
            The model trains on win/loss outcomes. Resolved forecast setups now count too.
            If nothing new is labeling, upload a <span className="text-tv-text">.zip</span> of
            CSV/JSON/JSONL trade journals (columns: outcome or pnl, pair/symbol, direction/side,
            optional entry/sl/tp/pattern/score/timeframe).
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-tv-border bg-tv-panel-2 px-2.5 py-1.5 text-caption font-medium hover:bg-tv-hover">
              <Upload className="h-3.5 w-3.5" />
              {importing ? "Importing…" : "Upload zip / csv / json"}
              <input
                type="file"
                accept=".zip,.csv,.json,.jsonl,.ndjson,application/zip,text/csv,application/json"
                className="hidden"
                disabled={importing || retraining}
                onChange={(e) => {
                  const f = e.target.files?.[0] ?? null;
                  e.target.value = "";
                  void onImportFile(f);
                }}
              />
            </label>
            <button
              type="button"
              onClick={() => void runRetrain()}
              disabled={importing || retraining}
              className="inline-flex items-center gap-1.5 rounded-lg border border-tv-border bg-tv-panel-2 px-2.5 py-1.5 text-caption font-medium hover:bg-tv-hover disabled:opacity-50"
            >
              {(importing || retraining) && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              <RefreshCw className="h-3.5 w-3.5" />
              Force retrain
            </button>
          </div>
          {importMsg && (
            <p className={cn("mt-2 text-caption", importMsg.ok ? "text-tv-green" : "text-tv-red")}>
              {importMsg.message}
            </p>
          )}
        </div>

        {loading && (
          <div className="flex items-center gap-2 text-tv-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading…
          </div>
        )}
        {error && <p className="text-caption text-tv-red">{error}</p>}

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">Champion</div>
            <div className="mt-2 text-caption">
              <div>
                Version{" "}
                <span className="tv-mono">{lab?.champion?.version ?? (typeof lab?.health === "object" ? (lab?.health as any)?.state : lab?.health) ?? "—"}</span>
              </div>
              <div>
                Samples <span className="tv-mono">{lab?.n_samples ?? "—"}</span>
              </div>
              {lab?.champion?.metrics && (
                <ul className="mt-1 space-y-0.5 text-micro text-tv-muted">
                  {Object.entries(lab.champion.metrics).map(([k, v]) => (
                    <li key={k}>
                      {k}: <span className="tv-mono text-tv-text">{Number(v).toFixed(3)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">
              Challenger / promotion
            </div>
            {lab?.challenger ? (
              <div className="mt-2 text-caption">
                <div className="tv-mono">{lab.challenger.version}</div>
                {lab.challenger.metrics && (
                  <ul className="mt-1 space-y-0.5 text-micro text-tv-muted">
                    {Object.entries(lab.challenger.metrics).map(([k, v]) => (
                      <li key={k}>
                        {k}: <span className="tv-mono text-tv-text">{Number(v).toFixed(3)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <p className="mt-2 text-caption text-tv-muted">
                No challenger yet. Phase 5 ensemble trains challengers on purged hold-out.
              </p>
            )}
          </div>
        </div>

        <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
          <div className="mb-2 text-micro font-semibold uppercase tracking-wider text-tv-dim">
            Feature importance
          </div>
          {(lab?.feature_importance?.length ?? 0) === 0 ? (
            <p className="text-caption text-tv-muted">
              Importance scores appear after the next retrain (or Phase 5 ensemble).
            </p>
          ) : (
            <div className="space-y-1">
              {lab!.feature_importance!.slice(0, 12).map((f) => (
                <div key={f.feature} className="flex items-center gap-2 text-caption">
                  <span className="w-36 truncate text-tv-muted">{f.feature}</span>
                  <div className="h-2 flex-1 overflow-hidden rounded-lg bg-black/20">
                    <div
                      className="h-full rounded-lg bg-tv-blue/70"
                      style={{ width: `${Math.min(100, f.importance * 100)}%` }}
                    />
                  </div>
                  <span className="tv-mono w-10 text-right text-micro">
                    {(f.importance * 100).toFixed(1)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">Drift</div>
            <p className="mt-2 text-caption text-tv-muted">
              PSI and live-vs-backtest hit-rate are display-only (never gate scan/learn). Phase 6
              fills this panel.
            </p>
            {lab?.drift && (
              <div className="mt-2 text-caption">
                Status{" "}
                <span
                  className={cn(
                    lab.drift.status === "ok" ? "text-tv-green" : "text-tv-amber"
                  )}
                >
                  {lab.drift.status ?? "—"}
                </span>
                {lab.drift.psi != null && (
                  <span className="ml-2 tv-mono">PSI {lab.drift.psi.toFixed(3)}</span>
                )}
              </div>
            )}
          </div>

          <div className="rounded-xl border border-tv-border bg-tv-panel p-3">
            <div className="text-micro font-semibold uppercase tracking-wider text-tv-dim">
              Forecast model (Phase 7)
            </div>
            <div className="mt-2 text-caption">
              <div>
                Enabled:{" "}
                <span className={lab?.forecast?.enabled ? "text-tv-green" : "text-tv-muted"}>
                  {lab?.forecast?.enabled ? "yes" : "no"}
                </span>
              </div>
              <div>
                Model: <span className="tv-mono">{lab?.forecast?.model_id ?? "—"}</span>
              </div>
              <div>
                Working:{" "}
                <span className={lab?.forecast?.available ? "text-tv-green" : "text-tv-amber"}>
                  {lab?.forecast?.available ? "yes" : "not yet"}
                </span>
              </div>
              {lab?.forecast?.packages && (
                <div>
                  Packages:{" "}
                  {Object.entries(lab.forecast.packages).map(([k, ok]) => (
                    <span key={k} className={cn("mr-2 tv-mono", ok ? "text-tv-green" : "text-tv-red")}>
                      {k} {ok ? "✓" : "✗"}
                    </span>
                  ))}
                </div>
              )}
              {lab?.forecast?.cached_forecasts != null && (
                <div>
                  Forecasts produced: <span className="tv-mono">{lab.forecast.cached_forecasts}</span>
                  {lab.forecast.last_run && (
                    <span className="text-tv-muted"> · last {new Date(lab.forecast.last_run).toLocaleString()}</span>
                  )}
                </div>
              )}
              {lab?.forecast?.message && (
                <p className="mt-2 text-tv-muted">{lab.forecast.message}</p>
              )}
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void runTest()}
                  disabled={testing || lab?.forecast?.enabled === false}
                  className="flex items-center gap-1.5 rounded-lg border border-tv-border bg-tv-panel-2 px-2.5 py-1 text-caption font-medium hover:bg-tv-hover disabled:opacity-50"
                >
                  {testing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  Test forecaster
                </button>
                {testing && (
                  <span className="text-micro text-tv-muted">First run downloads the model — can take a few minutes.</span>
                )}
              </div>
              {testResult && (
                <p className={cn("mt-2", testResult.ok ? "text-tv-green" : "text-tv-red")}>{testResult.message}</p>
              )}
            </div>
          </div>
        </div>

        {lab?.message && (
          <p className="text-caption text-tv-muted">{lab.message}</p>
        )}
      </div>
    </div>
  );
}
