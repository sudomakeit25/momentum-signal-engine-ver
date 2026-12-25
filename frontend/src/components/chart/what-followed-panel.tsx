"use client";

import {
  useWhatFollowed, type FollowedCheck, type FollowedOutcome, type WhatFollowed,
} from "@/hooks/use-what-followed";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import {
  COIN_STOCKS, againstUsualText, coinMoveText, groupName, groupRange, shareWithRange, signed, verdictClass,
  verdictText,
} from "@/lib/what-followed-format";

function day(iso: string): string {
  return new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, {
    weekday: "short", month: "short", day: "numeric", year: "numeric",
  });
}

function tone(v: number | null | undefined): string {
  if (v == null || v === 0) return "text-zinc-400";
  return v > 0 ? "text-emerald-400" : "text-red-400";
}

/** The four number cells of a row; a row with too few cases says so instead of giving odds. */
function OutcomeCells({ o }: { o: FollowedOutcome }) {
  if (!o.enough) {
    return (
      <>
        <TableCell className="text-right tabular-nums text-zinc-500">{o.cases}</TableCell>
        <TableCell colSpan={3} className="text-right text-xs text-zinc-600">
          too few cases for odds
        </TableCell>
      </>
    );
  }
  return (
    <>
      <TableCell className="text-right tabular-nums text-zinc-400">{o.cases}</TableCell>
      <TableCell className="text-right tabular-nums text-zinc-200">
        {shareWithRange(o.green_pct, o.green_low, o.green_high)}
      </TableCell>
      <TableCell className={cn("text-right tabular-nums", tone(o.avg_next))}>
        {o.avg_next == null ? "--" : signed(o.avg_next, 2)}
      </TableCell>
      <TableCell className={cn("text-right tabular-nums", tone(o.avg_5))}>
        {o.avg_5 == null ? "--" : signed(o.avg_5, 2)}
      </TableCell>
    </>
  );
}

function Check({ c, coinName, bucket }: {
  c: FollowedCheck | null | undefined; coinName: string; bucket: string | null;
}) {
  if (!c) {
    return (
      <p className="text-xs text-zinc-500">
        There is too little history to check these groups on days they had not seen, so nothing here says
        whether they tell anything.
      </p>
    );
  }
  const verdicts = [c.verdict_groups, c.verdict_with_coin].filter(Boolean);
  // Good news needs a "better" and no "worse": with the groups worse and the
  // coin's split better, "the table has told something" would cover the five
  // group rows that did worse.
  const good = verdicts.includes("better") && !verdicts.includes("worse");
  const mixed = verdicts.includes("better") && verdicts.includes("worse");
  // The verdicts are over all sessions together, and one group is a tenth of
  // them: an effect in the deep falls alone cannot move them. So the group
  // the stock is in now is also shown by its own checked days.
  const found = c.by_group?.find((g) => g.bucket === bucket && g.sessions > 0);
  // only a record whose sentence can be written: the closing line must not speak of a group nothing was said about
  const mine = found && found.green_pct != null && found.usual_pct != null ? found : undefined;
  const stoodOut = mine?.against_usual === "above" || mine?.against_usual === "below";
  const lean = (n: number, pct: number | null, way: string) =>
    n === 0 || pct == null
      ? `the odds never leaned ${way} by ${c.lean_points} points`
      : `on the ${n} sessions the odds leaned ${way} by ${c.lean_points} points or more the next day was green ${pct.toFixed(0)}% of the time`;
  return (
    <div className="space-y-1 rounded border border-zinc-800 bg-zinc-900/60 p-3 text-xs text-zinc-400">
      <div className="font-medium text-zinc-300">Did it tell anything on days it had not seen?</div>
      <p>
        Checked on the last {c.sessions} sessions ({day(c.from)} to {day(c.to)}), each one from the sessions
        before it only. For calling a green next day, over all those sessions together, the groups{" "}
        {c.verdict_groups ? (
          <>
            did <span className={verdictClass(c.verdict_groups)}>{verdictText(c.verdict_groups)}</span>
          </>
        ) : (
          "could not be compared with"
        )}{" "}
        the stock&apos;s plain share of green days
        {c.verdict_with_coin ? (
          <>
            ; with {coinName}&apos;s move added they did{" "}
            <span className={verdictClass(c.verdict_with_coin)}>{verdictText(c.verdict_with_coin)}</span> it
          </>
        ) : null}
        .
      </p>
      <p>
        Of those sessions {c.green_pct.toFixed(0)}% were followed by a green day;{" "}
        {lean(c.leaned_up.sessions, c.leaned_up.green_pct, "up")}, and{" "}
        {lean(c.leaned_down.sessions, c.leaned_down.green_pct, "down")}.
      </p>
      {mine && mine.green_pct != null && mine.usual_pct != null && (
        <p>
          {mine.sessions} of those sessions were in the group the stock is in now (
          {groupName(mine.bucket).toLowerCase()}, as it was cut at the time): the next day was green{" "}
          <span className="text-zinc-200">
            {shareWithRange(mine.green_pct, mine.green_low ?? undefined, mine.green_high ?? undefined)}
          </span>{" "}
          of the time, against a usual {mine.usual_pct.toFixed(0)}% on those days:{" "}
          <span className={stoodOut ? "text-zinc-200" : undefined}>
            {againstUsualText(mine.against_usual, c.min_group_sessions ?? 20)}
          </span>
          .
        </p>
      )}
      <p className={good ? "text-zinc-300" : "text-amber-400"}>
        {good
          ? "So the table has told something on days it had not seen. It is still what happened before, not a forecast."
          : mixed
            ? // before the group's line: "did not beat the plain share" under a green "better than" contradicted it
              "The two disagree, so read the table as a description of the past, not as a signal."
            : stoodOut
              ? "This group's own days stood out, though over all sessions together the groups did not beat the plain share. One group in twenty stands out by chance, so treat it as a lead to watch, not a signal."
              : "So read the table as a description of the past, not as a signal."}
      </p>
    </div>
  );
}

