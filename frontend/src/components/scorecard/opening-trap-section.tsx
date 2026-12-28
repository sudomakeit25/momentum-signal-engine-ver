"use client";

import Link from "next/link";
import { useOpeningTrap, whole, type OpeningTrap, type TrapStats, type TrapTest } from "@/hooks/use-opening-trap";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { num, percent, shortDate, signed } from "@/lib/vix";

const WAY_OUT = { goal: "goal", stop: "stop", time: "time up" } as const;
const HEAD = "h-8 text-right text-xs text-zinc-500";
const CELL = "py-1.5 text-right text-xs tabular-nums";
const WIDE = "hidden sm:table-cell"; // with it the averages do not fit on a phone

const tone = (pct: number) => (pct > 0 ? "text-emerald-400" : pct < 0 ? "text-red-400" : "text-zinc-400");
const dollars = (price: number) => `$${num(price, price < 1 ? 4 : 2)}`; // a cent is 2% of a $0.50 stock

/** "3 coin stocks (BTBT, BTDR and WULF)" */
function theStocks({ stocks }: OpeningTrap): string {
  return `${stocks.length} coin stocks (${stocks.slice(0, -1).join(", ")} and ${stocks[stocks.length - 1]})`;
}

/** "Dec 28, 2026", "Dec 28 to Dec 30, 2026" or "Dec 28, 2026 to Jan 4, 2027" */
function theDays(from: string, to: string): string {
  return from === to ? shortDate(to, true) : `${shortDate(from, from.slice(0, 4) !== to.slice(0, 4))} to ${shortDate(to, true)}`;
}

/** "the session of Dec 28" or "3 sessions, Dec 28 to Dec 30" */
function theSessions(days: string[]): string {
  const first = shortDate(days[0]);
  return days.length === 1 ? `the session of ${first}` : `${days.length} sessions, ${first} to ${shortDate(days[days.length - 1])}`;
}

/** What the long test says of it, and so of the short one, for which it was picked. */
function finding(long: TrapTest, short: TrapTest): string {
  const { n, avg_pct, give_pct } = long.all;
  return `It does not work. From ${theDays(long.from, long.to)} it made ${signed(avg_pct)} a trade, give or take ${percent(give_pct, 2)}, over ${num(n)} trades, and that is before costs. The ${signed(short.all.avg_pct)} of the ${short.sessions} sessions after that (${theDays(short.from, short.to)}), the reason it is here, was most likely luck.`;
}

/** How the live sessions do by now. The bar was set before the first of them. */
function verdict(d: OpeningTrap): string {
  const costs = `above ${percent(d.costs_pct, 1)} to cover costs`;
  if (!d.judged)
    return `Live: ${d.sessions} of ${d.needed} sessions. After ${d.needed} they are judged once, and pass if their average is above zero by more than its give or take, and ${costs}.`;
  const { holds, avg_pct, give_pct } = d.judged;
  const judged = `Judged on the first ${d.needed} live sessions: they ${holds ? "pass" : "do not pass"}`;
  if (give_pct === null) return `${judged}, with too few trades to judge by.`;
  const luck = holds && d.long ? ` In the long test ${percent(d.long.pass_pct)} of all stretches of ${d.needed} sessions pass too, by luck, so this alone does not show that it works.` : "";
  return `${judged}. Their average was ${signed(avg_pct)}, give or take ${percent(give_pct, 2)}. It had to be above zero by more than that, and ${costs}.${luck}`;
}

function Row({ name, stats, picked }: { name: string; stats: TrapStats | null; picked?: boolean }) {
  // colored only where chance alone would hardly make it, and never where the setup was picked for it
  const sure = !picked && stats !== null && stats.give_pct !== null && Math.abs(stats.avg_pct) > stats.give_pct;
  return (
    <TableRow className="border-zinc-800/60" data-part="stats">
      <TableCell className="py-1.5 text-xs">{name}</TableCell>
      {stats ? (
        <>
          <TableCell className={CELL}>{num(stats.n)}</TableCell>
          <TableCell className={CELL}>{percent(stats.won_pct)}</TableCell>
          <TableCell className={cn(CELL, tone(sure ? stats.avg_pct : 0))}>{signed(stats.avg_pct)}</TableCell>
          <TableCell className={cn(CELL, "whitespace-nowrap")}>{stats.give_pct === null ? "too few" : percent(stats.give_pct, 2)}</TableCell>
          <TableCell className={cn(CELL, WIDE, "whitespace-nowrap")} data-part="ways">
            {num(stats.goal)} / {num(stats.stop)} / {num(stats.time)}
          </TableCell>
        </>
      ) : (
        <TableCell colSpan={5} className="py-1.5 text-right text-xs text-zinc-500">
          no trade yet
        </TableCell>
      )}
    </TableRow>
  );
}

function Part({ title }: { title: string }) {
  return (
    <TableRow className="border-0 hover:bg-transparent" data-part="title">
      <TableCell colSpan={6} className="pb-0.5 pt-3 text-xs text-zinc-500">
        {title}
      </TableCell>
    </TableRow>
  );
}

