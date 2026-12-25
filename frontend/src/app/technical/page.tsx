"use client";

import { useState } from "react";
import { Crosshair } from "lucide-react";
import { useFibonacci, useVolumeProfile, useIchimoku, usePivots, useGapFill } from "@/hooks/use-advanced";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/error-state";
import { cn } from "@/lib/utils";

type Tool = "fibonacci" | "volume_profile" | "ichimoku" | "pivots" | "gap_fill";

export default function TechnicalPage() {
  const [symbol, setSymbol] = useState("");
  const [active, setActive] = useState("");
  const [tool, setTool] = useState<Tool>("fibonacci");

  const fib = useFibonacci(tool === "fibonacci" ? active : "");
  const vp = useVolumeProfile(tool === "volume_profile" ? active : "");
  const ich = useIchimoku(tool === "ichimoku" ? active : "");
  const piv = usePivots(tool === "pivots" ? active : "");
  const gf = useGapFill(tool === "gap_fill" ? active : "");

  const tools: { key: Tool; label: string }[] = [
    { key: "fibonacci", label: "Fibonacci" }, { key: "volume_profile", label: "Volume Profile" },
    { key: "ichimoku", label: "Ichimoku" }, { key: "pivots", label: "Pivots" }, { key: "gap_fill", label: "Gap Fill" },
  ];

  const isLoading = fib.isLoading || vp.isLoading || ich.isLoading || piv.isLoading || gf.isLoading;
  // the open tool's request and name, for the two cases that used to show nothing at all
  const current = { fibonacci: fib, volume_profile: vp, ichimoku: ich, pivots: piv, gap_fill: gf }[tool];
  const toolLabel = tools.find((t) => t.key === tool)?.label ?? "";

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <Crosshair className="h-5 w-5 text-cyan-400" />
        <h1 className="text-lg font-bold">Technical Analysis</h1>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <Input value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} onKeyDown={(e) => e.key === "Enter" && setActive(symbol)} placeholder="Symbol" className="h-8 w-28 bg-zinc-900" />
        <Button size="sm" onClick={() => setActive(symbol)} disabled={!symbol || isLoading}>Analyze</Button>
        <div className="flex gap-1">{tools.map((t) => (
          <Button key={t.key} size="sm" variant={tool === t.key ? "default" : "outline"} className="text-xs h-7" onClick={() => setTool(t.key)}>{t.label}</Button>
        ))}</div>
      </div>

      {isLoading && <Skeleton className="h-40 w-full bg-zinc-800" />}

      {/* A failed request, and an answer that is an error (an unknown symbol, too little history) */}
      {active && !isLoading && current.error && !current.data && (
        <ErrorState
          message={`${toolLabel} for ${active} could not be loaded: ${(current.error as Error).message}`}
          onRetry={() => current.refetch()}
        />
      )}
      {/* a refresh that failed with an earlier answer still shown: one line, not the red box over the data */}
      {active && !isLoading && current.error && current.data && (
        <p className="text-xs text-amber-400">
          Not refreshed: {(current.error as Error).message}. Showing the last answer.
        </p>
      )}
      {/* a request that has not started (the browser is offline) drew nothing under the buttons */}
      {active && !isLoading && !current.error && !current.data && current.isPaused && (
        <div className="rounded-lg border border-zinc-800 p-6 text-center text-sm text-zinc-400">
          Waiting for a network connection to load {toolLabel.toLowerCase()} for {active}.
        </div>
      )}
      {tool !== "ichimoku" && active && !isLoading && current.data && !!current.data.error && (
        <div className="rounded-lg border border-zinc-800 p-6 text-center text-sm text-zinc-400">
          {/* the server's words as they are (lower-cased, an exception's text was unreadable), with one full stop */}
          No {toolLabel.toLowerCase()} for {active}: {String(current.data.error).replace(/[.\s]+$/, "")}.
        </div>
      )}

      {/* Fibonacci */}
      {tool === "fibonacci" && fib.data && !fib.data.error && (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
          <div className="flex items-center gap-3">
            <span className="text-sm font-bold text-cyan-400">{active}</span>
            <span className={cn("text-xs", String(fib.data.trend) === "uptrend" ? "text-emerald-400" : "text-red-400")}>{String(fib.data.trend).toUpperCase()}</span>
            <span className="text-xs text-zinc-500">Current: ${String(fib.data.current)}</span>
          </div>
          <div className="grid grid-cols-4 gap-2 sm:grid-cols-7">
            {Object.entries(fib.data.levels as Record<string, number>).map(([level, price]) => (
              <div key={level} className={cn("rounded border border-zinc-700 p-2 text-center", Math.abs(Number(fib.data!.current) - price) < price * 0.01 ? "border-cyan-400 bg-cyan-900/20" : "")}>
                <p className="text-xs text-zinc-500">{level}</p>
                <p className="font-mono text-sm text-zinc-300">${price}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Volume Profile */}
      {tool === "volume_profile" && vp.data && !vp.data.error && (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
          <div className="flex items-center gap-4 text-xs">
            {/* no volume in the window: the server names no row, and "POC: $0" is not a price */}
            <span className="text-zinc-500">POC: <span className="text-amber-400 font-mono">{vp.data.poc_index === null ? "none (no volume traded)" : `$${String(vp.data.poc)}`}</span></span>
            <span className="text-zinc-500">VA High: <span className="text-zinc-300 font-mono">${String(vp.data.value_area_high)}</span></span>
            <span className="text-zinc-500">VA Low: <span className="text-zinc-300 font-mono">${String(vp.data.value_area_low)}</span></span>
          </div>
          <div className="space-y-0.5">{((vp.data.profile as { price_mid: number; volume: number }[]) || []).map((p, i) => {
            const maxVol = Math.max(...((vp.data!.profile as { volume: number }[]) || []).map((x) => x.volume));
            const width = maxVol > 0 ? (p.volume / maxVol) * 100 : 0;
            // the row the server names; from an older server, the row at that price.
            // (It was every row within $1: for a $12 stock, 9 rows of 20.)
            const pocIndex = vp.data!.poc_index;
            const isPoc = typeof pocIndex === "number" ? i === pocIndex : p.price_mid === Number(vp.data!.poc);
            return (
              <div key={i} className="flex items-center gap-2 text-[10px]">
                <span className="w-14 text-right font-mono text-zinc-500">${p.price_mid.toFixed(2)}</span>
                <div className="flex-1 h-3 rounded-sm bg-zinc-800"><div className={cn("h-full rounded-sm", isPoc ? "bg-amber-400" : "bg-cyan-400/40")} style={{ width: `${width}%` }} /></div>
              </div>
            );
          })}</div>
        </div>
      )}

      {/* Ichimoku */}
      {tool === "ichimoku" && ich.data && !!ich.data.error && (
        // an error answer (too little history for the cloud) used to show nothing at all
        <div className="rounded-lg border border-zinc-800 p-6 text-center text-sm text-zinc-400">
          No Ichimoku cloud for {active}: {String(ich.data.error).toLowerCase()} (it needs about four months of daily bars).
        </div>
      )}
      {tool === "ichimoku" && ich.data && !ich.data.error && (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4">
          <div className="flex items-center gap-3 mb-3">
            <span className="text-sm font-bold text-cyan-400">{active}</span>
            <span className={cn("text-xs font-medium", ich.data.signal === "bullish" ? "text-emerald-400" : ich.data.signal === "bearish" ? "text-red-400" : "text-amber-400")}>{String(ich.data.signal).toUpperCase()}</span>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 text-xs">
            <div><span className="text-zinc-500">Tenkan: </span><span className="font-mono text-zinc-300">${String(ich.data.tenkan)}</span></div>
            <div><span className="text-zinc-500">Kijun: </span><span className="font-mono text-zinc-300">${String(ich.data.kijun)}</span></div>
            <div><span className="text-zinc-500">Cloud Top: </span><span className="font-mono text-emerald-400">${String(ich.data.cloud_top)}</span></div>
            <div><span className="text-zinc-500">Cloud Bottom: </span><span className="font-mono text-red-400">${String(ich.data.cloud_bottom)}</span></div>
            <div><span className="text-zinc-500">TK Cross: </span><span className={cn("font-mono", ich.data.tk_cross === "bullish" ? "text-emerald-400" : "text-red-400")}>{String(ich.data.tk_cross)}</span></div>
            <div><span className="text-zinc-500">Price: </span><span className="font-mono text-zinc-200">${String(ich.data.current)}</span></div>
          </div>
        </div>
      )}

      {/* Pivots */}
      {tool === "pivots" && piv.data && !piv.data.error && (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4">
          <div className="grid grid-cols-4 gap-2 sm:grid-cols-7 text-center">
            {["s3", "s2", "s1", "pivot", "r1", "r2", "r3"].map((key) => (
              <div key={key} className={cn("rounded border p-2", key === "pivot" ? "border-cyan-400 bg-cyan-900/20" : key.startsWith("r") ? "border-emerald-800/30" : "border-red-800/30")}>
                <p className="text-[10px] text-zinc-500 uppercase">{key}</p>
                <p className="font-mono text-sm text-zinc-300">${String((piv.data as Record<string, unknown>)[key])}</p>
              </div>
            ))}
          </div>
          <p className="mt-2 text-xs text-zinc-500 text-center">Current: ${String(piv.data.current_price)} ({String(piv.data.position)})</p>
          {typeof piv.data.based_on === "string" && (
            <p className="mt-1 text-[11px] text-zinc-600 text-center">From the high, low and close of the last completed session, {piv.data.based_on}.</p>
          )}
        </div>
      )}

      {/* Gap Fill */}
      {tool === "gap_fill" && gf.data && !gf.data.error && Number(gf.data.total_gaps) === 0 && (
        // (it drew "0%", "undefined%", "undefined%" and "0")
        <div className="rounded-lg border border-zinc-800 p-6 text-center text-sm text-zinc-400">
          {active} has had no gap of 1% or more at the open in the last 200 days, so there is no fill rate to show.
        </div>
      )}
      {tool === "gap_fill" && gf.data && !gf.data.error && Number(gf.data.total_gaps) > 0 && (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 text-center">
            <div><p className="text-2xl font-bold text-cyan-400">{String(gf.data.fill_rate)}%</p><p className="text-xs text-zinc-500">Overall Fill Rate</p></div>
            {/* a rate with no gaps behind it is "none", not 0% (a server from before the counts sends none: the rate is shown) */}
            <div><p className="text-2xl font-bold text-emerald-400">{gf.data.up_gaps === 0 ? "none" : `${String(gf.data.up_gap_fill_rate ?? 0)}%`}</p><p className="text-xs text-zinc-500">Up Gap Fill{typeof gf.data.up_gaps === "number" ? ` (${gf.data.up_gaps})` : ""}</p></div>
            <div><p className="text-2xl font-bold text-red-400">{gf.data.down_gaps === 0 ? "none" : `${String(gf.data.down_gap_fill_rate ?? 0)}%`}</p><p className="text-xs text-zinc-500">Down Gap Fill{typeof gf.data.down_gaps === "number" ? ` (${gf.data.down_gaps})` : ""}</p></div>
            <div><p className="text-2xl font-bold text-zinc-300">{String(gf.data.total_gaps)}</p><p className="text-xs text-zinc-500">Total Gaps</p></div>
          </div>
        </div>
      )}

      {!active && !isLoading && <div className="rounded-lg border border-zinc-800 p-12 text-center text-zinc-500">Enter a symbol and select a tool to analyze.</div>}
    </div>
  );
}