function Card({ d }: { d: WhatFollowed }) {
  const coinName = d.coin_name ?? "its coin";
  const latest = d.latest;
  const cuts = d.cuts;
  const rows = d.rows ?? [];
  const line = d.coin_move ?? 3;
  const coinKnown = (d.coin_sessions ?? 0) > 0;
  if (!latest || !cuts || !d.usual) return null;
  return (
    <>
      <p className="text-xs text-zinc-400">
        At the close on {day(latest.date)}: <span className="text-zinc-200">{d.symbol}</span>{" "}
        <span className={cn("tabular-nums", tone(latest.change_pct))}>{signed(latest.change_pct)}</span> over{" "}
        {d.window} sessions (<span className="text-zinc-200">{groupName(latest.bucket).toLowerCase()}</span>);{" "}
        {latest.coin_change_pct == null ? (
          <>{coinName}&apos;s move over the same hours is not known.</>
        ) : (
          <>
            {coinName}{" "}
            <span className={cn("tabular-nums", tone(latest.coin_change_pct))}>{signed(latest.coin_change_pct)}</span>{" "}
            over the same hours.
          </>
        )}
      </p>

      <Check c={d.check} coinName={coinName} bucket={latest.bucket} />

      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>After a {d.window}-session change of</TableHead>
              <TableHead className="text-right">Cases</TableHead>
              {/* past tense: these are what happened after such days before, not odds for tomorrow */}
              <TableHead className="text-right">Next day was green</TableHead>
              <TableHead className="text-right">Next day averaged</TableHead>
              <TableHead className="text-right">Next {d.horizon_long} days averaged</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow>
              <TableCell className="text-xs text-zinc-400">Any day (its usual)</TableCell>
              <OutcomeCells o={d.usual} />
            </TableRow>
            {rows.map((r) => {
              const now = r.bucket === latest.bucket;
              // the coin's split is shown where it is being read (the group the stock is in now)
              // and for deep falls, which the card was asked for
              // (not at all when the coin's price could not be read: six rows of "0 cases" say nothing)
              const split = coinKnown && (now || r.bucket === "deep_fall");
              return [
                <TableRow key={r.bucket} className={now ? "bg-cyan-500/5" : undefined}>
                  <TableCell className="whitespace-nowrap text-xs">
                    <span className="text-zinc-200">{groupName(r.bucket)}</span>{" "}
                    <span className="text-zinc-500">{groupRange(r.bucket, cuts)}</span>
                    {now && <span className="ml-1 text-[10px] text-cyan-400">now</span>}
                  </TableCell>
                  <OutcomeCells o={r} />
                </TableRow>,
                ...(split
                  ? r.by_coin.map((c) => {
                      const here = now && c.coin === latest.coin;
                      return (
                        <TableRow key={`${r.bucket}-${c.coin}`} className={here ? "bg-cyan-500/10" : undefined}>
                          <TableCell className="whitespace-nowrap pl-6 text-xs text-zinc-500">
                            with {coinMoveText(c.coin, coinName, line)}
                            {here && <span className="ml-1 text-[10px] text-cyan-400">now</span>}
                          </TableCell>
                          <OutcomeCells o={c} />
                        </TableRow>
                      );
                    })
                  : []),
              ];
            })}
          </TableBody>
        </Table>
      </div>

      {!coinKnown && (
        <p className="text-xs text-amber-400">
          {coinName}&apos;s price at the stock&apos;s closes could not be read, so the split by its move is not shown.
        </p>
      )}

      <p className="text-[11px] text-zinc-600">
        A green day is one that closed above the close before it. {d.sessions} sessions from{" "}
        {d.first_date ? day(d.first_date) : "the start of its history"}; {coinName}&apos;s price is known for{" "}
        {d.coin_sessions} of them and is read at the stock&apos;s close (13:00 on an early close). The groups are
        cut from the stock&apos;s own history of {d.window}-session changes: the lowest tenth, the next fifth, the
        middle two fifths, the next fifth and the highest tenth. A row with fewer than {d.min_cases} cases gives no
        odds. The figures in brackets are the range the share plausibly lies in. {d.horizon_long}-day results
        overlap (one fall is counted on each of its days). None of this knows about news or earnings; it describes
        what the price did and is not advice.
      </p>
    </>
  );
}

