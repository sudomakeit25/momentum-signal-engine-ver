"use client";

import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { CalendarCheck } from "lucide-react";
import { AverageLine } from "@/components/market/average-line";
import { NextGreenChart } from "@/components/market/next-green-chart";
import { NextGreenRecord } from "@/components/market/next-green-record";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useNextGreen } from "@/hooks/use-next-green";
import type { Dated, NextGreen, NextGreenRow, NextGreenStock } from "@/hooks/use-next-green";
import { COLOR, NAME, UPS, basis, chance, dayName, likelyBy, otherWay, ranked, resultsNote, stageNote, three, tile, whatCame } from "@/lib/next-green";
import { cn } from "@/lib/utils";
import { num, shortDate, signed } from "@/lib/vix";

const BOX = "min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4";
const FEW = 10;
const tone = (change: number | null) => (change === null || change === 0 ? "text-zinc-500" : change > 0 ? "text-emerald-400" : "text-red-400");

interface Shown {
  data: NextGreen;
  stock: NextGreenStock;
  sessions: string[];
}

/** What was said of each session and what came, the newest first: ten of them until all are asked for. */
function Days({ data, stock }: { data: NextGreen; stock: NextGreenStock }) {
  const [all, setAll] = useState(false);
  return (
    <section className={BOX} data-part="days">
      <h2 className="text-sm font-semibold text-zinc-200">{data.symbol}, session by session</h2>
      <p className="mt-1 text-xs text-zinc-500">The chances of green / +5% / +10% that were saved, and the change that came.</p>
      <table className="mt-2 w-full text-xs">
        <thead>
          <tr className="text-left text-zinc-500">
            <th className="font-normal">Session</th>
            <th className="text-right font-normal">Evening before</th>
            <th className="text-right font-normal">At 9:15</th>
            <th className="text-right font-normal">Came</th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {stock.days.slice(0, all ? undefined : FEW).map((d) => (
            <tr key={d.day} className="border-t border-zinc-800/50 text-zinc-300" data-part="day">
              <td className="py-1">{shortDate(d.day)}</td>
              <td className="py-1 text-right">{three(d.said)}</td>
              <td className="py-1 text-right">{three(d.am)}</td>
              <td className={cn("py-1 text-right", tone(d.came))}>{whatCame(d)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {stock.days.length > FEW && (
        <button onClick={() => setAll(!all)} className="mt-2 text-xs text-cyan-400 hover:underline">
          {all ? `The last ${FEW} only` : `The last ${stock.days.length}`}
        </button>
      )}
    </section>
  );
}

function Stock({ data, stock, sessions }: Shown) {
  const note = stageNote(data.stage);
  return (
    <>
      {note && (
        <p className="rounded-lg border border-amber-800/30 bg-amber-900/10 p-3 text-xs text-amber-300/90" data-part="stage">
          {note}
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-3">
        {UPS.map((kind) => {
          const t = tile(kind, stock, sessions);
          return (
            <div key={kind} className={BOX} data-part="tile">
              <h2 className="flex items-center gap-2 text-xs text-zinc-400">
                <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: COLOR[kind] }} />
                {t.title}
              </h2>
              <p className="mt-1 text-xl font-bold text-zinc-100">{t.date}</p>
              {t.lines.map((line) => (
                <p key={line} className="mt-1 text-xs text-zinc-400">
                  {line}
                </p>
              ))}
            </div>
          );
        })}
      </div>
      <AverageLine symbol={data.symbol} />
      <div className="space-y-1 text-xs leading-relaxed text-zinc-400" data-part="stock">
        <p>
          {data.symbol} closed at ${num(stock.close, 2)} on {dayName(data.as_of)}. Its days move about {num(stock.moves_pct, 1)}% at the moment, up or
          down. {resultsNote(stock, sessions)}
        </p>
        <p>{basis(data, stock)}</p>
        <p>{otherWay(stock, sessions)}</p>
        {!stock.tracked && <p>Only the {data.stocks.length} stocks in the table below have their forecasts saved and marked.</p>}
        {stock.tracked && !stock.saved && (
          <p>
            The prices of {dayName(data.as_of)} came in late for {data.symbol}, so its forecast for {dayName(sessions[0])} was not saved.
          </p>
        )}
      </div>
      <div className={cn("grid items-start gap-4", stock.days.length > 0 && "xl:grid-cols-2")}>
        <section className={BOX} data-part="chart">
          <h2 className="text-sm font-semibold text-zinc-200">The chance that such a day has come</h2>
          <p className="mt-1 text-xs text-zinc-500">By session, for {data.symbol}. The dots: from there on it is more likely than not.</p>
          <NextGreenChart stock={stock} sessions={sessions} />
        </section>
        {stock.days.length > 0 && <Days data={data} stock={stock} />}
      </div>
    </>
  );
}

function AllStocks({ data, sessions, onPick }: { data: NextGreen; sessions: string[]; onPick: (row: NextGreenRow) => void }) {
  const [by, setBy] = useState<Dated>("up5");
  const early = data.gap_from === "now" || data.gap_from === "9:15";
  return (
    <section className={BOX} data-part="stocks">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="mr-2 text-sm font-semibold text-zinc-200">All {data.stocks.length} stocks</h2>
        <span className="text-xs text-zinc-500">Rank by</span>
        {UPS.map((kind) => (
          <Button key={kind} size="sm" className="h-7 px-2 text-xs" variant={by === kind ? "default" : "outline"} onClick={() => setBy(kind)}>
            {NAME[kind]}
          </Button>
        ))}
      </div>
      <p className="mt-2 text-xs text-zinc-500">
        The chance for {dayName(sessions[0])} alone, and the day by which it is more likely than not. A ticker shows that stock above.
      </p>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-left text-zinc-500">
              <th className="pr-2 font-normal">Stock</th>
              <th className="pr-2 text-right font-normal">Close</th>
              {early && <th className="pr-2 text-right font-normal">Before the open</th>}
              {UPS.map((kind) => (
                <th key={kind} className="pr-2 text-right font-normal">
                  {NAME[kind]}
                </th>
              ))}
              <th className="text-right font-normal">{NAME.down5}</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {ranked(data.stocks, by).map((row) => (
              <tr key={row.symbol} className="border-t border-zinc-800/50 align-top text-zinc-300" data-part="row">
                <td className="py-1.5 pr-2">
                  <button onClick={() => onPick(row)} className="font-mono font-bold text-cyan-400 hover:underline">
                    {row.symbol}
                  </button>
                </td>
                <td className="py-1.5 pr-2 text-right">${num(row.close, 2)}</td>
                {early && (
                  <td className={cn("py-1.5 pr-2 text-right", tone(row.gap_pct))}>{row.gap_pct === null ? "none" : signed(row.gap_pct, 1)}</td>
                )}
                {UPS.map((kind) => (
                  <td key={kind} className="py-1.5 pr-2 text-right">
                    <span className="text-zinc-100">{chance(row.next[kind])}</span>
                    <span className="block text-[11px] text-zinc-500">{likelyBy(row.likely[kind], sessions)}</span>
                  </td>
                ))}
                <td className="py-1.5 text-right">{chance(row.next.down5)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export default function NextGreenPage() {
  const queryClient = useQueryClient();
  const top = useRef<HTMLDivElement>(null);
  const [typed, setTyped] = useState("CLSK");
  const [symbol, setSymbol] = useState("CLSK");
  const { data, isLoading, isError, isPlaceholderData, refetch } = useNextGreen(symbol);
  const sessions = Array.isArray(data?.sessions) ? data.sessions : [];
  const show = (next: string) => {
    if (next === "") return;
    setTyped(next);
    if (next !== symbol) return setSymbol(next);
    refetch();
    queryClient.invalidateQueries({ queryKey: ["average-line", next] });
  };

  return (
    <div className="space-y-4" ref={top}>
      <div className="flex flex-wrap items-center gap-3">
        <CalendarCheck className="h-5 w-5 text-cyan-400" />
        <h1 className="text-lg font-bold">Next Green Day</h1>
        <span className="text-xs text-zinc-500">when a stock will probably close green next, and up 5% and 10%</span>
      </div>

      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          show(typed.trim().toUpperCase());
        }}
      >
        <label className="flex items-center gap-2 text-xs text-zinc-400">
          Stock
          <input
            type="text"
            autoComplete="off"
            autoCapitalize="characters"
            maxLength={7}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            className="w-24 rounded border border-zinc-700 bg-zinc-900 px-2 py-1.5 text-sm uppercase text-zinc-200"
          />
        </label>
        <button type="submit" className="rounded border border-zinc-700 px-3 py-1.5 text-xs text-cyan-400 hover:bg-zinc-800">
          Show
        </button>
        {isPlaceholderData && <span className="text-xs text-zinc-500">Loading {symbol}...</span>}
      </form>

      {!data && isLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-28 w-full bg-zinc-800" />
          <Skeleton className="h-64 w-full bg-zinc-800" />
        </div>
      ) : !data?.ok ? (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-8 text-center" data-part="nothing">
          <p className="text-sm text-zinc-300">{data?.note ?? "The forecasts could not be loaded."} The page asks again within a minute.</p>
          <button onClick={() => queryClient.invalidateQueries({ queryKey: ["next-green"] })} className="mt-3 text-xs text-cyan-400 hover:underline">
            Try again
          </button>
        </div>
      ) : (
        <div className={cn("space-y-4", isPlaceholderData && "opacity-60")}>
          {isError && (
            <p className="rounded-lg border border-amber-800/30 bg-amber-900/10 p-3 text-xs text-amber-300/90" data-part="old">
              The last request failed. These are the figures from before it.
            </p>
          )}
          {data.stock ? (
            <Stock data={data} stock={data.stock} sessions={sessions} />
          ) : (
            <p className="text-sm text-zinc-300" data-part="note">
              {data.note}
            </p>
          )}
          <NextGreenRecord data={data} />
          <AllStocks
            data={data}
            sessions={sessions}
            onPick={(row) => {
              show(row.symbol);
              top.current?.scrollIntoView({ behavior: "smooth", block: "start" });
            }}
          />
          <section className={BOX} data-part="method">
            <h2 className="text-sm font-semibold text-zinc-200">What it rests on</h2>
            <ul className="mt-2 list-disc space-y-1 pl-4 text-xs leading-relaxed text-zinc-400">
              <li>
                How large the stock&apos;s days are at the moment, and what days of that size did over the last six years in all the stocks of
                the table. That gives +5% and +10%.
              </li>
              <li>
                Whether a day closes green cannot be told the evening before. 58 things were tried: streaks of red days, the weekday, volume,
                averages, the VIX, the other stocks. None held.
              </li>
              <li>On the morning itself the price before the open does tell something, for green days most of all.</li>
              <li>
                The start of a long slide cannot be told either. 26 measures were tried on 14 coin stocks: averages, RSI, MACD, bitcoin and others.
                None held. A close under the 20-day average comes early in a slide, but is mostly a false alarm, so no chance here uses it.
              </li>
              <li>A change of the method starts a record of its own, so no version takes credit for another one&apos;s forecasts.</li>
            </ul>
            <p className="mt-2 text-[11px] text-zinc-500">Chances, not promises, and no advice to buy or sell.</p>
          </section>
        </div>
      )}
    </div>
  );
}
