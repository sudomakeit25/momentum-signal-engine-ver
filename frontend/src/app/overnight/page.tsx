"use client";

import { useState } from "react";
import Link from "next/link";
import { MoonStar } from "lucide-react";
import { useOvernightScreen, type OvernightSort } from "@/hooks/use-gap-stats";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

const SESSIONS = [20, 60, 100];
const SORTS: { key: OvernightSort; label: string; hint: string }[] = [
  { key: "opened_higher", label: "Up most nights", hint: "how many nights it opened above the prior close, by any amount" },
  { key: "night_minus_day", label: "Gains overnight, loses in the day", hint: "overnight move minus the move during the day" },
  { key: "up_night_down_day", label: "Up overnight, down by the close", hint: "sessions that opened higher and closed below the open" },
];

function pct(v: number, digits = 1): string {
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%`;
}

// About two standard errors of a share near one half over n nights: a stock's
// up-night rate this close to the yardstick's is within chance. (Comparing two
// stocks with each other needs about 1.4 times as much.)
function chanceBand(n: number): number {
  return Math.round(2 * Math.sqrt(0.25 / Math.max(1, n)) * 100);
}

function tone(v: number): string {
  return v > 0 ? "text-emerald-400" : v < 0 ? "text-red-400" : "text-zinc-400";
}

export default function OvernightPage() {
  const [sessions, setSessions] = useState(100);
  const [sort, setSort] = useState<OvernightSort>("opened_higher");
  const { data, isLoading, isError } = useOvernightScreen(sessions, sort);
  const active = SORTS.find((s) => s.key === sort);

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-3">
        <MoonStar className="h-5 w-5 text-indigo-400" />
        <h1 className="text-lg font-bold">Overnight</h1>
        <span className="text-xs text-zinc-500">stocks that most often go up overnight, close to open</span>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-zinc-500">Sessions</span>
        {SESSIONS.map((n) => (
          <Button key={n} size="sm" className="h-7 text-xs" variant={sessions === n ? "default" : "outline"} onClick={() => setSessions(n)}>
            {n}
          </Button>
        ))}
        <span className="ml-3 text-xs text-zinc-500">Rank by</span>
        {SORTS.map((s) => (
          <Button key={s.key} size="sm" className="h-7 text-xs" variant={sort === s.key ? "default" : "outline"} onClick={() => setSort(s.key)}>
            {s.label}
          </Button>
        ))}
      </div>
      {active && <p className="text-xs text-zinc-500">Ranked by {active.hint}.</p>}

      {isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : isError || !data || !data.ok ? (
        <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-400">
          {data?.note ?? "Could not load the screen."}
        </div>
      ) : (
        <>
          {data.baseline && (
            <p className="text-xs text-zinc-400">
              Yardstick: SPY went up {data.baseline.opened_higher} of the last {data.baseline.sessions} nights (
              {data.baseline.opened_higher_pct.toFixed(0)}%). The market as a whole tends to drift up overnight, so a
              stock needs clearly more than that to stand out: over {data.baseline.sessions} nights, about{" "}
              {chanceBand(data.baseline.sessions)} points either way is within chance.
            </p>
          )}
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Symbol</TableHead>
                <TableHead className="text-right">Up overnight</TableHead>
                <TableHead className="text-right">Avg night up / down</TableHead>
                <TableHead className="text-right">Overnight</TableHead>
                <TableHead className="text-right">During the day</TableHead>
                <TableHead className="text-right">Up overnight, down by close</TableHead>
                <TableHead className="text-right">Last close</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.rows.map((r) => (
                <TableRow key={r.symbol}>
                  <TableCell>
                    <Link href={`/chart/${r.symbol}`} className="font-mono font-bold text-zinc-100 hover:underline">
                      {r.symbol}
                    </Link>
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">
                    <span className="font-bold text-zinc-100">{r.opened_higher_pct.toFixed(0)}%</span>{" "}
                    <span className="text-zinc-500">({r.opened_higher}/{r.sessions})</span>
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">
                    <span className="text-emerald-400">{r.avg_up_night == null ? "--" : pct(r.avg_up_night, 2)}</span>
                    {" / "}
                    <span className="text-red-400">{r.avg_down_night == null ? "--" : pct(r.avg_down_night, 2)}</span>
                  </TableCell>
                  <TableCell className={cn("text-right font-mono tabular-nums", tone(r.overnight_total))}>
                    {pct(r.overnight_total)} <span className="text-zinc-500">avg {pct(r.overnight_avg, 2)}</span>
                  </TableCell>
                  <TableCell className={cn("text-right font-mono tabular-nums", tone(r.day_total))}>
                    {pct(r.day_total)} <span className="text-zinc-500">avg {pct(r.day_avg, 2)}</span>
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">{r.up_night_down_day}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums">${r.last_close.toFixed(2)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <p className="text-[11px] text-zinc-600">
            {data.with_data} of {data.scanned} stocks had {data.sessions} completed sessions
            {data.rows[0] ? ` (${data.rows[0].from} to ${data.rows[0].to})` : ""}. Overnight and day moves are compounded over
            the window. {data.note}
          </p>
        </>
      )}
    </div>
  );
}
