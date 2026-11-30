"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";

// The chop score (src/scanner/chop.py): 100 x (1 - efficiency) over the last
// 60 minutes of 5-minute bars; Choppy at 85 or more. In a replay of 13,332
// breakouts, those on tapes this choppy failed within 30 minutes 71% of the
// time, against 61% for the rest.
const WHY =
  "Over the last hour price went back and forth with little net progress. " +
  "In a replay of recent sessions, breakouts on tapes this choppy failed within " +
  "30 minutes 71% of the time, against 61% otherwise. Alerts and paper trades skip it.";

export function ChopBadge({ score, choppy, className }: { score?: number | null; choppy?: boolean | null; className?: string }) {
  if (!choppy) return null;
  return (
    <span
      title={`Chop score ${score ?? "?"}. ${WHY}`}
      className={cn(
        "inline-flex items-center rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300",
        className,
      )}
    >
      Choppy
    </span>
  );
}

export interface ChopReading {
  score: number | null;
  choppy: boolean;
  efficiency: number | null;
  vwap_crosses: number | null;
  spike: number | null;
  as_of: string;
  bars: number;
}

export function useChop(symbol: string) {
  return useQuery({
    queryKey: ["chop", symbol],
    queryFn: () => apiFetch<{ symbol: string; reading: ChopReading | null; note: string | null }>(
      `/chop/${encodeURIComponent(symbol)}`),
    enabled: !!symbol,
    staleTime: 60 * 1000,
    refetchInterval: 5 * 60 * 1000,
  });
}

// One line on the chart page: how orderly the stock's last hour has been.
export function ChopLine({ symbol }: { symbol: string }) {
  const { data } = useChop(symbol);
  const r = data?.reading;
  if (!r || r.score == null) return null;
  const parts = [
    r.efficiency != null ? `${Math.round(r.efficiency * 100)}% net progress for the distance travelled` : null,
    r.vwap_crosses != null ? `${r.vwap_crosses} VWAP ${r.vwap_crosses === 1 ? "cross" : "crosses"}` : null,
    r.spike != null ? `largest bar ${r.spike.toFixed(1)}x the median` : null,
  ].filter(Boolean);
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-500">
      <span className="text-zinc-400">Tape, last {r.bars * 5} minutes:</span>
      {r.choppy ? (
        <ChopBadge score={r.score} choppy />
      ) : (
        <span className="rounded border border-zinc-700 px-1.5 py-0.5 text-[10px] text-zinc-300">Orderly</span>
      )}
      <span title={WHY}>chop score {r.score}/100</span>
      {parts.length > 0 && <span>· {parts.join(" · ")}</span>}
    </div>
  );
}
