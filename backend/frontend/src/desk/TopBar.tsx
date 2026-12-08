import { useEffect, useState } from "react";
import {
  Radio,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Brain,
  LayoutDashboard,
  Crosshair,
  Clock,
  Gauge,
  Eye,
  Bell,
  BarChart3,
  Shield,
  BellRing,
  Loader2,
} from "lucide-react";
import type { MlStatus, Stats, TvTheme } from "./types";
import { cn, formatCountdown, formatWinRate, secondsToNextClose } from "./utils";
import { useTvTheme } from "./theme";
import { unlockAudio, isAudioUnlocked } from "./sounds";

// Unlock AudioContext on first user gesture (browsers block autoplay)
if (typeof window !== "undefined") {
  const unlock = () => { unlockAudio(); window.removeEventListener("pointerdown", unlock); };
  window.addEventListener("pointerdown", unlock, { once: true });
}

export type DeskView =
  | "desk"
  | "deep"
  | "monitor"
  | "glance"
  | "alerts"
  | "performance"
  | "modellab"
  | "risk";

interface Props {
  scanning: boolean;
  autoScanning?: boolean;
  onScan: () => void;
  killEnabled: boolean;
  killBusy?: boolean;
  onToggleKill: () => void;
  ml?: MlStatus;
  stats?: Stats;
  view: DeskView;
  onViewChange: (v: DeskView) => void;
  /** Primary timeframe used for next-close countdown (default 1h). */
  timeframe?: string;
}

const THEMES: { id: TvTheme; label: string }[] = [
  { id: "dark", label: "Dark" },
  { id: "black", label: "Black" },
  { id: "light", label: "Light" },
];

