"use client";

import { useState } from "react";
import Link from "next/link";
import { ClipboardCheck } from "lucide-react";
import {
  useScorecard,
  type HorizonStat,
  type ScorecardRecord,
} from "@/hooks/use-spike-watch";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { MapRecordSection } from "@/components/scorecard/map-record-section";
import { OpeningTrapSection } from "@/components/scorecard/opening-trap-section";

const HORIZONS = ["m15", "h1", "eod", "d1", "d5"] as const;
const NOT_ALL = "Some alerts could not be read just now, so they are missing here. Try again in a minute.";
const MIN_SAMPLE = 20;

function label(kind: string): string {
  return kind.replace(/_/g, " ");
}

function tone(v: number): string {
  return v > 0 ? "text-emerald-400" : v < 0 ? "text-red-400" : "text-zinc-400";
}

function Stat({ s }: { s: HorizonStat }) {
  if (!s.n || s.win_pct == null || s.avg_pct == null) {
    return <span className="text-zinc-600">–</span>;
  }
  // Small samples are shown, but visibly marked: a 3-for-3 record means nothing.
  const thin = s.n < MIN_SAMPLE;
  return (
    <div className={cn(thin && "opacity-60")} title={`${s.n} alerts measured`}>
      <span className={cn("font-medium", s.win_pct >= 50 ? "text-emerald-400" : "text-red-400")}>
        {s.win_pct.toFixed(0)}%
      </span>{" "}
      <span className={cn("text-xs", tone(s.avg_pct))}>
        {s.avg_pct >= 0 ? "+" : ""}
        {s.avg_pct.toFixed(2)}%
      </span>
      {s.vs_market ? <VsMarket m={s.vs_market} spy={s.vs_spy ?? null} /> : null}
      <div className="text-[10px] text-zinc-600">n={s.n}</div>
    </div>
  );
}