function Results({ d }: { d: OpeningTrap }) {
  const all = `All ${d.stocks.length} stocks`;
  const { tested, long } = d;
  return (
    <Table>
      <TableHeader>
        <TableRow className="border-zinc-800">
          <TableHead className="h-8 text-xs text-zinc-500" />
          <TableHead className={HEAD}>Trades</TableHead>
          <TableHead className={HEAD}>Won</TableHead>
          <TableHead className={HEAD}>Average</TableHead>
          <TableHead className={HEAD}>Give or take</TableHead>
          <TableHead className={cn(HEAD, WIDE)} data-part="ways">
            Goal / stop / time up
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {d.ok && (
          <>
            <Part title={d.latest ? `Live: ${theDays(d.since, d.latest)}` : `Live, from ${shortDate(d.since, true)}`} />
            <Row name={all} stats={d.all} />
            <Row name="CLSK" stats={d.clsk} />
          </>
        )}
        {long && (
          <>
            <Part title={`Long test: ${theDays(long.from, long.to)}`} />
            <Row name={all} stats={long.all} />
            <Row name="CLSK" stats={long.clsk} />
          </>
        )}
        <Part title={`Short test: ${theDays(tested.from, tested.to)}`} />
        <Row name={all} stats={tested.all} picked />
        <Row name="CLSK" stats={tested.clsk} picked />
      </TableBody>
    </Table>
  );
}

function Trades({ d }: { d: OpeningTrap }) {
  return (
    <Table>
      <TableHeader>
        <TableRow className="border-zinc-800">
          <TableHead className="h-8 text-xs text-zinc-500">Latest trades</TableHead>
          <TableHead className="h-8 text-xs text-zinc-500">Stock</TableHead>
          <TableHead className="h-8 text-xs text-zinc-500">Side</TableHead>
          <TableHead className={HEAD}>Result</TableHead>
          <TableHead className={HEAD}>In</TableHead>
          <TableHead className={HEAD}>Out</TableHead>
          <TableHead className={HEAD}>Stop</TableHead>
          <TableHead className={HEAD}>Goal</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {d.trades.map((t) => (
          <TableRow key={`${t.day} ${t.symbol}`} className="border-zinc-800/60" data-part="trade">
            <TableCell className="whitespace-nowrap py-1.5 text-xs text-zinc-500">{shortDate(t.day)}</TableCell>
            <TableCell className="py-1.5 text-xs">
              <Link href={`/chart/${t.symbol}`} className="font-medium hover:underline">
                {t.symbol}
              </Link>
            </TableCell>
            <TableCell className="whitespace-nowrap py-1.5 text-xs">{t.up ? "bought" : "sold short"}</TableCell>
            <TableCell className={cn(CELL, tone(t.pct))}>{signed(t.pct)}</TableCell>
            <TableCell className={cn(CELL, "whitespace-nowrap")}>
              {dollars(t.price)} at {t.in}
            </TableCell>
            <TableCell className={cn(CELL, "whitespace-nowrap")}>
              {dollars(t.exit)} at {t.out}, {WAY_OUT[t.how]}
            </TableCell>
            <TableCell className={CELL}>{dollars(t.stop)}</TableCell>
            <TableCell className={CELL}>{dollars(t.goal)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** One setup followed on paper: what it is, what the tests on past prices said, and how it does since it is followed. */
export function OpeningTrapSection() {
  const { data, isLoading } = useOpeningTrap();
  return (
    <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/30 p-4" data-part="opening-trap">
      <h2 className="text-sm font-semibold">Opening trap, on paper</h2>
      {isLoading ? (
        <Skeleton className="h-32 w-full bg-zinc-800" />
      ) : !data ? (
        <p className="text-sm text-red-400">Could not load the opening trap. It is asked for again every minute.</p>
      ) : (
        <>
          <p className="text-xs text-zinc-400" data-part="rule">
            The idea: right after the open the price makes a false move, traps those who follow it, and turns back. A stock falls in its first 15 minutes, drops below that low, and a 5-minute bar then closes back above it: the
            rule buys there, until 10:50. It sells at the high of those 15 minutes, gives up at the lowest price reached, and
            is out by 11:00 New York time. After a rise it does the reverse and sells short. Those 15 minutes have to span at
            least a quarter of the stock&apos;s usual day, and there is at most one trade a stock and day.
          </p>
          {data.long && (
            <p className="text-sm text-amber-300/90" data-part="finding">
              {finding(data.long, data.tested)}
            </p>
          )}
          <p className="text-xs text-zinc-500" data-part="paper">
            Followed on paper for {theStocks(data)}: no alert is sent and nothing is traded. No session from{" "}
            {shortDate(data.since)} on was in a test. Each one is worked out soon after 11:30 New York time, for about a year.
          </p>
          <p className="text-sm text-zinc-200" data-part="verdict">
            {data.ok ? verdict(data) : "The live record cannot be read right now. It is asked for again every minute."}
          </p>
          {!whole(data) && data.ok && (
            <p className="text-xs text-amber-300/90" data-part="waiting">
              {data.waiting === null
                ? "The exchange's calendar cannot be read right now, so a session may be missing here. It is tried again every few minutes."
                : `Still to be worked out: ${theSessions(data.waiting)}. A morning whose prices cannot be read is tried again every half hour.`}
            </p>
          )}
          <Results d={data} />
          {data.trades.length > 0 && <Trades d={data} />}
          <p className="text-xs text-zinc-500" data-part="note">
            Averages are per trade, before costs. One smaller than its give or take can be chance alone, and so can those of the
            short test, since the setup was picked for them. In the long test each stock counts from its listing on. When one bar
            reaches both the stop and the goal, the stop counts. Past results do not predict future ones.
          </p>
        </>
      )}
    </div>
  );
}