export default function TopBar({
  scanning,
  autoScanning = false,
  onScan,
  killEnabled,
  killBusy,
  onToggleKill,
  ml,
  stats,
  view,
  onViewChange,
  timeframe = "1h",
}: Props) {
  const { theme, setTheme } = useTvTheme();
  const health = String((ml?.health as any)?.state ?? ml?.health ?? "unknown").toLowerCase();
  const mlBusy = !!ml?.loading || !!ml?.training || !!ml?.factory_generating;
  const mlLabel = ml?.training
    ? "training"
    : ml?.factory_generating
      ? "building labels"
      : ml?.loading
        ? "loading"
        : ml?.available === false
          ? "unavailable"
          : ml?.trained === false
            ? "awaiting labels"
            : health;
  const healthColor = mlBusy
    ? "text-tv-blue"
    : health === "healthy"
      ? "text-tv-green"
      : health === "unavailable" || health === "error"
        ? "text-tv-red"
      : health.includes("overfit") || health === "paused"
        ? "text-tv-amber"
        : ml?.trained === false
          ? "text-tv-amber"
        : "text-tv-muted";
  const busy = scanning || autoScanning;
  const [secsLeft, setSecsLeft] = useState(() => secondsToNextClose(timeframe));
  const [notificationPermission, setNotificationPermission] = useState<NotificationPermission | "unsupported">(() =>
    typeof window !== "undefined" && "Notification" in window ? Notification.permission : "unsupported"
  );

  const enableBrowserNotifications = async () => {
    if (!("Notification" in window)) {
      setNotificationPermission("unsupported");
      return;
    }
    try {
      setNotificationPermission(await Notification.requestPermission());
    } catch {
      setNotificationPermission(Notification.permission);
    }
  };

  useEffect(() => {
    setSecsLeft(secondsToNextClose(timeframe));
    const id = window.setInterval(() => {
      setSecsLeft(secondsToNextClose(timeframe));
    }, 1000);
    return () => window.clearInterval(id);
  }, [timeframe]);

  const scanLabel = autoScanning ? "Auto-scanning…" : scanning ? "Scanning…" : "Scan now";
  const countdownLabel = formatCountdown(secsLeft);

  return (
    <header className="flex min-h-11 shrink-0 items-center gap-2 border-b border-tv-border bg-tv-panel px-2 py-1.5 sm:px-3">
      <div className="flex items-center gap-2 border-r border-tv-border pr-2 sm:pr-3">
        <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-tv-blue">
          <Radio className="h-4 w-4 text-white" />
        </div>
        <div className="hidden leading-tight sm:block">
          <div className="flex items-center gap-1.5">
            <span className="text-desk font-semibold tracking-tight">Ma-yi</span>
            <span className="rounded-lg bg-tv-blue px-1 py-px text-micro font-semibold uppercase tracking-wider text-white">
              Sentinel
            </span>
          </div>
          <div className="-mt-0.5 text-micro text-tv-muted">Live Command · Stage 4</div>
        </div>
      </div>

      <div className="flex items-center gap-0.5 rounded-lg border border-tv-border bg-tv-panel-2 p-0.5">
        <button
          onClick={() => onViewChange("glance")}
          title="Glance mode (G)"
          className={cn(
            "flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-caption font-medium transition-colors duration-150 sm:px-2.5",
            view === "glance" ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
          )}
        >
          <Eye className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Glance</span>
        </button>
        <button
          onClick={() => onViewChange("desk")}
          className={cn(
            "flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-caption font-medium transition-colors duration-150 sm:px-2.5",
            view === "desk" ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
          )}
        >
          <LayoutDashboard className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Desk</span>
        </button>
        <button
          onClick={() => onViewChange("deep")}
          className={cn(
            "flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-caption font-medium transition-colors duration-150 sm:px-2.5",
            view === "deep" ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
          )}
        >
          <Crosshair className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Deep</span>
        </button>
        <button
          onClick={() => onViewChange("monitor")}
          className={cn(
            "flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-caption font-medium transition-colors duration-150 sm:px-2.5",
            view === "monitor" ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
          )}
        >
          <Gauge className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Monitor</span>
        </button>
        <button
          onClick={() => onViewChange("alerts")}
          className={cn(
            "flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-caption font-medium transition-colors duration-150 sm:px-2.5",
            view === "alerts" ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
          )}
        >
          <Bell className="h-3.5 w-3.5" />
          <span className="hidden lg:inline">Alerts</span>
        </button>
        <button
          onClick={() => onViewChange("performance")}
          className={cn(
            "flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-caption font-medium transition-colors duration-150 sm:px-2.5",
            view === "performance" ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
          )}
        >
          <BarChart3 className="h-3.5 w-3.5" />
          <span className="hidden lg:inline">Perf</span>
        </button>
        <button
          onClick={() => onViewChange("modellab")}
          className={cn(
            "flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-caption font-medium transition-colors duration-150 sm:px-2.5",
            view === "modellab" ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
          )}
        >
          <Brain className="h-3.5 w-3.5" />
          <span className="hidden lg:inline">Lab</span>
        </button>
        <button
          onClick={() => onViewChange("risk")}
          className={cn(
            "flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-caption font-medium transition-colors duration-150 sm:px-2.5",
            view === "risk" ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
          )}
        >
          <Shield className="h-3.5 w-3.5" />
          <span className="hidden lg:inline">Risk</span>
        </button>
      </div>

      <button
        type="button"
        onClick={() => void enableBrowserNotifications()}
        disabled={notificationPermission === "granted" || notificationPermission === "unsupported"}
        title={
          notificationPermission === "granted"
            ? "Browser notifications enabled"
            : notificationPermission === "denied"
              ? "Notifications blocked by browser; enable them in site settings"
              : notificationPermission === "unsupported"
                ? "Browser notifications are unsupported"
                : "Enable browser alerts for entry, take-profit, and stop-loss events"
        }
        className={cn(
          "flex min-h-8 items-center gap-1 rounded-lg border px-2 py-1 text-caption",
          notificationPermission === "granted"
            ? "border-tv-green text-tv-green"
            : notificationPermission === "denied" || notificationPermission === "unsupported"
              ? "border-tv-border text-tv-dim"
              : "border-tv-amber text-tv-amber hover:bg-tv-panel-2"
        )}
      >
        <BellRing className="h-3.5 w-3.5" />
        <span className="hidden xl:inline">
          {notificationPermission === "granted"
            ? "Browser alerts on"
            : notificationPermission === "denied"
              ? "Alerts blocked"
              : notificationPermission === "unsupported"
                ? "No browser alerts"
                : "Enable alerts"}
        </span>
      </button>

      <div className="flex items-center gap-1.5 text-caption text-tv-muted">
        <span className="live-dot h-1.5 w-1.5 rounded-full bg-tv-green" />
        <span className="hidden sm:inline">LIVE</span>
        <span className="hidden text-tv-dim lg:inline">· replay engine</span>
      </div>

      <div className="flex-1" />

      {stats && (
        <div className="tv-mono hidden items-center gap-2 text-caption lg:flex">
          <span className="text-tv-muted">
            W/L <span className="text-tv-green">{stats.wins}</span>/
            <span className="text-tv-red">{stats.losses}</span>
          </span>
          <span className="text-tv-border">|</span>
          <span>
            WR <span className="text-tv-text">{formatWinRate(stats.win_rate)}</span>
          </span>
          {stats.expectancy != null && (
            <>
              <span className="text-tv-border">|</span>
              <span>
                E[R]{" "}
                <span className={stats.expectancy >= 0 ? "text-tv-green" : "text-tv-red"}>
                  {Number(stats.expectancy).toFixed(2)}
                </span>
              </span>
            </>
          )}
        </div>
      )}

      <div
        className={cn(
          "hidden items-center gap-1.5 rounded-lg border border-tv-border px-2 py-1 text-caption sm:flex",
          healthColor
        )}
        title={ml?.message || "ML model status"}
      >
        {mlBusy ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Brain className="h-3.5 w-3.5" />
        )}
        <span className="capitalize">{mlLabel}</span>
        {ml?.n_samples != null && <span className="tv-mono text-tv-dim">n={ml.n_samples}</span>}
        {ml?.paused && <span className="text-tv-amber">paused</span>}
      </div>

      <div className="flex rounded-lg border border-tv-border bg-tv-panel-2 p-0.5 md:hidden">
        <button
          onClick={() => {
            const order: TvTheme[] = ["dark", "black", "light"];
            const i = order.indexOf(theme);
            setTheme(order[(i + 1) % order.length]);
          }}
          className="px-2 py-0.5 text-micro font-medium uppercase tracking-wide text-tv-text"
          title="Cycle theme"
        >
          {theme}
        </button>
      </div>

      <div className="hidden rounded-lg border border-tv-border bg-tv-panel-2 p-0.5 md:flex">
        {THEMES.map((t) => (
          <button
            key={t.id}
            onClick={() => setTheme(t.id)}
            title={`TradingView ${t.label}${t.id === "black" ? " (Premium)" : ""}`}
            className={cn(
              "rounded-lg px-2 py-0.5 text-micro font-medium uppercase tracking-wide transition-colors duration-150",
              theme === t.id ? "bg-tv-blue text-white" : "text-tv-muted hover:text-tv-text"
            )}
          >
            {t.label}
          </button>
        ))}
      </div>

      <button
        onClick={onToggleKill}
        disabled={killBusy}
        className={cn(
          "flex min-h-8 items-center gap-1.5 rounded-lg border px-2 py-1.5 text-caption font-medium transition-colors duration-150 sm:px-2.5",
          killEnabled
            ? "border-tv-red bg-[color-mix(in_oklab,var(--tv-red)_15%,transparent)] text-tv-red"
            : "border-tv-green bg-[color-mix(in_oklab,var(--tv-green)_12%,transparent)] text-tv-green"
        )}
      >
        {killEnabled ? (
          <>
            <ShieldAlert className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">KILL ON</span>
          </>
        ) : (
          <>
            <ShieldCheck className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">ARMED</span>
          </>
        )}
      </button>

      {/* Next closed candle countdown — prefer scanning after close */}
      <div
        className="hidden items-center gap-1 rounded-lg border border-tv-border px-2 py-1 text-micro text-tv-muted sm:flex"
        title={`Next ${timeframe} candle close (UTC). Scan after close for stable labels.`}
      >
        <Clock className="h-3 w-3" />
        <span className="tv-mono tabular-nums">
          {timeframe} close {countdownLabel}
        </span>
      </div>

      <button
        onClick={onScan}
        disabled={busy}
        title={
          autoScanning
            ? "Auto-scan in progress"
            : `Run engine scan on closed candles (next ${timeframe} close in ${countdownLabel})`
        }
        className={cn(
          "flex min-h-8 items-center gap-1.5 rounded-lg bg-tv-blue px-3 py-1.5 text-xs font-semibold text-white transition-colors duration-150 hover:bg-tv-blue-dim disabled:cursor-not-allowed disabled:opacity-60"
        )}
      >
        <RefreshCw className={cn("h-3.5 w-3.5", busy && "animate-spin")} />
        <span className="hidden sm:inline">{scanLabel}</span>
      </button>
    </header>
  );
}