export function WhatFollowedPanel({ symbol }: { symbol: string }) {
  // The card is for the stocks that follow a coin. For any other nothing is
  // drawn and nothing is asked: the list is the server's (a test keeps the two equal).
  const covered = COIN_STOCKS.includes(symbol.toUpperCase());
  const { data, isLoading, isError, error, refetch, isFetching } = useWhatFollowed(covered ? symbol : "");
  if (!covered) return null;

  return (
    <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/30 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-300">What followed days like this one</h2>
        <span className="text-xs text-zinc-500">
          {data?.coin_name ? `${symbol.toUpperCase()} and ${data.coin_name}` : "past frequencies"}
        </span>
      </div>

      {isLoading ? (
        <Skeleton className="h-48 w-full bg-zinc-800" />
      ) : !data ? (
        // a failed request with nothing to show (with an earlier answer in hand the card stays, below)
        <div className="flex items-center gap-3">
          <p className="text-sm text-red-400">Could not load what followed days like this one.</p>
          <Button variant="outline" size="sm" className="h-7 text-xs" disabled={isFetching} onClick={() => refetch()}>
            Try again
          </Button>
        </div>
      ) : !data.covered ? (
        <p className="text-sm text-zinc-500">The server does not have this card for {symbol.toUpperCase()}.</p>
      ) : !data.ok ? (
        <div className="flex items-center gap-3">
          <p className="text-sm text-zinc-500">{data.note ?? "Not available just now."}</p>
          {/* not for "not enough history": asking again cannot lengthen it */}
          {data.retry !== false && (
            <Button variant="outline" size="sm" className="h-7 text-xs" disabled={isFetching} onClick={() => refetch()}>
              Try again
            </Button>
          )}
        </div>
      ) : (
        <>
          {isError && (
            <p className="text-xs text-amber-400">
              Not refreshed: {(error as Error | null)?.message ?? "the request failed"}. Showing the last answer.
            </p>
          )}
          <Card d={data} />
        </>
      )}
    </div>
  );
}
