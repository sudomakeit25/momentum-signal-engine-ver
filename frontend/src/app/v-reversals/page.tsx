"use client";

import Link from "next/link";
import { TrendingUp } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import type { HorizonStat } from "@/hooks/use-spike-watch";
import { useVReversals, type VRecord, type VRow } from "@/hooks/use-v-reversals";

const signed = (v: number, d = 2) => `${v >= 0 ? "+" : ""}${v.toFixed(d)}`;
const tone = (v: number) => (v > 0 ? "text-emerald-400" : v < 0 ? "text-red-400" : "text-zinc-400");
const money = (v: number | null | undefined) => (v == null ? "--" : `$${v.toFixed(v < 1 ? 4 : 2)}`);
// how the day's plan ended: "neither" means it was held to the close
const touchLabel = (t: string | undefined) => (t == null ? "–" : t === "neither" ? "close" : t);

// "10:42" in New York time
function etTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleTimeString("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });
}

function Result({ v }: { v: number | undefined }) {
  if (v == null) return <span className="text-zinc-600">–</span>;
  return <span className={tone(v)}>{signed(v)}%</span>;
}

// "58% right · +1.63% · vs mkt +0.85 (52% beat)"
function Horizon({ label, s }: { label: string; s: HorizonStat | undefined }) {
  if (!s || !s.n || s.win_pct == null || s.avg_pct == null) {
    return (
      <div className="text-xs text-zinc-600">
        {label}: not measured yet
      </div>
    );
  }
  const m = s.vs_market;
  return (
    <div className="text-xs" title={`${s.n} alerts measured`}>
      <span className="text-zinc-500">{label}: </span>
      <span className={s.win_pct >= 50 ? "text-emerald-400" : "text-red-400"}>{s.win_pct.toFixed(0)}% right</span>
      <span className={cn("ml-1", tone(s.avg_pct))}>{signed(s.avg_pct)}%</span>
      {m ? (
        <span className="ml-1 text-zinc-500">
          · vs mkt <span className={tone(m.avg)}>{signed(m.avg)}</span> ({m.beat_pct.toFixed(0)}% beat)
        </span>
      ) : null}
      <span className="ml-1 text-zinc-600">n={s.n}</span>
    </div>
  );
}

