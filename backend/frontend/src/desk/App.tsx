import { useEffect, useState } from "react";
import { BarChart3, List, Radio } from "lucide-react";
import type { MobilePane, Signal } from "./types";
import { cn } from "./utils";
import { ThemeProvider } from "./theme";
import { useDeskStore } from "./store";
import TopBar, { type DeskView } from "./TopBar";
import WatchlistPanel from "./WatchlistPanel";
import ChartPanel from "./ChartPanel";
import TriagePanel from "./TriagePanel";
import SignalDeepDive from "./SignalDeepDive";
import MonitorPage from "./MonitorPage";
import GlancePage from "./GlancePage";
import AlertsPage from "./AlertsPage";
import PerformancePage from "./PerformancePage";
import ModelLabPage from "./ModelLabPage";
import RiskCalendarPage from "./RiskCalendarPage";
import BottomTape from "./BottomTape";
import StatusBar from "./StatusBar";
import { playAlertSound, unlockAudio, isAudioUnlocked, type AlertSoundKind } from "./sounds";
import WaveField from "./WaveField";

const VIEW_KEY = "mayi-desk-view";
const FULL_PAGE_VIEWS: DeskView[] = ["glance", "alerts", "performance", "modellab", "risk", "monitor"];

function readSavedView(): DeskView {
  try {
    const v = localStorage.getItem(VIEW_KEY);
    if (
      v === "glance" ||
      v === "desk" ||
      v === "deep" ||
      v === "monitor" ||
      v === "alerts" ||
      v === "performance" ||
      v === "modellab" ||
      v === "risk"
    )
      return v;
  } catch {
    /* ignore */
  }
  return "desk";
}

