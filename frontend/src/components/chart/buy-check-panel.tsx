"use client";

import { useBuyCheck, type BuyCheck } from "@/hooks/use-buy-check";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

const VERDICT: Record<BuyCheck["verdict"], { label: string; className: string }> = {
  buy: { label: "BUY", className: "border-emerald-700 bg-emerald-950/60 text-emerald-300" },
  wait: { label: "WAIT", className: "border-zinc-700 bg-zinc-900 text-zinc-300" },
  avoid: { label: "AVOID", className: "border-red-800 bg-red-950/60 text-red-300" },
};

function money(v: number | null | undefined): string {
  return typeof v === "number" && Number.isFinite(v) ? `$${v.toFixed(2)}` : "--";
}

// New York time, like the chart's bars (bars_to), whatever the browser's zone.
function clock(iso?: string): string {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString("en-US", {
    hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "America/New_York",
  });
}

export function BuyCheckPanel({ symbol }: { symbol: string }) {
  const { data, isLoading, isError, refetch, isFetching } = useBuyCheck(symbol);
  const v = data ? VERDICT[data.verdict] ?? VERDICT.wait : null;

  return (
    <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/30 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-300">Buy now?</h2>
        <Button variant="outline" size="sm" className="h-7 text-xs" onClick={() => refetch()} disabled={isFetching}>
          {isFetching ? "Checking..." : "Check again"}
        </Button>
      </div>

      {isLoading ? (
        <Skeleton className="h-20 w-full" />
      ) : !data ? (
        <p className="text-xs text-zinc-500">The check could not be run right now.</p>
      ) : !data.ok ? (
        <p className="text-xs text-zinc-500">{data.reasons[0] ?? "No answer for this symbol."}</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <span className={cn("rounded border px-3 py-1 font-mono text-sm font-bold", v?.className)}>
              {v?.label}
            </span>
            <span className="text-sm text-zinc-200">{data.reasons[0]}</span>
          </div>

          {data.plan && (
            <div className="grid grid-cols-3 gap-2 text-xs">
              <div>
                <div className="text-zinc-500">
                  {data.live_price != null ? "Entry (live)" : "Entry (chart, about 15 min old)"}
                </div>
                <div className="font-mono text-zinc-200">{money(data.plan.entry)}</div>
              </div>
              <div>
                <div className="text-zinc-500">Stop</div>
                <div className="font-mono text-red-300">{money(data.plan.stop)}</div>
              </div>
              <div>
                {/* a V-reversal has no target: it is held to the close */}
                <div className="text-zinc-500">{data.plan.target != null ? "Target (2R)" : "Exit"}</div>
                <div className="font-mono text-emerald-300">
                  {data.plan.target != null ? money(data.plan.target) : "by the close"}
                </div>
              </div>
            </div>
          )}

          {data.reasons.length > 1 && (
            <ul className="list-disc space-y-0.5 pl-4 text-xs text-zinc-400">
              {data.reasons.slice(1).map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          )}

          {data.track_record && data.track_record.length > 0 && (
            <div className="space-y-0.5 text-xs text-zinc-500">
              <div className="text-zinc-400">Track record</div>
              {data.track_record.map((t) => (
                <div key={t}>{t}</div>
              ))}
            </div>
          )}

          <p className="text-[11px] text-zinc-600">
            {isError ? "The last check again failed; this is the previous answer. " : ""}
            Checked {clock(data.checked_at)} ET
            {data.bars_to ? `, chart bars to ${data.bars_to} ET` : ""}
            {data.price != null
              ? `, ${data.price_source === "live" ? "live price" : data.price_source === "chart" ? "chart price" : "daily price"} ${money(data.price)}`
              : ""}
            . {data.note}
          </p>
        </>
      )}
    </div>
  );
}
