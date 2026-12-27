"use client";

import { useState } from "react";
import type { NextGreen, Scores } from "@/hooks/use-next-green";
import { Button } from "@/components/ui/button";
import { NAME, UPS, bySureness, dayName } from "@/lib/next-green";
import { num, percent, shortDate, signed } from "@/lib/vix";

const KINDS = [
  { kind: "evening", title: "Said the evening before" },
  { kind: "morning", title: "Said at 9:15, from the price before the open" },
  { kind: "date", title: "The date by which it was more likely than not" },
  { kind: "sure", title: "The date by which it was 80% likely" },
] as const;
// Fewer sessions, or forecasts, and the last column shows chance alone. In the two years tested the +10% of 9:15 came out
// between -222 and +97% after one session; from twenty on, green and +5% were better than the usual share 19 times of 20.
const ENOUGH = 20;

function Scoreboard({ scores, sessions }: { scores: Scores; sessions: number }) {
  return (
    <table className="mt-2 w-full text-xs">
      <thead>
        <tr className="text-left text-zinc-500">
          <th className="font-normal">Day</th>
          <th className="text-right font-normal">Said</th>
          <th className="text-right font-normal">Came</th>
          <th className="text-right font-normal">Forecasts</th>
          <th className="text-right font-normal">Better by</th>
        </tr>
      </thead>
      {KINDS.map(({ kind, title }) => {
        const of = scores[kind];
        return (
          of && (
            <tbody key={kind} className="tabular-nums">
              <tr>
                <th colSpan={5} className="pb-0.5 pt-2 text-left font-normal text-zinc-500">
                  {title}
                </th>
              </tr>
              {UPS.map((day) => {
                const s = of[day];
                return (
                  s && (
                    <tr key={day} className="border-t border-zinc-800/50 text-zinc-300" data-part="score">
                      <td className="py-1">{NAME[day]}</td>
                      <td className="py-1 text-right">{percent(s.said * 100, 1)}</td>
                      <td className="py-1 text-right text-zinc-100">{percent(s.came * 100, 1)}</td>
                      <td className="py-1 text-right">{num(s.n)}</td>
                      <td className="py-1 text-right">{Math.min(s.n, sessions) < ENOUGH ? "too few" : signed(s.better, 1)}</td>
                    </tr>
                  )
                );
              })}
            </tbody>
          )
        );
      })}
    </table>
  );
}

const CARD = "min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4";

/** What was saved before each session against what came, beside what the same method would have said before. */
export function NextGreenRecord({ data }: { data: NextGreen }) {
  const [alone, setAlone] = useState(false);
  const { record, tested, symbol } = data;
  const own = alone && data.stock?.tracked === true;
  const live = own ? record?.stock : record?.all;
  const past = own ? tested?.stock : tested?.all;
  const sure = own ? [] : bySureness(tested?.all.morning?.green, record?.all.morning?.green);
  return (
    <section className="space-y-3" data-part="record">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="mr-2 text-sm font-semibold text-zinc-200">How it is doing</h2>
        {data.stock?.tracked && (
          <>
            <Button size="sm" className="h-7 text-xs" variant={own ? "outline" : "default"} onClick={() => setAlone(false)}>
              All {data.stocks.length} stocks
            </Button>
            <Button size="sm" className="h-7 text-xs" variant={own ? "default" : "outline"} onClick={() => setAlone(true)}>
              {symbol} alone
            </Button>
          </>
        )}
      </div>
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <div className={CARD} data-part="live">
          <h3 className="text-xs font-medium text-zinc-300">Live</h3>
          {record === null || record.since === null ? (
            <p className="mt-1 text-xs text-zinc-500">No forecast has been saved yet.</p>
          ) : !live || Object.keys(live).length === 0 ? (
            <p className="mt-1 text-xs text-zinc-500">
              Every forecast is saved before its session and never changed. The first one is of {dayName(record.since)} and is marked after that
              day&apos;s close.
            </p>
          ) : (
            <>
              <p className="mt-1 text-xs text-zinc-500">
                Saved before each session since {dayName(record.since)} and marked after its close: {num(record.sessions)}{" "}
                {record.sessions === 1 ? "session" : "sessions"} so far.
                {record.sessions < 60 && " Too few to judge by: the stocks often move together, so one day counts for little more than one case."}
              </p>
              <Scoreboard scores={live} sessions={record.sessions} />
            </>
          )}
        </div>
        {tested && past && (
          <div className={CARD} data-part="tested">
            <h3 className="text-xs font-medium text-zinc-300">Tested on the two years before</h3>
            <p className="mt-1 text-xs text-zinc-500">
              What the same method would have said before {num(tested.sessions)} sessions, {shortDate(tested.from, true)} to {shortDate(tested.to, true)},
              without knowing the days of results. It was settled with a part of these years in view, so the live figures count for more.
            </p>
            <Scoreboard scores={past} sessions={tested.sessions} />
          </div>
        )}
      </div>
      {sure.length > 0 && (
        <details className="text-xs text-zinc-400">
          <summary className="cursor-pointer text-zinc-500">How often a day closed green, by the chance given at 9:15</summary>
          <table className="mt-2 w-full max-w-md">
            <thead>
              <tr className="text-left text-zinc-500">
                <th className="font-normal">Chance given</th>
                <th className="text-right font-normal">Closed green, test</th>
                <th className="text-right font-normal">Closed green, live</th>
              </tr>
            </thead>
            <tbody className="tabular-nums">
              {sure.map((row) => (
                <tr key={row.said} className="border-t border-zinc-800/50" data-part="sureness">
                  <td className="py-1">{row.said}</td>
                  <td className="py-1 text-right">{row.tested}</td>
                  <td className="py-1 text-right">{row.live}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
      <p className="text-[11px] leading-snug text-zinc-500">
        Said: the average chance given. Came: how often it happened. The two should be close. &quot;Better by&quot;: how much smaller the misses
        (squared) are than if each stock&apos;s usual share had been said every time; at 0% the method adds nothing to that.
      </p>
    </section>
  );
}
