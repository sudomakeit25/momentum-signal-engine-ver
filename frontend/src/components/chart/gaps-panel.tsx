"use client";

import { useGapStats, type GapSide } from "@/hooks/use-gap-stats";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

function share(k: number, n: number): string {
  return n ? `${k} (${Math.round((k / n) * 100)}%)` : "--";
}

function gap(v: number | null): string {
  return v == null ? "--" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}

function Side({ label, s, up }: { label: string; s: GapSide; up: boolean }) {
  return (
    <div className="space-y-0.5 text-xs">
      <div className={cn("font-medium", up ? "text-emerald-400" : "text-red-400")}>
        {label}: {s.n} {s.n ? `(avg ${gap(s.avg_gap)})` : ""}
      </div>
      {s.n > 0 && (
        <div className="text-zinc-400">
          kept going {share(s.held, s.n)} · closed {up ? "above" : "below"} the prior close {share(s.kept, s.n)} ·
          filled {share(s.filled, s.n)}
        </div>
      )}
    </div>
  );
}

export function GapsPanel({ symbol }: { symbol: string }) {
  const { data, isLoading } = useGapStats(symbol);

  return (
    <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/30 p-4">
      <h2 className="text-sm font-semibold text-zinc-300">Gaps: opening above or below the prior close</h2>

      {isLoading ? (
        <Skeleton className="h-24 w-full" />
      ) : !data || !data.ok ? (
        <p className="text-xs text-zinc-500">{data?.note ?? "Gap statistics could not be loaded right now."}</p>
      ) : (
        <>
          {data.today && (
            <div className="text-sm text-zinc-200">
              Today opened{" "}
              <span className={cn("font-mono", data.today.gap > 0 ? "text-emerald-400" : data.today.gap < 0 ? "text-red-400" : "")}>
                {gap(data.today.gap)}
              </span>{" "}
              (${data.today.open.toFixed(2)} vs ${data.today.prev_close.toFixed(2)})
              {data.today.smaller_than != null && data.today.of > 0
                ? `, bigger than ${data.today.smaller_than} of the last ${data.today.of} gap ${data.today.gap > 0 ? "ups" : "downs"}.`
                : "."}
            </div>
          )}
          <div className="space-y-3">
            {(data.windows ?? []).map((w) => (
              <div key={w.sessions} className="space-y-1 rounded border border-zinc-800 bg-zinc-900/60 p-2">
                <div className="text-xs text-zinc-300">
                  Last {w.sessions} sessions{w.from && w.to ? ` (${w.from} to ${w.to})` : ""}: opened higher{" "}
                  {share(w.up.n, w.sessions)}, lower {share(w.down.n, w.sessions)}
                  {w.level ? `, level ${w.level}` : ""}
                </div>
                <Side label="Gap ups" s={w.up} up />
                <Side label="Gap downs" s={w.down} up={false} />
              </div>
            ))}
          </div>
          <p className="text-[11px] text-zinc-600">
            Kept going: closed beyond its open. Closed above/below the prior close: kept part of the gap. Filled:
            traded back to the prior close during the day. {data.note}
          </p>
        </>
      )}
    </div>
  );
}
