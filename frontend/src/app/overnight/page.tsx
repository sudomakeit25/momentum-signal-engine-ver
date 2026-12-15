"use client";

import { useState } from "react";
import Link from "next/link";
import { MoonStar } from "lucide-react";
import { useOvernightPicks, useOvernightScreen, type OvernightSort } from "@/hooks/use-gap-stats";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

const SESSIONS = [20, 60, 100];
const SORTS: { key: OvernightSort; label: string; hint: string }[] = [
  { key: "opened_higher", label: "Up most nights", hint: "how many nights it opened above the prior close, by any amount" },
  { key: "overnight_avg", label: "Biggest avg night", hint: "the average move from the close to the next open (bigger moves both ways)" },
  { key: "night_minus_day", label: "Gains overnight, loses in the day", hint: "overnight move minus the move during the day" },
  { key: "up_night_down_day", label: "Up overnight, down by the close", hint: "sessions that opened higher and closed below the open" },
];

function pct(v: number, digits = 1): string {
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%`;
}

// " (+0.12% after costs)": an average night less a buy at the close and a sell
// at the open (src/scanner/overnight_picks.py); nothing from an older server.
function afterCosts(v: number | null | undefined): string {
  return v == null ? "" : ` (${pct(v, 2)} after costs)`;
}

// Three standard errors of a share near one half over n nights: about 190
// stocks are compared, so at two a handful would clear the bar by luck. A
// stock's up-night rate this close to the yardstick's is within chance.
// Matches chance_band in src/scanner/overnight_picks.py.
function chanceBand(n: number): number {
  return Math.round(3 * Math.sqrt(0.25 / Math.max(1, n)) * 100);
}

function tone(v: number): string {
  return v > 0 ? "text-emerald-400" : v < 0 ? "text-red-400" : "text-zinc-400";
}

function TonightsPicks() {
  const { data, isLoading } = useOvernightPicks();
  return (
    <div className="space-y-2 rounded-lg border border-indigo-500/30 bg-indigo-500/5 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-200">Tonight&apos;s picks</h2>
        <span className="text-xs text-zinc-500">sent to Telegram at 15:25 New York time</span>
      </div>
      {isLoading ? (
        <Skeleton className="h-16 w-full" />
      ) : !data || !data.ok ? (
        <p className="text-xs text-zinc-500">{data?.note ?? "Could not load tonight's picks."}</p>
      ) : (
        <>
          {data.picks.length === 0 ? (
            <p className="text-sm text-zinc-400">No stock clears the bar tonight.</p>
          ) : (
            <ol className="space-y-1 text-sm">
              {data.picks.map((p, i) => (
                <li key={p.symbol} className="flex flex-wrap items-baseline gap-x-2">
                  <span className="w-5 text-right text-zinc-500">{i + 1}.</span>
                  <Link href={`/chart/${p.symbol}`} className="font-mono font-bold text-zinc-100 hover:underline">
                    {p.symbol}
                  </Link>
                  <span className="font-mono text-zinc-300">${p.last_close.toFixed(2)}</span>
                  <span className="text-zinc-300">
                    up {p.up}/{p.sessions} nights (+{p.edge.toFixed(0)} on SPY)
                  </span>
                  <span className={p.beyond_chance ? "text-emerald-400" : "text-zinc-500"}>
                    {p.beyond_chance ? "beyond chance" : "within chance"}
                  </span>
                  <span className="text-zinc-500">
                    last {p.recent_sessions}: {p.recent_up} · avg night {pct(p.avg_night, 2)}
                    {afterCosts(p.avg_after_costs)}
                    {p.earnings_known === false ? " · earnings date unknown" : ""}
                  </span>
                </li>
              ))}
            </ol>
          )}
          {(data.big ?? []).length > 0 && (
            <div className="space-y-1 pt-2">
              <div className="text-xs font-semibold text-zinc-300">
                Biggest average nights, bigger moves both ways
                {data.spy_avg_night != null
                  ? ` (SPY avg ${pct(data.spy_avg_night, 2)}${data.spy_typical_night != null ? `, typical ${pct(data.spy_typical_night, 2)}` : ""})`
                  : ""}
              </div>
              <ol className="space-y-1 text-sm">
                {(data.big ?? []).map((p, i) => (
                  <li key={p.symbol} className="flex flex-wrap items-baseline gap-x-2">
                    <span className="w-5 text-right text-zinc-500">{i + 1}.</span>
                    <Link href={`/chart/${p.symbol}`} className="font-mono font-bold text-zinc-100 hover:underline">
                      {p.symbol}
                    </Link>
                    <span className="font-mono text-zinc-300">${p.last_close.toFixed(2)}</span>
                    <span className="text-zinc-300">
                      avg night {pct(p.avg_night, 2)}
                      {afterCosts(p.avg_after_costs)}, typical {p.typical_night == null ? "--" : pct(p.typical_night, 2)}
                    </span>
                    {p.few_nights && <span className="text-amber-400">mostly a few big nights</span>}
                    <span className={p.beyond_chance ? "text-emerald-400" : "text-zinc-500"}>
                      {p.beyond_chance ? "beyond chance" : "within chance"}
                    </span>
                    <span className="text-zinc-500">
                      up {p.up}/{p.sessions} · up nights{" "}
                      {p.avg_up_night == null ? "--" : pct(p.avg_up_night, 2)} / down{" "}
                      {p.avg_down_night == null ? "--" : pct(p.avg_down_night, 2)} · last {p.recent_sessions} avg{" "}
                      {pct(p.recent_avg_night, 2)}
                      {p.earnings_known === false ? " · earnings date unknown" : ""}
                    </span>
                  </li>
                ))}
              </ol>
              {data.record_big && data.record_big.nights > 0 && data.record_big.avg != null && (
                <p className="text-xs text-zinc-500">
                  These picks so far: up {data.record_big.up} of {data.record_big.nights} nights, avg{" "}
                  {pct(data.record_big.avg, 2)}
                  {afterCosts(data.record_big.avg_after_costs)}.
                </p>
              )}
            </div>
          )}
          {(
            [
              ["Left out", data.left_out.filter((x) => (x.list ?? "picks") === "picks")],
              ["Left out of the biggest average nights", data.left_out.filter((x) => x.list === "big")],
            ] as const
          ).map(([label, xs]) =>
            xs.length > 0 ? (
              <p key={label} className="text-xs text-zinc-400">
                {label}: {xs.map((x) => `${x.symbol} (${x.why})`).join("; ")}
              </p>
            ) : null,
          )}
          {(data.notes ?? []).map((n) => (
            <p key={n} className="text-xs text-amber-400">{n}.</p>
          ))}
          <p className="text-xs text-zinc-500">
            {data.record && data.record.nights > 0 && data.record.avg != null
              ? `Picks so far: up ${data.record.up} of ${data.record.nights} nights, avg ${pct(data.record.avg, 2)}${afterCosts(data.record.avg_after_costs)}. `
              : "No scored picks yet. "}
            {data.rules}{" "}
            {data.cost_bp != null && data.night_cost != null
              ? `After costs: ${data.cost_bp}bp on each buy and sell, ${data.night_cost.toFixed(2)}% a night. `
              : ""}
            {data.note}
          </p>
        </>
      )}
    </div>
  );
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

      <TonightsPicks />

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
                <TableHead className="text-right">Avg night (typical)</TableHead>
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
                    <span className={tone(r.overnight_avg)}>{pct(r.overnight_avg, 2)}</span>{" "}
                    <span className="text-zinc-500">
                      ({r.overnight_trimmed == null ? "--" : pct(r.overnight_trimmed, 2)})
                    </span>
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
