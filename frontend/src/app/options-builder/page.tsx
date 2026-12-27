"use client";

import { useState } from "react";
import { Wrench } from "lucide-react";
import { optionsInputsFit, useOptionsStrategies, useOptionsStrategy } from "@/hooks/use-trading";
import { CondorOrStrangle } from "@/components/market/condor-or-strangle";
import { DefendCondor } from "@/components/market/defend-condor";
import { money, PayoffChart, stockPrice } from "@/components/market/payoff-chart";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/error-state";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { isTyped, NOTHING_TYPED, typedFrom } from "@/lib/condor";
import { cn } from "@/lib/utils";

export default function OptionsBuilderPage() {
  const [asked, setAsked] = useState({ price: "", days: "45", volatility: "40" }); // for a strategy to build
  const [selectedStrategy, setSelectedStrategy] = useState("");
  const [fund, setFund] = useState(false); // on a broad index
  const [defending, setDefending] = useState(false); // a condor that was sold, instead of building a strategy
  const [sold, setSold] = useState(NOTHING_TYPED); // with a price, days and a volatility of its own: none counts that was not typed for it
  const { price, days, volatility } = defending ? sold : asked;
  const typeIn = (box: Partial<typeof asked>) => (defending ? setSold({ ...sold, ...box }) : setAsked({ ...asked, ...box }));
  const { data: strategies } = useOptionsStrategies();
  const strategy = defending ? "" : selectedStrategy;
  const { data, isLoading, isError, refetch } = useOptionsStrategy(strategy, Number(price), Number(days), Number(volatility));
  const result = data?.days ? data : undefined; // a server that does not say the days yet still invents its premiums

  const legs = result?.legs ?? [];
  const breakevens = result?.breakevens ?? [];
  const isCondor = result?.strategy === "Iron Condor";
  const fits = optionsInputsFit(Number(price), Number(days), Number(volatility));

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <Wrench className="h-5 w-5 text-cyan-400" />
        <h1 className="text-lg font-bold">Options Strategy Builder</h1>
      </div>

      <div className="flex gap-1.5">
        {[{ name: "Build a strategy", on: false }, { name: "Defend an iron condor", on: true }].map(({ name, on }) => (
          <Button key={name} size="sm" variant={defending === on ? "default" : "outline"} aria-pressed={defending === on} onClick={() => setDefending(on)}>{name}</Button>
        ))}
      </div>

      <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-1">
            <Label className="text-xs text-zinc-400">Stock Price</Label>
            <Input type="number" value={price} onChange={(e) => typeIn({ price: e.target.value })} placeholder="e.g. 150" aria-label="Stock Price" className="h-8 w-28 bg-zinc-900" />
          </div>
          <div className="space-y-1">
            <Label className="text-xs text-zinc-400">Days to expiration</Label>
            <Input type="number" min={1} max={1100} value={days} onChange={(e) => typeIn({ days: e.target.value })} placeholder="e.g. 45" aria-label="Days to expiration" className="h-8 w-28 bg-zinc-900" />
          </div>
          <div className="space-y-1">
            <Label className="text-xs text-zinc-400">Volatility, % a year</Label>
            <Input type="number" min={1} max={500} value={volatility} onChange={(e) => typeIn({ volatility: e.target.value })} placeholder="e.g. 40" aria-label="Volatility, % a year" className="h-8 w-28 bg-zinc-900" />
          </div>
        </div>
        <p className="text-xs text-zinc-500">
          Volatility is how much the stock moves: over the year to December 2026 about 25 for QQQ, 55 for Nvidia and 95 for CLSK. Your broker shows what the
          options themselves expect as implied volatility.
        </p>
        {strategies && !defending && (
          <div className="flex flex-wrap gap-1.5">
            {(strategies as Record<string, unknown>[]).map((s) => (
              <Button
                key={String(s.key)}
                size="sm"
                variant={selectedStrategy === String(s.key) ? "default" : "outline"}
                className="h-7 px-2 text-[11px]"
                onClick={() => setSelectedStrategy(String(s.key))}
                disabled={!price}
              >
                {String(s.name)}
              </Button>
            ))}
          </div>
        )}
      </div>

      {isLoading && <Skeleton className="h-60 w-full bg-zinc-800" />}

      {(defending ? isTyped(sold).today : strategy) && !fits && (
        <p role="alert" className="text-sm text-amber-300/90">
          Use a stock price from $0.01 to $10,000,000, from 1 to 1,100 whole days, and a volatility from 1 to 500.
        </p>
      )}
      {defending && <DefendCondor typed={sold} fits={fits} onType={setSold} />}
      {!result && (isError || data) && <ErrorState message="The server could not work this out." onRetry={() => refetch()} />}

      {result && !isLoading && (
        <div className="space-y-4">
          {/* Strategy Summary */}
          <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4">
            <div className="flex items-start justify-between gap-3">
              <h2 className="text-sm font-bold text-cyan-400">{result.strategy}</h2>
              {isCondor && (
                <Button size="sm" variant="outline" className="h-7 px-2 text-[11px]" onClick={() => { setSold(typedFrom(result)); setDefending(true); }}>
                  Defend this condor
                </Button>
              )}
            </div>
            <p className="text-xs text-zinc-500">{result.description}. For one contract (100 shares), at expiration.
              {result.shares > 0 && " Your shares are counted as bought at the stock price above."}</p>
            <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="text-center"><p className="text-lg font-bold text-emerald-400">{result.max_profit === null ? "No limit" : money(result.max_profit)}</p><p className="text-[10px] text-zinc-500">Max Profit</p></div>
              <div className="text-center"><p className="text-lg font-bold text-red-400">{result.max_loss === null ? "No limit" : money(result.max_loss)}</p><p className="text-[10px] text-zinc-500">Max Loss</p></div>
              <div className="text-center"><p className="text-lg font-bold text-zinc-300">{money(Math.abs(result.net_premium))}</p><p className="text-[10px] text-zinc-500">Premium you {result.net_premium < 0 ? "pay" : "receive"}</p></div>
              <div className="text-center"><p className="text-lg font-bold text-zinc-300">{breakevens.map(stockPrice).join(", ") || "none"}</p><p className="text-[10px] text-zinc-500">Breakeven</p></div>
            </div>
          </div>

          <p className="text-xs text-amber-300/90">
            The premiums are estimates for {result.days} {result.days === 1 ? "day" : "days"} and a volatility of {result.volatility}% a year, not quotes. They
            leave out interest, dividends and the gap between the prices to buy and to sell at. Before a real trade use your broker&apos;s prices, and the
            strikes it lists.
          </p>

          {/* Legs */}
          <div className="overflow-x-auto rounded-lg border border-zinc-800">
            <table className="w-full text-sm">
              <thead><tr className="border-b border-zinc-800 bg-zinc-900/50 text-left text-xs text-zinc-400"><th className="px-3 py-2">Type</th><th className="px-3 py-2">Side</th><th className="px-3 py-2 text-right">Strike</th><th className="px-3 py-2 text-right">Estimated premium</th></tr></thead>
              <tbody>{legs.map((l, i) => (
                <tr key={i} className="border-b border-zinc-800/50">
                  <td className={cn("px-3 py-2 font-medium", l.type === "call" ? "text-emerald-400" : "text-red-400")}>{l.type.toUpperCase()}</td>
                  <td className="px-3 py-2 text-zinc-300">{l.side.toUpperCase()}</td>
                  <td className="px-3 py-2 text-right font-mono">${l.strike.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 })}</td>
                  <td className="px-3 py-2 text-right font-mono text-zinc-400">${l.premium.toFixed(2)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>

          <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4">
            <h3 className="text-xs font-medium text-zinc-400 mb-2">P&L at expiration, by the stock&apos;s price then</h3>
            <PayoffChart points={result.pnl_data} price={result.stock_price} strikes={legs.map((l) => l.strike)} />
          </div>
          {isCondor && <CondorOrStrangle condor={result} fund={fund} onFund={setFund} />}
        </div>
      )}

      {!defending && !strategy && !isLoading && <div className="rounded-lg border border-zinc-800 p-12 text-center text-zinc-500">Enter a stock price and select a strategy to see P&L analysis.</div>}
    </div>
  );
}
