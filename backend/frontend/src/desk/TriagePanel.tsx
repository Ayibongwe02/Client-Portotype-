import type { ReactNode } from "react";
import { AlertCircle, Eye, Loader2, Radio } from "lucide-react";
import type { Signal } from "./types";
import { cn, confidenceLabel, displayPair, formatPrice, patternPretty } from "./utils";

interface Props {
  actNow: Signal[];
  watch: Signal[];
  monitored?: Signal[];
  selectedId?: number;
  onSelect: (s: Signal) => void;
  loading?: boolean;
}

export default function TriagePanel({
  actNow,
  watch,
  monitored,
  selectedId,
  onSelect,
  loading,
}: Props) {
  const openMonitored =
    monitored && monitored.length > 0
      ? monitored.filter((s) => !s.outcome || s.outcome === "pending")
      : [...actNow, ...watch].filter((s) => s.fired && (!s.outcome || s.outcome === "pending"));

  const high = openMonitored
    .filter((s) => Math.abs(s.final_score) >= 70 || s.verdict === "ACT_NOW")
    .sort((a, b) => Math.abs(b.final_score) - Math.abs(a.final_score));
  const rest = openMonitored
    .filter((s) => !high.some((h) => h.id === s.id))
    .sort((a, b) => Math.abs(b.final_score) - Math.abs(a.final_score));

  return (
    <div className="flex h-full min-h-0 flex-col bg-tv-panel">
      <div className="flex items-center justify-between border-b border-tv-border px-3 py-2">
        <div className="flex items-center gap-1.5">
          <Radio className="h-3.5 w-3.5 text-tv-green" />
          <div className="text-caption font-semibold uppercase tracking-wider text-tv-muted">
            Fired & Monitored
          </div>
        </div>
        {loading ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-tv-muted" />
        ) : (
          <span className="text-micro text-tv-dim">{openMonitored.length}</span>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <SectionHeader
          icon={<AlertCircle className="h-3.5 w-3.5 text-tv-red" />}
          title="Act Now / High"
          count={high.length}
          color="var(--tv-red)"
        />
        {high.length === 0 ? (
          <EmptyRow text={loading ? "Loading monitors…" : "No high-conviction open trades"} />
        ) : (
          high.map((s) => (
            <SignalRow key={s.id} s={s} selected={selectedId === s.id} onSelect={onSelect} />
          ))
        )}
        <SectionHeader
          icon={<Eye className="h-3.5 w-3.5 text-tv-amber" />}
          title="Monitored"
          count={rest.length}
          color="var(--tv-amber)"
        />
        {rest.length === 0 ? (
          <EmptyRow text="No other monitored trades" />
        ) : (
          rest.map((s) => (
            <SignalRow key={s.id} s={s} selected={selectedId === s.id} onSelect={onSelect} />
          ))
        )}
      </div>
      <div className="border-t border-tv-border px-3 py-2 text-micro text-tv-dim">
        Open trades the Live Monitor is tracking. Same set appears on the Monitor page.
      </div>
    </div>
  );
}

function SectionHeader({
  icon,
  title,
  count,
  color,
}: {
  icon: ReactNode;
  title: string;
  count: number;
  color: string;
}) {
  return (
    <div className="sticky top-0 z-10 flex items-center gap-2 border-b border-tv-border bg-tv-panel-2 px-3 py-1.5">
      {icon}
      <span className="text-caption font-semibold" style={{ color }}>
        {title}
      </span>
      <span className="tv-mono ml-auto text-micro text-tv-dim">{count}</span>
    </div>
  );
}

function EmptyRow({ text }: { text: string }) {
  return <div className="px-3 py-4 text-center text-xs text-tv-dim">{text}</div>;
}

function SignalRow({
  s,
  selected,
  onSelect,
}: {
  s: Signal;
  selected: boolean;
  onSelect: (s: Signal) => void;
}) {
  const isBuy = s.direction > 0;
  const p = s.live_prob_win ?? s.ml_prob_win ?? s.live_status?.prob_win ?? null;
  const verdict = s.verdict ?? s.live_status?.verdict;
  return (
    <button
      onClick={() => onSelect(s)}
      className={cn(
        "w-full border-b border-tv-border px-3 py-2 text-left transition-colors",
        selected ? "bg-[color-mix(in_oklab,var(--tv-blue)_14%,transparent)]" : "hover:bg-tv-hover"
      )}
    >
      <div className="flex items-center gap-2">
        <span
          className={cn(
            "inline-flex h-5 min-w-[2.25rem] items-center justify-center rounded px-1 text-micro font-semibold",
            isBuy
              ? "bg-[color-mix(in_oklab,var(--tv-green)_22%,transparent)] text-tv-green"
              : "bg-[color-mix(in_oklab,var(--tv-red)_22%,transparent)] text-tv-red"
          )}
        >
          {isBuy ? "LONG" : "SHORT"}
        </span>
        <span className="truncate text-desk font-semibold">{displayPair(s.pair)}</span>
        <span className="text-micro text-tv-muted">{s.timeframe}</span>
        {verdict && <span className="ml-auto truncate text-micro font-medium text-tv-amber">{verdict}</span>}
      </div>
      <div className="mt-1 flex items-center gap-2 text-micro text-tv-muted">
        <span className="tv-mono">{confidenceLabel(s.final_score)}</span>
        <span>·</span>
        <span className="truncate">{patternPretty(s.pattern)}</span>
        <span className="ml-auto tv-mono">
          {p != null ? `${(p * 100).toFixed(0)}%` : formatPrice(s.entry, s.pair)}
        </span>
      </div>
    </button>
  );
}
