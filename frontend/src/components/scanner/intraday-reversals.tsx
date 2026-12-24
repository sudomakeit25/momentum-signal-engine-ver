"use client";

import Link from "next/link";
import { Activity } from "lucide-react";
import { useIntradayPatterns, IntradayPattern } from "@/hooks/use-intraday-patterns";
import { actionHint, actionLabel, entryPrice, planLabel, recoveryLabel } from "@/lib/intraday-labels";

// The loop writes a batch every 5 minutes in market hours and nothing at any
// other time, and the stored batch has no expiry. Three missed batches means
// the loop is not running: what is stored is the last session's.
const NOT_LIVE_AFTER_MS = 15 * 60_000;

export function newestDetection(patterns: IntradayPattern[]): number | null {
  const times = patterns.map((p) => Date.parse(p.detected_at)).filter((t) => Number.isFinite(t));
  return times.length ? Math.max(...times) : null;
}

export function isLive(newest: number | null, now: number): boolean {
  return newest !== null && now - newest <= NOT_LIVE_AFTER_MS;
}

function whenLabel(t: number): string {
  return `${new Date(t).toLocaleString("en-US", {
    timeZone: "America/New_York", weekday: "short", hour: "numeric", minute: "2-digit",
  })} ET`;
}

export function IntradayReversalsWidget() {
  // "Now" without reading the clock while rendering: the time of the last
  // fetch, which runs every minute. A failed fetch counts too, or a batch
  // kept through an outage would read live for as long as the tab stayed open.
  const { data, isLoading, dataUpdatedAt, errorUpdatedAt } = useIntradayPatterns();
  const patterns = data?.patterns ?? [];

  if (isLoading) return null;
  if (!patterns.length) return null;
  const newest = newestDetection(patterns);
  const live = isLive(newest, Math.max(dataUpdatedAt, errorUpdatedAt));

  return (
    <div className="rounded-lg border border-zinc-800 bg-zinc-900/50">
      <div className="flex items-center justify-between border-b border-zinc-800 px-4 py-2">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-cyan-400" />
          <h3 className="text-sm font-semibold text-zinc-100">
            Intraday Reversals
          </h3>
          <span className="rounded-full bg-zinc-800 px-2 py-0.5 text-[10px] uppercase tracking-wide text-zinc-400">
            {patterns.length}
          </span>
        </div>
        {live ? (
          <span className="text-[10px] text-zinc-500">
            5-min bars · prices 15 min behind{newest !== null ? ` · as of ${whenLabel(newest)}` : ""}
          </span>
        ) : (
          // Saturday morning this listed Friday's last batch, with BUY and SELL tags, under "refreshed live"
          <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-400">
            Not live: from the last session{newest !== null ? ` (${whenLabel(newest)})` : ""}
          </span>
        )}
      </div>
      <div className="divide-y divide-zinc-800">
        {patterns.slice(0, 8).map((p, i) => (
          <PatternRow key={`${p.symbol}-${p.pattern_type}-${i}`} p={p} />
        ))}
      </div>
    </div>
  );
}

function PatternRow({ p }: { p: IntradayPattern }) {
  const action = actionLabel(p);
  const isBuy = action === "BUY";
  const actionColor = isBuy ? "text-emerald-400" : "text-red-400";
  return (
    <Link
      href={`/instrument/${encodeURIComponent(p.symbol)}`}
      className="flex items-center justify-between px-4 py-2 transition hover:bg-zinc-800/40"
    >
      <div className="flex items-center gap-3">
        <span className={`font-mono text-sm font-bold ${actionColor}`}>
          {patternGlyph(p.pattern_type)}
        </span>
        <div>
          <div className="font-mono text-sm font-bold text-zinc-100">
            {p.symbol}
          </div>
          <div className="flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-zinc-500">
            {patternLabel(p.pattern_type)}
            <span
              title={actionHint(action)}
              className={`rounded px-1 font-bold ${isBuy ? "bg-emerald-500/15 text-emerald-400" : "bg-red-500/15 text-red-400"}`}
            >
              {action}
            </span>
          </div>
        </div>
      </div>
      <div className="flex items-center gap-4">
        <div className="text-right">
          <div className="font-mono text-xs text-zinc-300">
            ${entryPrice(p).toFixed(2)}
          </div>
          <div className="font-mono text-[10px] text-zinc-500">
            {planLabel(p) || `ext $${p.extreme_price.toFixed(2)}`}
          </div>
        </div>
        <div className="text-right">
          <div className={`font-mono text-xs ${p.move_pct >= 0 ? "text-emerald-400" : "text-red-400"}`}>
            {p.move_pct >= 0 ? "+" : ""}
            {p.move_pct.toFixed(1)}%
          </div>
          <div className="font-mono text-[10px] text-zinc-500">
            {recoveryLabel(p)}
          </div>
        </div>
      </div>
    </Link>
  );
}

function patternGlyph(t: string): string {
  switch (t) {
    case "v_reversal":
      return "V↑";
    case "inverted_v":
      return "Λ↓";
    case "breakdown":
      return "↓↓";
    case "breakout":
      return "↑↑";
    case "gap_recovery":
      return "G↑";
    default:
      return "•";
  }
}

function patternLabel(t: string): string {
  switch (t) {
    case "v_reversal":
      return "V-reversal";
    case "inverted_v":
      return "Inverted V";
    case "breakdown":
      return "Breakdown";
    case "breakout":
      return "Breakout";
    case "gap_recovery":
      return "Gap recovery";
    default:
      return t;
  }
}
