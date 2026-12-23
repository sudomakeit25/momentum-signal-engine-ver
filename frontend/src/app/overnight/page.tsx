"use client";

import { useState } from "react";
import {
  coinMovesLine,
  coinShort,
  fromLabel,
  groupStocks,
  marketMovesLine,
  money,
  ratiosLabel,
  useBtcOpen,
  type BtcOpen as OpenEstimate,
  type OpenGroup,
} from "@/hooks/use-btc-open";
import Link from "next/link";
import { MoonStar } from "lucide-react";
import {
  useOvernightPicks,
  useOvernightScreen,
  useWholeMarket,
  type OvernightSort,
  type WholeMarketSort,
} from "@/hooks/use-gap-stats";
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

const MARKET_SORTS: { key: WholeMarketSort; label: string; hint: string }[] = [
  { key: "typical", label: "Typical night", hint: "the average night without the biggest and smallest 5%, so a few big nights cannot carry it" },
  { key: "t", label: "Clearest vs SPY", hint: "how many standard errors its nights beat SPY's on the same nights" },
  { key: "up", label: "Most up nights", hint: "how many of the last 100 nights it opened above the prior close" },
  { key: "recent", label: "Last 20 nights", hint: "the last 20 nights compounded, after costs" },
  { key: "net100", label: "100 nights", hint: "the last 100 nights compounded, after costs" },
  { key: "avg", label: "Biggest avg night", hint: "the plain average night (bigger moves both ways)" },
];