function RecordCard({ title, hint, rec, daily }: { title: string; hint: string; rec: VRecord | null; daily?: boolean }) {
  return (
    <div className="space-y-1.5 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-zinc-200">{title}</h3>
        <span className="text-xs text-zinc-500">{rec ? `${rec.alerts} in 30 days` : "none yet"}</span>
      </div>
      <p className="text-[11px] text-zinc-500">{hint}</p>
      {rec ? (
        <>
          {daily ? <Horizon label="Next open" s={rec.night} /> : <Horizon label="By the close" s={rec.eod} />}
          <Horizon label="Next day" s={rec.d1} />
          <Horizon label="5 days" s={rec.d5} />
          {!daily && rec.r ? (
            <div className="text-xs">
              <span className="text-zinc-500">Trade plan: </span>
              <span className={tone(rec.r.avg)}>{signed(rec.r.avg)}R</span>
              <span className="ml-1 text-zinc-600">n={rec.r.n}</span>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function LatestTable({ rows }: { rows: VRow[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Time (ET)</TableHead>
          <TableHead>Stock</TableHead>
          <TableHead>Scan</TableHead>
          <TableHead className="text-right">Price</TableHead>
          <TableHead className="text-right">Stop</TableHead>
          <TableHead className="text-right">Exit</TableHead>
          <TableHead className="text-right">15 min</TableHead>
          <TableHead className="text-right">1 hour</TableHead>
          <TableHead className="text-right">Close</TableHead>
          <TableHead className="text-right">Next day</TableHead>
          <TableHead className="text-right">Plan</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow key={`${r.symbol}-${r.kind}`}>
            <TableCell className="text-xs text-zinc-400">{etTime(r.ts)}</TableCell>
            <TableCell>
              <Link href={`/chart/${r.symbol}`} className="font-mono font-bold text-zinc-100 hover:underline">
                {r.symbol}
              </Link>
            </TableCell>
            <TableCell className="text-xs">
              {r.wide ? <span className="text-sky-400">whole market</span> : <span className="text-zinc-400">5-minute</span>}
              {r.choppy ? <span className="ml-1 text-zinc-600">choppy</span> : null}
            </TableCell>
            <TableCell className="text-right font-mono tabular-nums">
              {money(r.price)}
              {/* the alert's price was the delayed bars': graded from the first trade after it */}
              {r.no_trade_after ? (
                <div className="text-[10px] text-zinc-500">no trade after it</div>
              ) : r.graded_from != null && Math.abs(r.graded_from - r.price) > 1e-9 ? (
                <div className="text-[10px] text-zinc-500" title="Graded from the first trade after the alert">
                  graded from {money(r.graded_from)}
                </div>
              ) : null}
            </TableCell>
            <TableCell className="text-right font-mono tabular-nums text-zinc-400">{money(r.stop)}</TableCell>
            {/* since 12-22 a V is held to the close (no target); older alerts had a 2R target */}
            <TableCell className="text-right font-mono tabular-nums text-zinc-400">
              {r.target != null ? money(r.target) : r.stop != null ? "close" : "--"}
            </TableCell>
            <TableCell className="text-right font-mono tabular-nums"><Result v={r.outcome.m15} /></TableCell>
            <TableCell className="text-right font-mono tabular-nums"><Result v={r.outcome.h1} /></TableCell>
            <TableCell className="text-right font-mono tabular-nums"><Result v={r.outcome.eod} /></TableCell>
            <TableCell className="text-right font-mono tabular-nums"><Result v={r.outcome.d1} /></TableCell>
            <TableCell className="text-right text-xs text-zinc-400">
              {touchLabel(r.outcome.first_touch)}
              {r.outcome.r != null ? <span className={cn("ml-1", tone(r.outcome.r))}>{signed(r.outcome.r)}R</span> : null}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export default function VReversalsPage() {
  const { data, isLoading, isError } = useVReversals(30);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <TrendingUp className="h-5 w-5 text-emerald-400" />
        <h1 className="text-lg font-bold">V-Reversals</h1>
        <span className="text-xs text-zinc-500">sharp drops that are bouncing back, found as they happen</span>
        {data ? (
          <Link
            href="/notifications"
            className={cn(
              "ml-auto rounded-full border px-2 py-0.5 text-xs",
              data.v_only ? "border-emerald-500/40 text-emerald-300" : "border-zinc-700 text-zinc-400",
            )}
          >
            Only V alerts: {data.v_only ? "on" : "off"}
          </Link>
        ) : null}
      </div>

      {isLoading ? (
        <Skeleton className="h-40 w-full" />
      ) : isError || !data ? (
        <div className="rounded-lg border border-zinc-800 p-3 text-xs text-zinc-400">Could not load the V page.</div>
      ) : (
        <>
          <div className="grid gap-3 md:grid-cols-3">
            <RecordCard
              title="5-minute scan"
              hint="About 300 stocks every 5 minutes: a 3%+ drop in the last 90 minutes, back 30% or more. Every V found, sent or not."
              rec={data.record.v_reversal}
            />
            <RecordCard
              title="Whole-market scan"
              hint="The weekly scan's other liquid stocks every 15 minutes, same test. Every V found; only 5%+ drops are sent, at most 8 a day."
              rec={data.record.v_reversal_wide}
            />
            <RecordCard
              title="Daily V bottoms"
              hint="After each close: down 20%+ within 10 sessions, back half or more. No edge in 2025-26 history."
              rec={data.record.v_bottom}
              daily
            />
          </div>

          <section className="space-y-2">
            <h2 className="text-sm font-semibold text-zinc-300">
              {data.day ? `Vs found on ${data.day}, sent or not` : "No intraday Vs yet"}
              {data.latest_count > data.latest.length ? (
                <span className="ml-2 text-xs font-normal text-zinc-500">
                  latest {data.latest.length} of {data.latest_count}
                </span>
              ) : null}
            </h2>
            {data.latest.length ? <LatestTable rows={data.latest} /> : null}
          </section>

          <section className="space-y-2">
            <h2 className="text-sm font-semibold text-zinc-300">
              Daily V bottoms {data.bottoms.date ? `after ${data.bottoms.date}` : ""}
              {data.bottoms.scanned ? (
                <span className="ml-2 text-xs font-normal text-zinc-500">
                  {data.bottoms.count} among {data.bottoms.scanned} liquid stocks
                </span>
              ) : null}
            </h2>
            {data.bottoms.rows.length ? (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Stock</TableHead>
                    <TableHead className="text-right">Close</TableHead>
                    <TableHead className="text-right">Fell</TableHead>
                    <TableHead className="text-right">Over</TableHead>
                    <TableHead className="text-right">Low on</TableHead>
                    <TableHead className="text-right">Won back</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.bottoms.rows.map((r) => (
                    <TableRow key={r.symbol}>
                      <TableCell>
                        <Link href={`/chart/${r.symbol}`} className="font-mono font-bold text-zinc-100 hover:underline">
                          {r.symbol}
                        </Link>
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums">{money(r.close)}</TableCell>
                      <TableCell className="text-right font-mono tabular-nums text-red-400">{r.drop_pct.toFixed(0)}%</TableCell>
                      <TableCell className="text-right text-xs text-zinc-400">
                        {r.days_down} session{r.days_down === 1 ? "" : "s"}
                      </TableCell>
                      <TableCell className="text-right text-xs text-zinc-400">{r.low_date}</TableCell>
                      <TableCell className="text-right font-mono tabular-nums text-emerald-400">{r.won_back_pct}%</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <p className="text-xs text-zinc-500">{data.bottoms.note ?? "None for the latest session."}</p>
            )}
          </section>

          <div className="rounded-lg border bg-zinc-900/40 p-3 text-xs text-zinc-500">
            Every V found is counted here, sent or not (the whole-market scan sends only 5%+ drops, at most 8 a day;
            choppy, muted or contradicting ones are held back too). Results are signed so a positive number means the
            V worked, measured from the price when it was found; when that price was the delayed bars&apos; (no
            live trade in the last 2 minutes), from the first trade after the alert instead. &quot;vs mkt&quot; takes out the market&apos;s share:
            SPY&apos;s move over the same window times the stock&apos;s beta (from its last 60 sessions). What is left
            still holds other shared moves, such as bitcoin&apos;s for crypto stocks, and a beta is only an estimate.
            Each V&apos;s trade plan is a stop at its low, then sell at the close; in a replay of 166 V alerts that
            did better than taking profit at a target. Alerts before Dec 22 had a 2R target and are graded on it.
            &quot;Plan&quot; is how it ended (stop, target or close) and the result in R (the risk from entry to
            stop). Full detail on the{" "}
            <Link href="/scorecard" className="text-cyan-400 hover:underline">
              Scorecard
            </Link>
            . Past results do not predict future ones.
          </div>
        </>
      )}
    </div>
  );
}
