"use client";

import { useState } from "react";
import Link from "next/link";
import { TrendingUpDown } from "lucide-react";
import { useOvernightScreen, type OvernightSort } from "@/hooks/use-gap-stats";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

// Days that closed 5% or more from the prior close, per stock (GET /overnight-screen,
// src/scanner/gap_stats.py).
const SESSIONS = [{ n: 20, label: "1 month" }, { n: 60, label: "3 months" }, { n: 100, label: "100 days" }];
const SORTS: { key: OvernightSort; label: string }[] = [
  { key: "big_days", label: "Most 5% days" },
  { key: "big_up", label: "Most 5% up days" },
  { key: "big_down", label: "Most 5% down days" },
];

function pct(v: number): string {
  return `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`;
}

export default function BigMoversPage() {
  const [sessions, setSessions] = useState(20);
  const [sort, setSort] = useState<OvernightSort>("big_days");
  const { data, isLoading, isError } = useOvernightScreen(sessions, sort);

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-3">
        <TrendingUpDown className="h-5 w-5 text-amber-400" />
        <h1 className="text-lg font-bold">5% Movers</h1>
        <span className="text-xs text-zinc-500">how many days each stock closed 5% or more from the day before</span>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-zinc-500">Over</span>
        {SESSIONS.map((s) => (
          <Button key={s.n} size="sm" className="h-7 text-xs" variant={sessions === s.n ? "default" : "outline"} onClick={() => setSessions(s.n)}>
            {s.label}
          </Button>
        ))}
        <span className="ml-3 text-xs text-zinc-500">Rank by</span>
        {SORTS.map((s) => (
          <Button key={s.key} size="sm" className="h-7 text-xs" variant={sort === s.key ? "default" : "outline"} onClick={() => setSort(s.key)}>
            {s.label}
          </Button>
        ))}
      </div>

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
              Yardstick: SPY had {data.baseline.big_days} such days in the same {data.baseline.sessions} sessions.
            </p>
          )}
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Symbol</TableHead>
                <TableHead className="text-right">5% days</TableHead>
                <TableHead className="text-right">Up 5%+</TableHead>
                <TableHead className="text-right">Down 5%+</TableHead>
                <TableHead className="text-right">Swung 5%+ in the day</TableHead>
                <TableHead className="text-right">Biggest up / down</TableHead>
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
                  <TableCell className="text-right font-mono font-bold tabular-nums">
                    {r.big_days}/{r.sessions}
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums text-emerald-400">{r.big_up}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums text-red-400">{r.big_down}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums">{r.big_swing_days ?? "--"}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums">
                    <span className="text-emerald-400">{pct(r.biggest_up)}</span> /{" "}
                    <span className="text-red-400">{pct(r.biggest_down)}</span>
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">${r.last_close.toFixed(2)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <p className="text-[11px] text-zinc-600">
            A 5% day closed at least 5% above or below the prior close. Swung 5%+: the high and low were at least 5%
            of the prior close apart. {data.with_data} of {data.scanned} stocks had {data.sessions} completed sessions
            {data.rows[0] ? ` (${data.rows[0].from} to ${data.rows[0].to})` : ""}. {data.note}
          </p>
        </>
      )}
    </div>
  );
}