const signed2 = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(2)}`;

// "vs mkt +0.29 · 55% n=120": the move minus beta x SPY's over the same
// window, and the share of alerts that beat it; plain SPY in the tooltip
function VsMarket({
  m,
  spy,
}: {
  m: NonNullable<HorizonStat["vs_market"]>;
  spy: HorizonStat["vs_spy"] | null;
}) {
  const plain = spy ? `; against SPY alone ${signed2(spy.avg)} points, ${spy.beat_pct.toFixed(0)}% beat it` : "";
  const funds = m.left_out
    ? `; ${m.left_out} alerts with a beta beyond 4 either way left out (mostly leveraged or inverse funds, plus a few very volatile stocks)`
    : "";
  return (
    <div
      className={cn("text-[11px]", m.n < MIN_SAMPLE && "opacity-60")}
      title={`Against the market over the same windows (${m.n} alerts): the move minus beta x SPY's (average beta ${m.beta.toFixed(
        1,
      )}), ${signed2(m.avg)} points on average, ${m.beat_pct.toFixed(0)}% beat it${funds}${plain}`}
    >
      <span className="text-zinc-500">vs mkt </span>
      <span className={tone(m.avg)}>{signed2(m.avg)}</span>
      <span className={cn("ml-1", m.beat_pct >= 50 ? "text-emerald-400/80" : "text-red-400/80")}>
        {m.beat_pct.toFixed(0)}%
      </span>
      {m.n < MIN_SAMPLE ? <span className="ml-1 text-zinc-600">n={m.n}</span> : null}
    </div>
  );
}

function Outcome({ r, h }: { r: ScorecardRecord; h: (typeof HORIZONS)[number] }) {
  const v = r.outcome?.[h];
  if (v == null) return <span className="text-zinc-600">–</span>;
  return <span className={tone(v)}>{v >= 0 ? "+" : ""}{v.toFixed(2)}%</span>;
}

export default function ScorecardPage() {
  const [days, setDays] = useState(30);
  const { data, isLoading, isError } = useScorecard(days);

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-3">
          <ClipboardCheck className="h-5 w-5 text-emerald-400" />
          <h1 className="text-lg font-bold">Scorecard</h1>
          <span className="text-xs text-zinc-500">did the alerts work?</span>
        </div>
        <div className="flex gap-1">
          {[7, 30, 90].map((d) => (
            <Button
              key={d}
              variant={days === d ? "default" : "outline"}
              size="sm"
              className="h-7 text-xs"
              onClick={() => setDays(d)}
            >
              {d}d
            </Button>
          ))}
        </div>
      </div>

      {isError && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-400">
          Could not load the scorecard.
        </div>
      )}

      {isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-10 w-full" />
          ))}
        </div>
      ) : data && data.total_alerts === 0 ? (
        <div className="rounded-lg border border-dashed p-10 text-center text-sm text-zinc-500">
          {data.whole === false ? NOT_ALL : "No alerts logged yet. Logging starts with the first market session after this "
            + "feature was deployed; results fill in over the following days."}
        </div>
      ) : data ? (
        <>
          <p className="text-xs text-zinc-500">
            {data.total_alerts} alerts since {data.first_date}. Each cell shows the share that
            went the alert&apos;s way and the average move in the alert&apos;s direction.
            Faded cells have fewer than {MIN_SAMPLE} measurements and should not be trusted.
          </p>
          {data.whole === false && <p className="text-xs text-amber-300/90" role="alert">{NOT_ALL}</p>}
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Alert type</TableHead>
                <TableHead className="text-right">Alerts</TableHead>
                {HORIZONS.map((h) => (
                  <TableHead key={h} className="text-right">{data.horizons[h]}</TableHead>
                ))}
                <TableHead className="text-right">Target / stop / close</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.summary.map((row) => (
                <TableRow key={`${row.kind}-${row.direction}`}>
                  <TableCell className="font-medium capitalize">
                    {label(row.kind)}{" "}
                    <span className={row.direction === "up" ? "text-emerald-400" : "text-red-400"}>
                      {row.direction === "up" ? "↑" : "↓"}
                    </span>
                  </TableCell>
                  <TableCell className="text-right">{row.alerts}</TableCell>
                  {HORIZONS.map((h) => (
                    <TableCell key={h} className="text-right"><Stat s={row[h]} /></TableCell>
                  ))}
                  <TableCell className="text-right text-xs">
                    {row.first_touch ? (
                      <span title="Which came first that day: the target, the stop, or neither (sold at the close)">
                        <span className="text-emerald-400">{row.first_touch.target}</span>
                        {" / "}
                        <span className="text-red-400">{row.first_touch.stop}</span>
                        {" / "}
                        <span className="text-zinc-300">{row.first_touch.neither}</span>
                        <span className="text-zinc-600"> of {row.first_touch.n}</span>
                      </span>
                    ) : (
                      <span className="text-zinc-600">–</span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>

          {data.by_chop && data.by_chop.some((r) => r.alerts > 0) && (
            <>
              <h2 className="pt-2 text-sm font-semibold">Choppy vs orderly tapes</h2>
              <p className="text-xs text-zinc-500">
                Every alert that carries a chop reading, split by whether the stock&apos;s last hour was Choppy (chop
                score 85+) when it fired. Choppy alerts are no longer sent, but they are still logged here, so this
                shows whether skipping them is worth it.
              </p>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Tape</TableHead>
                    <TableHead className="text-right">Alerts</TableHead>
                    {HORIZONS.map((h) => (
                      <TableHead key={h} className="text-right">{data.horizons[h]}</TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.by_chop.map((row) => (
                    <TableRow key={String(row.choppy)}>
                      <TableCell className={row.choppy ? "font-medium text-amber-300" : "font-medium"}>
                        {row.choppy ? "Choppy" : "Orderly"}
                      </TableCell>
                      <TableCell className="text-right">{row.alerts}</TableCell>
                      {HORIZONS.map((h) => (
                        <TableCell key={h} className="text-right"><Stat s={row[h]} /></TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </>
          )}
        </>
      ) : null}

      <OpeningTrapSection />

      {data && data.total_alerts > 0 && (
        <>
          <h2 className="pt-2 text-sm font-semibold">Recent alerts</h2>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>When</TableHead>
                <TableHead>Symbol</TableHead>
                <TableHead>Alert</TableHead>
                <TableHead className="text-right">Price</TableHead>
                {HORIZONS.map((h) => (
                  <TableHead key={h} className="text-right">{data.horizons[h]}</TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.recent.map((r) => (
                <TableRow key={r.id}>
                  <TableCell className="text-xs text-zinc-500">
                    {new Date(r.ts).toLocaleString(undefined, {
                      month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
                    })}
                  </TableCell>
                  <TableCell>
                    <Link href={`/chart/${r.symbol}`} className="font-medium hover:underline">
                      {r.symbol}
                    </Link>
                  </TableCell>
                  <TableCell className="text-xs capitalize">
                    {label(r.kind)} {r.direction === "up" ? "↑" : "↓"}
                  </TableCell>
                  <TableCell className="text-right">
                    ${r.price.toFixed(2)}
                    {/* a delayed-price alert: its results are measured from the first trade after it */}
                    {r.outcome.entry ? (
                      <div className="text-[10px] text-zinc-500">
                        {r.outcome.entry.price == null
                          ? "no trade after it"
                          : Math.abs(r.outcome.entry.price - r.price) > 1e-9
                            ? `graded from $${r.outcome.entry.price.toFixed(2)}`
                            : null}
                      </div>
                    ) : null}
                  </TableCell>
                  {HORIZONS.map((h) => (
                    <TableCell key={h} className="text-right text-xs"><Outcome r={r} h={h} /></TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </>
      )}

      <MapRecordSection />

      <div className="rounded-lg border bg-zinc-900/40 p-3 text-xs text-zinc-500">
        Each alert is logged once per symbol, type and day, at the price when it first
        appeared. Moves are signed by the alert&apos;s direction, so a positive number means
        it was right. An alert priced from the delayed bars (no live trade, and every movers and spike
        setup) is measured from the first trade after it went out, since its own price was about 15
        minutes old. &quot;vs mkt&quot; is the same move minus the market&apos;s share of it: SPY&apos;s move over
        the same window times the stock&apos;s beta (how much it has moved with SPY over the 60 sessions
        before the alert; these stocks average about 2), then the share of alerts that beat it. In a
        rising month every buy looks right and every sell wrong; this takes out the market&apos;s share.
        It is shown for the close, next day, 5 days and next open (within the hour a daily beta takes
        out too much), and leaves out alerts with a beta beyond 4 either way (mostly leveraged and
        inverse funds, plus a few very volatile stocks). What is
        left still holds other shared moves, such as bitcoin&apos;s for crypto stocks, and a beta from 60
        days is only an estimate. Plain SPY is in the tooltip. &quot;Target / stop / close&quot; is which
        came first that day; R is the result in multiples of the risk (entry to stop). V-reversals since
        Dec 22 have no target: they keep the stop and are sold at the close, so their R is not capped at
        2. Prices are bar closes with no slippage
        or fees, so real results would be somewhat worse. Past results do not predict future ones.
      </div>
    </div>
  );
}