function shortDate(iso?: string): string {
  if (!iso) return "--";
  const d = new Date(iso.length <= 10 ? `${iso}T12:00:00` : iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

// "Mon, Dec 21, 4:00 PM ET": New York time whatever the browser's zone
function nyTime(iso?: string | null): string {
  if (!iso) return "--";
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : `${d.toLocaleString("en-US", {
        timeZone: "America/New_York",
        weekday: "short",
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      })} ET`;
}

function BtcOpen() {
  const { data, isLoading } = useBtcOpen();
  if (isLoading) return <Skeleton className="h-24 w-full" />;
  if (!data || !data.ok) {
    return (
      <div className="rounded-lg border border-zinc-800 p-3 text-xs text-zinc-400">
        Crypto points to the open: {data?.note ?? "could not load"}
        {data?.retry ? " (checks again every minute)" : ""}
      </div>
    );
  }
  return (
    <>
      <OpenSection data={data} group="crypto" />
      <OpenSection data={data} group="space" />
    </>
  );
}

// One section of GET /btc-open: the coins' stocks ("crypto") or the market's ("space").
function OpenSection({ data, group }: { data: OpenEstimate; group: OpenGroup }) {
  const stocks = groupStocks(data.stocks, group);
  if (stocks.length === 0) return null; // a server from before this section
  const space = group === "space";
  const before = data.phase === "before_open";
  // "Bitcoin +0.44%, ether +2.00%, chip stocks -1.20%" (older servers send only btc), or "The Nasdaq 100 -0.50%"
  const moves = space
    ? marketMovesLine(data.markets)
    : coinMovesLine(
        data.coins ?? { "BTC/USD": { name: "bitcoin", ...(data.btc ?? { at_close: null, now: null, move_pct: null }) } },
        data.chip,
      );
  return (
    <div
      className={cn(
        "space-y-2 rounded-lg border p-4",
        space ? "border-sky-500/30 bg-sky-500/5" : "border-orange-500/30 bg-orange-500/5",
      )}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className={cn("text-sm font-semibold", space ? "text-sky-300" : "text-orange-300")}>
          {space ? "The market points to the open: space stocks" : "Crypto and chips point to the open: bitcoin and ether stocks"}
        </h2>
        <span className="text-xs text-zinc-500">
          {before
            ? moves
              ? `${moves} since the close (${nyTime(data.last_close_at)}); next open ${nyTime(data.next_open_at)}${
                  data.closes_final === false ? "; closing prices not final until about 20 minutes after the close" : ""
                }`
              : space
                ? "The Nasdaq 100 has not traded since the close yet (or its price could not be read)"
                : "Coin prices could not be read right now"
            : "Session open: what the estimate said at 9:30 against the actual open"}
        </span>
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Stock</TableHead>
            {before ? (
              <>
                <TableHead className="text-right">Last close</TableHead>
                <TableHead className="text-right">Estimated open</TableHead>
                <TableHead className="text-right">Range</TableHead>
                <TableHead className="text-right">From</TableHead>
              </>
            ) : (
              <>
                <TableHead className="text-right">Overnight</TableHead>
                <TableHead className="text-right">Said</TableHead>
                <TableHead className="text-right">Opened</TableHead>
              </>
            )}
            <TableHead className="text-right">Ratios</TableHead>
            <TableHead className="text-right">Record, 60 sessions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {stocks.map((s) => (
            <TableRow key={s.symbol}>
              <TableCell>
                <Link href={`/chart/${s.symbol}`} className="font-mono font-bold text-zinc-100 hover:underline">
                  {s.symbol}
                </Link>
              </TableCell>
              {before ? (
                <>
                  <TableCell className="text-right font-mono tabular-nums text-zinc-400">
                    {s.last_close != null ? money(s.last_close) : "--"}
                  </TableCell>
                  <TableCell className={cn("text-right font-mono tabular-nums", tone(s.gap_pct ?? 0))}>
                    {s.open != null && s.gap_pct != null ? `${money(s.open)} (${pct(s.gap_pct, 1)})` : "--"}
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums text-zinc-400">
                    {s.low != null && s.high != null ? `${money(s.low)} to ${money(s.high)}` : "--"}
                  </TableCell>
                  <TableCell
                    className={cn("text-right text-xs", s.method === "own" ? "text-emerald-300" : "text-zinc-400")}
                    title={
                      s.method === "own" && s.model_gap_pct != null
                        ? `${space ? "The market says" : "Its coin and the chip stocks say"} ${pct(s.model_gap_pct, 1)}`
                        : s.coin_part != null
                          ? `${coinShort(s.driver)} ${pct(s.coin_part, 1)}${s.chip_part != null ? `, chips ${pct(s.chip_part, 1)}` : ""}`
                          : undefined
                    }
                  >
                    {s.method ? fromLabel(s) : "--"}
                  </TableCell>
                </>
              ) : (
                <>
                  <TableCell className="text-right font-mono tabular-nums">
                    {s.today
                      ? `${pct(s.today.coin_pct ?? s.today.btc_pct, 2)} ${coinShort(s.driver)}${
                          s.today.chip_pct != null ? `, chips ${pct(s.today.chip_pct, 2)}` : ""
                        }`
                      : "--"}
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">{s.today ? pct(s.today.said_gap_pct, 1) : "--"}</TableCell>
                  <TableCell className={cn("text-right font-mono tabular-nums", tone(s.today?.actual_gap_pct ?? 0))}>
                    {s.today ? pct(s.today.actual_gap_pct, 1) : "--"}
                  </TableCell>
                </>
              )}
              <TableCell className="text-right font-mono tabular-nums text-zinc-400">{ratiosLabel(s)}</TableCell>
              <TableCell className="text-right text-xs text-zinc-400">
                {s.record.same_direction_pct != null
                  ? `right way ${s.record.same_direction_pct.toFixed(0)}% of ${s.record.moved_days}${
                      s.record.inside_pct != null ? ` · in range ${s.record.inside_pct.toFixed(0)}%` : ""
                    } · miss ${s.record.median_miss?.toFixed(1)} pts`
                  : "--"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {space ? (
        <p className="text-xs text-zinc-500">
          Each space stock&apos;s open from the market&apos;s move since the last close: the Nasdaq 100 ETF (QQQ), its latest
          trade outside the session (the feed runs 15 minutes late), at the stock&apos;s own ratio over the last 120
          sessions. From {data.own_from ?? "08:00"} New York time on the morning of the open, a stock that traded in
          the last hour is estimated from its own last trade before the open instead. SpaceX (SPCX) is one of the
          stocks, not their driver: tested alone, it pointed to the others&apos; opens worse than the market did.
          Replayed over March to December 2026: with no estimate the typical miss was 1.5 points; from the market 1.1
          at 4:30 AM and 0.9 at 9 AM; from the stock&apos;s own last trade 0.8 at 9 AM. The range is as wide as nine of
          the fit&apos;s misses in ten at 9:30, widened a little for the hours left; it held 86% to 90% of opens at every
          hour. The record is read as in the section above. Past behaviour, not a forecast.
        </p>
      ) : (
        <p className="text-xs text-zinc-500">
          Each stock&apos;s open from two moves since the last close: its coin&apos;s (bitcoin, or ether for BMNR and SBET)
          and the chip stocks&apos; (the chip ETF SMH: its latest trade outside the session, about 15 minutes old), each at
          the stock&apos;s own ratio over the last 120 sessions. From {data.own_from ?? "08:00"} New York time on the
          morning of the open, a stock that traded in the last hour is estimated from its own last trade before the
          open instead (&quot;its last trade&quot; and its time; the feed runs 15 minutes late), which by then says more than
          either. The range is as wide as nine of its misses in ten at 9:30, widened for the hours left to the open;
          it held 84% to 88% of opens at every hour from 8 PM to 9 AM, March to December 2026. The record replays the
          last 60 sessions at 9:30, each estimated only from the nights before it: &quot;right way&quot; counts the nights
          it called 1% or more, &quot;in range&quot; how often the open fell inside that morning&apos;s 9:30 range (narrower
          than the range shown earlier in the night). Past behaviour, not a forecast.
          {data.built_at ? ` Ratios and records as of ${nyTime(data.built_at)}.` : ""}
        </p>
      )}
    </div>
  );
}

function WholeMarket() {
  const [sort, setSort] = useState<WholeMarketSort>("typical");
  const { data, isLoading, isError } = useWholeMarket(sort);
  const active = MARKET_SORTS.find((s) => s.key === sort);
  const s = data?.summary;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-zinc-500">Rank by</span>
        {MARKET_SORTS.map((m) => (
          <Button key={m.key} size="sm" className="h-7 text-xs" variant={sort === m.key ? "default" : "outline"} onClick={() => setSort(m.key)}>
            {m.label}
          </Button>
        ))}
      </div>
      {active && <p className="text-xs text-zinc-500">Ranked by {active.hint}.</p>}
      {isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : isError || !data || !data.ok ? (
        <div className="rounded-lg border border-zinc-700 bg-zinc-900/50 p-3 text-sm text-zinc-300">
          {data?.note ?? "Could not load the whole-market scan."}
          {data?.retry ? " This page checks again every minute." : ""}
        </div>
      ) : (
        <>
          <p className="text-xs text-zinc-400">
            {s?.liquid ?? "--"} stocks scanned of {s?.stocks_listed ?? "--"} common stocks listed (funds, ETFs, preferreds and
            notes left out), nights through {shortDate(data.through)}, built {shortDate(data.built_at)}
            {data.building ? " (rebuilding now)" : ""}. {s?.passed ?? "--"} pass every check
            {s && s.kept != null && s.passed != null && s.kept < s.passed ? `, the top ${s.kept} by typical night kept` : ""}.
            {s?.batches_failed ? ` ${s.batches_failed} batches of stocks could not be read this time.` : ""}
            {s?.spy
              ? ` SPY: typical night ${pct(s.spy.typical_night, 2)}, ${pct(s.spy.net100, 1)} over 100 nights after costs, up ${s.spy.up} of 100.`
              : ""}
          </p>
          {s?.t2 != null && s.chance_t2 != null && (
            <p className={cn("text-xs", s.t2 <= s.chance_t2 ? "text-amber-400" : "text-zinc-400")}>
              Chance check: {s.t2} stocks beat SPY by 2 or more standard errors, where luck alone gives about {s.chance_t2}; {s.t3}{" "}
              by 3 or more, where luck gives about {s.chance_t3}.
              {s.t2 <= s.chance_t2
                ? " No more than luck would produce, so treat this as a list to watch, not proof."
                : " More than luck alone would produce."}
            </p>
          )}
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Stock</TableHead>
                <TableHead className="text-right">Price</TableHead>
                <TableHead className="text-right">$M a day</TableHead>
                <TableHead className="text-right">Typical night</TableHead>
                <TableHead className="text-right">Avg night</TableHead>
                <TableHead className="text-right">1st / 2nd half</TableHead>
                <TableHead className="text-right">Up of 100</TableHead>
                <TableHead className="text-right">100 nights after costs</TableHead>
                <TableHead className="text-right">Last 20 after costs</TableHead>
                <TableHead className="text-right">vs SPY</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.rows.map((r) => (
                <TableRow key={r.symbol}>
                  <TableCell>
                    <Link href={`/chart/${r.symbol}`} className="font-mono font-bold text-zinc-100 hover:underline">
                      {r.symbol}
                    </Link>
                    <div className="max-w-[14rem] truncate text-[11px] text-zinc-500" title={r.name}>
                      {r.name}
                    </div>
                    <div className="flex flex-wrap gap-1 text-[10px]">
                      {r.adr && (
                        <span className="rounded bg-zinc-800 px-1 text-zinc-300" title="A foreign company: its home market trades while the US is closed, and the open catches up">
                          ADR
                        </span>
                      )}
                      {r.few_nights && <span className="rounded bg-amber-500/15 px-1 text-amber-400">few big nights</span>}
                      {r.fading && <span className="rounded bg-amber-500/15 px-1 text-amber-400">fading</span>}
                    </div>
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">${r.price.toFixed(2)}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums text-zinc-400">{r.dollar_volume_m.toFixed(0)}</TableCell>
                  <TableCell className={cn("text-right font-mono tabular-nums", tone(r.typical_night))}>{pct(r.typical_night, 2)}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums text-zinc-300">{pct(r.avg_night, 2)}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums text-zinc-400">
                    {pct(r.first_half, 2)} / {pct(r.second_half, 2)}
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">{r.up}</TableCell>
                  <TableCell className={cn("text-right font-mono tabular-nums", tone(r.net100))}>{pct(r.net100, 1)}</TableCell>
                  <TableCell className={cn("text-right font-mono tabular-nums", tone(r.net20))}>{pct(r.net20, 1)}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums text-zinc-400">{r.t == null ? "--" : r.t.toFixed(1)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <p className="text-xs text-zinc-500">
            {data.rules}{" "}
            {data.cost_bp != null && data.night_cost != null
              ? `After costs: ${data.cost_bp}bp on each buy and sell, ${data.night_cost.toFixed(2)}% a night. `
              : ""}
            &quot;vs SPY&quot; is in standard errors; ADR marks a foreign company, whose home market trades while the US is closed.{" "}
            {data.note}
          </p>
        </>
      )}
    </div>
  );
}

export default function OvernightPage() {
  const [tab, setTab] = useState<"list" | "market">("list");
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

      <BtcOpen />

      <div className="flex gap-2 border-b border-zinc-800 pb-2">
        <Button size="sm" className="h-7 text-xs" variant={tab === "list" ? "default" : "ghost"} onClick={() => setTab("list")}>
          The app&apos;s stock list
        </Button>
        <Button size="sm" className="h-7 text-xs" variant={tab === "market" ? "default" : "ghost"} onClick={() => setTab("market")}>
          Whole market (weekly)
        </Button>
      </div>

      {tab === "market" ? (
        <WholeMarket />
      ) : (
        <>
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
        </>
      )}
    </div>
  );
}
