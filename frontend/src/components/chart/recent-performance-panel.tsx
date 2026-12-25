"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRecentPerformance, type RecentPerformance } from "@/hooks/use-recent-performance";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { barBox, barScale, blockText, turnsText, zeroLinePct } from "@/lib/recent-performance-graph";

// How many sessions the table shows. The server takes up to 40
// (recent_performance.MAX_SESSIONS).
const WINDOWS = [10, 20, 30, 40];
const DEFAULT_WINDOW = 10;
const STORED_WINDOW = "mse-recent-performance-sessions";

/** The size chosen last time in this browser, or null. */
function storedWindow(): number | null {
  try {
    // exactly what this page writes ("40"), nothing that merely converts to it ("40.0", "2e1")
    const kept = window.localStorage.getItem(STORED_WINDOW);
    return WINDOWS.find((n) => String(n) === kept) ?? null;
  } catch {
    return null;                                  // storage blocked: the default is used
  }
}

function pct(v: number | null, digits = 2): string {
  if (v == null) return "--";
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%`;
}

function tone(v: number | null): string {
  if (v == null || v === 0) return "text-zinc-400";
  return v > 0 ? "text-emerald-400" : "text-red-400";
}

function day(iso: string): string {
  return new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, {
    weekday: "short", month: "short", day: "numeric",
  });
}

function shortDay(iso: string): string {
  return new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function volume(v: number | null): string {
  if (v == null) return "--";
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(0)}K`;
  return String(v);
}

function groupName(g: string | null): string {
  if (!g) return "the market";
  if (g === "custom") return "your picks";
  return g.replace(/_/g, " ");
}

function Summary({ d }: { d: RecentPerformance }) {
  return (
    <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
      <div>
        <div className="text-zinc-500">Change over {d.sessions} sessions</div>
        <div className={cn("text-lg font-semibold tabular-nums", tone(d.change_pct))}>{pct(d.change_pct)}</div>
        <div className="text-zinc-500">
          ${d.base_close.toFixed(2)} to ${d.last_close.toFixed(2)}
        </div>
      </div>
      <div>
        <div className="text-zinc-500">Range in the window</div>
        <div className="tabular-nums text-zinc-200">
          ${d.low.toFixed(2)} to ${d.high.toFixed(2)}
        </div>
        <div className="text-zinc-500">
          {d.range_pos == null ? "no range" : `now ${d.range_pos.toFixed(0)}% of the way up`}
        </div>
      </div>
      <div>
        <div className="text-zinc-500">Up and down days</div>
        <div className="tabular-nums text-zinc-200">
          {d.up_days} up, {d.down_days} down
        </div>
        <div className="text-zinc-500">
          best {pct(d.best_day?.change_pct ?? null, 1)}, worst {pct(d.worst_day?.change_pct ?? null, 1)}
        </div>
      </div>
      <div>
        <div className="text-zinc-500">Average daily move</div>
        <div className="tabular-nums text-zinc-200">
          {d.avg_abs_move == null ? "--" : `${d.avg_abs_move.toFixed(2)}%`}
        </div>
        <div className="text-zinc-500">
          {d.typical_move == null ? "no earlier history" : `normal for it: ${d.typical_move.toFixed(2)}%`}
        </div>
      </div>
    </div>
  );
}

const RUN_TONE: Record<string, string> = {
  green: "bg-emerald-500/20 text-emerald-300",
  red: "bg-red-500/20 text-red-300",
};

/** The table's days as bars, oldest on the left, with the runs of green and
 *  red days counted in a strip underneath. */