function DeskShell() {
  const live = useDeskStore((s) => s.live);
  const scanning = useDeskStore((s) => s.scanning);
  const autoScanning = useDeskStore((s) => s.autoScanning);
  const killEnabled = useDeskStore((s) => s.killEnabled);
  const killBusy = useDeskStore((s) => s.killBusy);
  const ml = useDeskStore((s) => s.ml);
  const logs = useDeskStore((s) => s.logs);
  const orders = useDeskStore((s) => s.orders);
  const scan = useDeskStore((s) => s.scan);
  const toggleKill = useDeskStore((s) => s.toggleKill);
  const tick = useDeskStore((s) => s.tick);
  const hydrate = useDeskStore((s) => s.hydrate);
  const refreshFromBackend = useDeskStore((s) => s.refreshFromBackend);
  const backendOnline = useDeskStore((s) => s.backendOnline);
  const anyLoading = scanning || autoScanning;

  const [selected, setSelected] = useState<Signal | null>(null);
  const [activePair, setActivePair] = useState("EURUSD=X");
  const [view, setView] = useState<DeskView>(readSavedView);
  const [mobilePane, setMobilePane] = useState<MobilePane>("chart");
  const [tapeOpen, setTapeOpen] = useState(true);

  const setViewPersist = (v: DeskView) => {
    setView(v);
    try {
      localStorage.setItem(VIEW_KEY, v);
    } catch {
      /* ignore */
    }
  };

  // Keyboard: G toggles Glance
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.key === "g" || e.key === "G") {
        e.preventDefault();
        setViewPersist(view === "glance" ? "desk" : "glance");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [view]);

  useEffect(() => {
    hydrate();
  }, [hydrate]);

  // Phase 3: listen for alert events on /ws/tape and play 1s sounds
  useEffect(() => {
    if (backendOnline !== true) return;
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${window.location.host}/ws/tape`);
    ws.onmessage = (msg) => {
      try {
        const data = JSON.parse(msg.data);
        if (data?.type === "alert" && data.alert) {
          const alert = data.alert as {
            id?: string;
            signal_id?: number | string;
            pair?: string;
            timeframe?: string;
            direction?: string;
            state?: string;
            sound?: string | null;
            price?: number;
            reason?: string;
          };
          const state = String(alert.state || "").toUpperCase();
          const soundByState: Record<string, AlertSoundKind> = {
            GET_READY: "ready",
            ENTER: "enter",
            TP_HIT: "tp",
            SL_HIT: "sl",
            ABANDON: "abandon",
            ACT_NOW: "enter",
            CAUTION: "abandon",
            EXIT_WARNING: "abandon",
            REROUTE_CANDIDATE: "abandon",
          };
          const kind = soundByState[state] || alert.sound as AlertSoundKind | undefined;
          if (kind && ["ready", "enter", "abandon", "tp", "sl"].includes(kind)) {
            playAlertSound(kind);
          }

          if (["GET_READY", "ENTER", "TP_HIT", "SL_HIT", "ACT_NOW", "CAUTION", "EXIT_WARNING", "REROUTE_CANDIDATE"].includes(state)) {
            const labelByState: Record<string, string> = {
              GET_READY: "ENTRY NEAR",
              ENTER: "TRADE ENTRY",
              TP_HIT: "TAKE PROFIT HIT",
              SL_HIT: "STOP LOSS HIT",
              ACT_NOW: "FIRED · ACT NOW",
              CAUTION: "CAUTION ON OPEN TRADE",
              EXIT_WARNING: "BAD TRADE · CONSIDER EXIT",
              REROUTE_CANDIDATE: "REROUTE SUGGESTED · REVIEW",
            };
            const label = labelByState[state];
            const pair = alert.pair || "Trade";
            const direction = alert.direction ? ` ${alert.direction.toUpperCase()}` : "";
            const timeframe = alert.timeframe ? ` · ${alert.timeframe}` : "";
            const price = alert.price != null ? ` Price: ${alert.price}.` : "";
            const body = `${pair}${direction}${timeframe}. ${alert.reason || label}.${price}`;

            if ("Notification" in window && Notification.permission === "granted") {
              const notification = new Notification(`Ma-yi · ${label}`, {
                body,
                tag: `mayi-${alert.signal_id ?? alert.id ?? pair}-${state}`,
                data: { signalId: alert.signal_id, state },
              });
              notification.onclick = () => {
                window.focus();
                notification.close();
              };
            }

            const previousTitle = document.title;
            document.title = `🔔 ${label} — Ma-yi`;
            window.setTimeout(() => { document.title = previousTitle; }, 4000);
          }
        }
      } catch { /* ignore */ }
    };
    return () => { try { ws.close(); } catch { /* */ } };
  }, [backendOnline]);

  useEffect(() => {
    const id = window.setInterval(tick, 2200);
    return () => window.clearInterval(id);
  }, [tick]);

  useEffect(() => {
    if (backendOnline !== true) return;
    const id = window.setInterval(() => {
      void refreshFromBackend();
    }, 15_000);
    return () => window.clearInterval(id);
  }, [backendOnline, refreshFromBackend]);

  const actNow = live.act_now;
  const watch = live.watch;
  const firing = live.firing ?? [...actNow, ...watch];
  const forecasted =
    live.forecasted && live.forecasted.length > 0
      ? live.forecasted
      : [...(live.noise ?? []), ...watch].filter((s) => !s.outcome || s.outcome === "pending");
  const monitoredOpen = firing.filter((s) => !s.outcome || s.outcome === "pending");
  const pairBias = live.pair_bias ?? [];
  const stats = live.stats;

  useEffect(() => {
    if (!selected) {
      const first = actNow[0] ?? watch[0] ?? null;
      if (first) {
        setSelected(first);
        setActivePair(first.pair);
      }
    }
  }, [actNow, watch, selected]);

  const handleSelect = (s: Signal) => {
    setSelected(s);
    setActivePair(s.pair);
    setViewPersist("desk");
  };

  const handlePair = (pair: string) => {
    setActivePair(pair);
    const match = [...actNow, ...watch].find((s) => s.pair === pair);
    if (match) setSelected(match);
  };

  const briefParts = [
    `${forecasted.length} forecasted`,
    `${monitoredOpen.length} monitored`,
    backendOnline ? "backend live" : "demo mode",
  ];
  const brief = briefParts.join(" · ");

  return (
    <div className="desk-shell relative isolate flex h-dvh flex-col overflow-hidden bg-tv-bg text-tv-text">
      <WaveField className="pointer-events-none fixed inset-0 -z-10 opacity-60" gap={15} amplitude={0.2} speed={0.75} />
      <TopBar
        scanning={scanning}
        autoScanning={autoScanning}
        onScan={() => void scan()}
        killEnabled={killEnabled}
        killBusy={killBusy}
        onToggleKill={toggleKill}
        ml={ml}
        stats={stats}
        view={view}
        onViewChange={setViewPersist}
        timeframe="1h"
      />

      <div className="hidden items-center gap-2 border-b border-tv-border bg-tv-panel px-3 py-1.5 text-xs text-tv-muted md:flex">
        <span className="text-micro font-semibold uppercase tracking-wider text-tv-dim">Brief</span>
        <span className="truncate">{brief}</span>
        {ml?.paused && <span className="ml-auto text-tv-amber">ML paused · explore</span>}
      </div>

      {/* ---- Mobile panes ---- */}
      <div className="flex min-h-0 flex-1 md:hidden">
        <aside
          className={cn(
            "w-full flex-col border-r border-tv-border bg-tv-panel",
            mobilePane === "watch" ? "flex" : "hidden"
          )}
        >
          <WatchlistPanel
            activePair={activePair}
            onSelectPair={handlePair}
            pairBias={pairBias}
            forecasted={forecasted}
            fired={monitoredOpen}
            onSelectSignal={handleSelect}
          />
        </aside>

        <main className={cn("min-w-0 flex-1 flex-col", mobilePane === "chart" ? "flex" : "hidden")}>
          {view === "glance" ? (
            <GlancePage
              actNow={monitoredOpen.filter((s) => Math.abs(s.final_score) >= 70)}
              watch={monitoredOpen}
              pairBias={pairBias}
              onSelect={(s) => {
                handleSelect(s);
                setViewPersist("deep");
              }}
            />
          ) : view === "alerts" ? (
            <AlertsPage />
          ) : view === "performance" ? (
            <PerformancePage />
          ) : view === "modellab" ? (
            <ModelLabPage />
          ) : view === "risk" ? (
            <RiskCalendarPage />
          ) : view === "monitor" ? (
            <MonitorPage
              ml={ml}
              fallbackSignals={[...actNow, ...watch]}
              onSelectTrade={(s) => {
                handleSelect(s);
                setViewPersist("deep");
              }}
            />
          ) : view === "desk" ? (
            <ChartPanel
              pair={activePair}
              selected={selected}
              actNow={actNow}
              watch={firing}
              onSelect={handleSelect}
            />
          ) : (
            <SignalDeepDive signal={selected} onBack={() => setViewPersist("desk")} pairBias={pairBias} ml={ml} />
          )}
        </main>

        <aside
          className={cn("w-full flex-col bg-tv-panel", mobilePane === "triage" ? "flex" : "hidden")}
        >
          <TriagePanel
            actNow={actNow}
            watch={firing}
            monitored={monitoredOpen}
            selectedId={selected?.id}
            onSelect={handleSelect}
            loading={anyLoading}
          />
        </aside>
      </div>

      {/* ---- Desktop: fixed readable grid ---- */}
      <div
        className="hidden min-h-0 flex-1 md:grid"
        style={{
          gridTemplateColumns: "220px minmax(0, 1fr) 280px",
          gridTemplateRows: tapeOpen ? "minmax(0, 1fr) 180px" : "minmax(0, 1fr) 32px",
        }}
      >
        {/* Watchlist */}
        <aside className="min-h-0 overflow-hidden border-r border-tv-border bg-tv-panel" style={{ gridRow: "1 / -1" }}>
          <WatchlistPanel
            activePair={activePair}
            onSelectPair={handlePair}
            pairBias={pairBias}
            forecasted={forecasted}
            fired={monitoredOpen}
            onSelectSignal={handleSelect}
          />
        </aside>

        {/* Chart / Deep dive / Monitor / Glance / new pages */}
        <main
          className="min-h-0 min-w-0 overflow-hidden"
          style={FULL_PAGE_VIEWS.includes(view) ? { gridColumn: "2 / -1" } : undefined}
        >
          {view === "glance" ? (
            <GlancePage
              actNow={monitoredOpen.filter((s) => Math.abs(s.final_score) >= 70)}
              watch={monitoredOpen}
              pairBias={pairBias}
              onSelect={(s) => {
                handleSelect(s);
                setViewPersist("deep");
              }}
            />
          ) : view === "alerts" ? (
            <AlertsPage />
          ) : view === "performance" ? (
            <PerformancePage />
          ) : view === "modellab" ? (
            <ModelLabPage />
          ) : view === "risk" ? (
            <RiskCalendarPage />
          ) : view === "monitor" ? (
            <MonitorPage
              ml={ml}
              fallbackSignals={[...actNow, ...watch]}
              onSelectTrade={(s) => {
                handleSelect(s);
                setViewPersist("deep");
              }}
            />
          ) : view === "desk" ? (
            <div className="tv-classic h-full">
              <ChartPanel
                pair={activePair}
                selected={selected}
                actNow={actNow}
                watch={watch}
                onSelect={handleSelect}
              />
            </div>
          ) : (
            <SignalDeepDive signal={selected} onBack={() => setViewPersist("desk")} pairBias={pairBias} ml={ml} />
          )}
        </main>

        {/* Triage — hidden while full-page views own the right columns */}
        {!FULL_PAGE_VIEWS.includes(view) && (
          <aside className="min-h-0 overflow-hidden border-l border-tv-border bg-tv-panel">
            <TriagePanel
              actNow={actNow}
              watch={watch}
            monitored={monitoredOpen}
            selectedId={selected?.id}
              onSelect={handleSelect}
              loading={anyLoading}
            />
          </aside>
        )}

        {/* Bottom tape spans chart + triage columns */}
        <div className="min-h-0 overflow-hidden border-t border-tv-border" style={{ gridColumn: "2 / -1" }}>
          <BottomTape
            logs={logs}
            orders={orders}
            signals={[...actNow, ...watch].slice(0, 12)}
            collapsed={!tapeOpen}
            onToggle={() => setTapeOpen((v) => !v)}
          />
        </div>
      </div>

      <StatusBar pair={activePair} />

      <nav className="grid shrink-0 grid-cols-3 border-t border-tv-border bg-tv-panel pb-[env(safe-area-inset-bottom)] md:hidden">
        {(
          [
            ["watch", "Pairs", Radio],
            ["chart", "Chart", BarChart3],
            ["triage", "Triage", List],
          ] as const
        ).map(([id, label, Icon]) => (
          <button
            key={id}
            onClick={() => setMobilePane(id)}
            className={cn(
              "flex min-h-12 flex-col items-center justify-center gap-0.5 py-2.5 text-micro font-medium",
              mobilePane === id ? "text-tv-text" : "text-tv-muted"
            )}
          >
            <Icon className="h-4 w-4" />
            {label}
          </button>
        ))}
      </nav>
    </div>
  );
}

export default function DeskApp() {
  return (
    <ThemeProvider>
      <DeskShell />
    </ThemeProvider>
  );
}