function DayGraph({ d }: { d: RecentPerformance }) {
  const rows = d.rows;                                      // oldest first
  if (rows.length === 0) return null;
  const scale = barScale(rows.map((r) => r.change_pct));
  const zero = zeroLinePct(scale);
  const newest = rows.length - 1;
  const lines = d.turns ? turnsText(d.turns, rows.length, shortDay) : [];
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-xs text-zinc-500">
        <span>
          Each day&apos;s change, {day(rows[0].date)} to {day(rows[newest].date)}, oldest on the left
        </span>
        <span className="flex items-center gap-3">
          <span className="flex items-center gap-1">
            <span className="h-2 w-2 rounded-sm bg-emerald-500" />
            closed up
          </span>
          <span className="flex items-center gap-1">
            <span className="h-2 w-2 rounded-sm bg-red-500" />
            closed down
          </span>
        </span>
      </div>

      <div className="flex">
        {/* the scale: the largest rise, zero, the largest fall */}
        <div className="relative mr-2 h-28 w-11 shrink-0 text-right text-[10px] tabular-nums leading-none text-zinc-500">
          {scale.up > 0 && zero >= 15 && <span className="absolute right-0 top-0">{pct(scale.up, 1)}</span>}
          <span
            className={cn("absolute right-0", zero < 5 ? "top-0" : zero > 95 ? "bottom-0" : "-translate-y-1/2")}
            style={zero < 5 || zero > 95 ? undefined : { top: `${zero}%` }}
          >
            0%
          </span>
          {scale.down > 0 && zero <= 85 && <span className="absolute bottom-0 right-0">{pct(-scale.down, 1)}</span>}
        </div>

        <div className="min-w-0 flex-1">
          <div
            className="relative flex h-28"
            role="img"
            aria-label={`Daily change over ${rows.length} sessions: ${d.up_days} up, ${d.down_days} down.`}
          >
            <div
              className="pointer-events-none absolute inset-x-0 border-t border-zinc-700"
              style={{ top: `${zero}%` }}
            />
            {rows.map((r, i) => {
              const box = barBox(r.change_pct, scale);
              const forming = i === newest && d.in_progress;
              return (
                <div
                  key={r.date}
                  className="relative h-full min-w-0 flex-1"
                  title={`${day(r.date)}: ${pct(r.change_pct)}, close $${r.close.toFixed(2)}${r.big ? ", big day" : ""}${forming ? ", still forming" : ""}`}
                >
                  {box ? (
                    <div
                      className={cn(
                        "absolute inset-x-px min-h-[2px] rounded-sm",
                        box.side === "up" ? "bg-emerald-500" : "bg-red-500",
                        r.big && "ring-1 ring-inset ring-amber-300",
                        forming && "opacity-60"
                      )}
                      style={
                        box.side === "up"
                          ? { bottom: `${box.fromEdgePct}%`, height: `${box.heightPct}%` }
                          : { top: `${box.fromEdgePct}%`, height: `${box.heightPct}%` }
                      }
                    />
                  ) : r.change_pct === 0 ? (
                    // closed level: a mark on the zero line
                    <div
                      className="absolute inset-x-px h-0.5 -translate-y-1/2 bg-zinc-500"
                      style={{ top: `${zero}%` }}
                    />
                  ) : null}
                </div>
              );
            })}
          </div>

          {d.turns && d.turns.blocks.length > 0 && (
            // one block per run, as wide as its days, so it lines up with the bars above
            <div className="mt-1 flex h-5">
              {d.turns.blocks.map((b) => (
                <div
                  key={b.start}
                  className="min-w-0 px-px"
                  style={{ flex: `${b.days} 1 0%` }}
                  title={blockText(b, shortDay)}
                >
                  <div
                    className={cn(
                      "flex h-full items-center justify-center overflow-hidden rounded-sm text-[10px] tabular-nums leading-none",
                      RUN_TONE[b.colour] ?? "bg-zinc-700/30 text-zinc-500"
                    )}
                  >
                    {b.colour === "green" || b.colour === "red" ? b.days : ""}
                  </div>
                </div>
              ))}
            </div>
          )}

          {rows.length <= 20 && (
            // the day of the month under each bar, where there is room for it:
            // always for 10 bars, and for 20 on anything wider than a phone
            <div
              className={cn(
                "mt-1 text-[10px] tabular-nums leading-none text-zinc-600",
                rows.length <= 10 ? "flex" : "hidden sm:flex"
              )}
            >
              {rows.map((r) => (
                <span key={r.date} className="min-w-0 flex-1 text-center">
                  {r.date.slice(8, 10).replace(/^0/, "")}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>

      {lines.length > 0 && (
        <p className="text-xs text-zinc-400">
          {lines.join(" ")}
          {d.in_progress ? " Today's bar is still forming, so its colour can change." : ""}
        </p>
      )}
      <p className="text-[11px] text-zinc-600">
        A green day closed above the close before it; a red day, below it.
        {d.turns ? " The strip under the bars counts the days in each run." : ""}
        {rows.some((r) => r.big) ? " A bar with an amber edge is a big day." : ""}
      </p>
    </div>
  );
}

export function RecentPerformancePanel({ symbol }: { symbol: string }) {
  const [sessions, setSessions] = useState(DEFAULT_WINDOW);
  // The size chosen last time, read once the page is in the browser (the
  // server draws the default, so reading it while drawing would not match).
  // Nothing is asked for until it has been read: asking at once fetched the
  // 10-row table and then the remembered one, on every chart opened.
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const kept = storedWindow();
    if (kept != null) setSessions(kept);
    setReady(true);
  }, []);
  const choose = (n: number) => {
    setSessions(n);
    try {
      window.localStorage.setItem(STORED_WINDOW, String(n));
    } catch {
      /* storage blocked: the choice lasts for this visit */
    }
  };
  const { data, isLoading: loadingData, isError, error } = useRecentPerformance(ready ? symbol : "", sessions);
  const isLoading = loadingData || !ready;

  return (
    <div className="space-y-4 rounded-lg border border-zinc-800 bg-zinc-900/30 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-300">Recent performance</h2>
        <div className="flex items-center gap-1">
          <span className="mr-1 text-xs text-zinc-500">Sessions</span>
          {WINDOWS.map((n) => (
            <Button
              key={n}
              variant={sessions === n ? "default" : "outline"}
              size="sm"
              className="h-7 text-xs"
              onClick={() => choose(n)}
            >
              {n}
            </Button>
          ))}
        </div>
      </div>

      {isLoading ? (
        <Skeleton className="h-48 w-full bg-zinc-800" />
      ) : !data ? (
        // a failed request with nothing to show (with an earlier answer in hand the table stays, below)
        <p className="text-sm text-red-400">Could not load recent performance.</p>
      ) : !data.data_ok ? (
        <p className="text-sm text-zinc-500">{data.note ?? "No data."}</p>
      ) : (
        <>
          {/* a refresh that failed used to take the table off the screen with the earlier answer still in hand */}
          {isError && (
            <p className="text-xs text-amber-400">
              Not refreshed: {(error as Error | null)?.message ?? "the request failed"}. Showing the last answer.
            </p>
          )}
          <Summary d={data} />

          {data.sessions < data.sessions_requested && (
            <p className="text-xs text-amber-400">
              Only {data.sessions} sessions of history exist for {data.symbol}.
            </p>
          )}

          {data.compared.length > 0 && (
            <div className="space-y-1">
              <div className="text-xs text-zinc-500">
                Same window, against {groupName(data.peer_group)}
              </div>
              <div className="flex flex-wrap gap-2">
                <span className="rounded border border-cyan-500/30 bg-cyan-500/10 px-2 py-1 text-xs">
                  <span className="font-medium text-zinc-200">{data.symbol}</span>{" "}
                  <span className={cn("tabular-nums", tone(data.change_pct))}>{pct(data.change_pct, 1)}</span>
                </span>
                {data.compared.map((c) => (
                  <Link
                    key={c.symbol}
                    href={`/chart/${c.symbol}`}
                    className="rounded border border-zinc-700 bg-zinc-800/60 px-2 py-1 text-xs hover:border-zinc-500"
                  >
                    <span className="font-medium text-zinc-300">{c.symbol}</span>
                    {c.is_market && <span className="text-zinc-500"> (market)</span>}{" "}
                    <span className={cn("tabular-nums", tone(c.change_pct))}>{pct(c.change_pct, 1)}</span>
                  </Link>
                ))}
              </div>
            </div>
          )}

          <DayGraph d={data} />

          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Date</TableHead>
                  <TableHead className="text-right">Close</TableHead>
                  <TableHead className="text-right">Day</TableHead>
                  <TableHead className="text-right">Low to high</TableHead>
                  <TableHead className="text-right">Volume</TableHead>
                  <TableHead className="text-right">vs normal</TableHead>
                  <TableHead className="text-right">Since {day(data.base_date)}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {[...data.rows].reverse().map((r, i) => (
                  <TableRow key={r.date} className={r.big ? "bg-amber-500/5" : undefined}>
                    <TableCell className="whitespace-nowrap text-xs">
                      {day(r.date)}
                      {i === 0 && data.in_progress && (
                        <span className="ml-1 text-[10px] text-amber-400">in progress</span>
                      )}
                      {r.big && <span className="ml-1 text-[10px] text-amber-400">big day</span>}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">${r.close.toFixed(2)}</TableCell>
                    <TableCell className={cn("text-right tabular-nums", tone(r.change_pct))}>
                      {pct(r.change_pct)}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums text-zinc-500">
                      {r.low != null && r.high != null ? `$${r.low.toFixed(2)} to $${r.high.toFixed(2)}` : "--"}
                    </TableCell>
                    <TableCell className="text-right tabular-nums text-zinc-400">{volume(r.volume)}</TableCell>
                    <TableCell
                      className={cn(
                        "text-right tabular-nums",
                        r.rvol != null && r.rvol >= 1.5 ? "text-amber-400" : "text-zinc-500"
                      )}
                    >
                      {r.rvol == null ? "--" : `${r.rvol.toFixed(1)}x`}
                    </TableCell>
                    <TableCell className={cn("text-right tabular-nums", tone(r.cum_pct))}>
                      {pct(r.cum_pct)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>

          {data.big_days.length > 0 && (
            <div className="space-y-2">
              <div className="text-xs text-zinc-500">
                {/* every big day is marked in the table; headlines are looked up for the largest few */}
                {data.big_days.length < data.rows.filter((r) => r.big).length
                  ? `Headlines from the ${data.big_days.length} biggest of the ${data.rows.filter((r) => r.big).length} big days`
                  : "Headlines from the biggest days"}
                {data.big_day_rule ? ` (a big day is ${data.big_day_rule})` : ""}
              </div>
              {[...data.big_days]
                .sort((a, b) => (a.date < b.date ? 1 : -1))
                .map((e) => (
                  <div key={e.date} className="rounded border border-zinc-800 bg-zinc-900/60 p-2 text-xs">
                    <div className="mb-1">
                      <span className="text-zinc-300">{day(e.date)}</span>{" "}
                      <span className={cn("tabular-nums", tone(e.change_pct))}>{pct(e.change_pct, 1)}</span>
                      {e.rvol != null && <span className="text-zinc-500"> on {e.rvol.toFixed(1)}x volume</span>}
                    </div>
                    {e.headlines == null ? (
                      <div className="text-zinc-600">Headlines could not be loaded.</div>
                    ) : e.headlines.length === 0 ? (
                      <div className="text-zinc-600">No headlines found for this day.</div>
                    ) : (
                      <ul className="space-y-1">
                        {e.headlines.map((h) => (
                          <li key={h.url + h.time}>
                            {/^https?:\/\//.test(h.url) ? (
                              <a
                                href={h.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="text-zinc-300 hover:underline"
                              >
                                {h.headline}
                              </a>
                            ) : (
                              <span className="text-zinc-300">{h.headline}</span>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                ))}
            </div>
          )}

          <p className="text-[11px] text-zinc-600">
            Daily bars, adjusted for splits and dividends.
            {data.in_progress
              ? " Today's row is still forming and can be up to about 35 minutes behind (15 minutes of market data delay plus caching)."
              : ""}{" "}
            A headline on the same day is not proof it caused the move. This describes what the
            price did; it is not advice.
          </p>
        </>
      )}
    </div>
  );
}
