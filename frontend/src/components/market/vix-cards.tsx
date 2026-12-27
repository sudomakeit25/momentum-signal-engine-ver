"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useVix, useVixStock } from "@/hooks/use-vix";
import type { RangeDay, VixRange, VixSize } from "@/hooks/use-vix";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { num, percent, rangeAndChange, shortDate, signed, stockLines, weekday, zoneName } from "@/lib/vix";

const BOX = "min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4";
const COLUMN = 15;
const HEIGHT = 90;

/** A column a session, oldest on the left: the bar is the range expected the evening before, the dot the change that came. */
function Strip({ recent }: { recent: RangeDay[] }) {
  const days = recent.slice().reverse();
  const most = Math.max(...days.map((d) => Math.max(d.expected_pct, Math.abs(d.move_pct))));
  const y = (pct: number) => HEIGHT / 2 - (pct / most) * (HEIGHT / 2 - 5);
  const title = (d: RangeDay) => {
    const [expected, came] = rangeAndChange(d);
    return `${shortDate(d.day)}: ${expected} expected either way, ${came} came`;
  };
  return (
    <svg
      viewBox={`0 0 ${days.length * COLUMN} ${HEIGHT}`}
      className="mt-2 w-full max-w-lg"
      role="img"
      aria-label={`The last ${days.length} sessions: the range expected and the change that came`}
      data-part="strip"
    >
      <line x1={0} x2={days.length * COLUMN} y1={HEIGHT / 2} y2={HEIGHT / 2} className="stroke-zinc-600" strokeWidth={0.5} />
      {days.map((d, i) => (
        <g key={d.day} data-day={d.day}>
          <title>{title(d)}</title>
          <rect x={i * COLUMN} y={0} width={COLUMN} height={HEIGHT} fill="transparent" />
          <rect x={i * COLUMN + 4} width={7} y={y(d.expected_pct)} height={y(-d.expected_pct) - y(d.expected_pct)} rx={2} className="fill-zinc-700" />
          <circle cx={i * COLUMN + 7.5} cy={y(d.move_pct)} r={2.8} className={d.inside ? "fill-cyan-400" : "fill-amber-400"} />
        </g>
      ))}
    </svg>
  );
}

function Key({ className, children }: { className: string; children: React.ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className={cn("inline-block rounded-full", className)} />
      {children}
    </span>
  );
}

export function RangeCard({ range }: { range: VixRange }) {
  const { record } = range;
  const recent = Array.isArray(range.recent) ? range.recent : [];
  const inside = recent.filter((d) => d.inside).length;
  const forDay = range.for_day ? `${weekday(range.for_day)}, ${shortDate(range.for_day)}` : "the next session";
  return (
    <section className={BOX} data-part="range">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-200">Expected S&amp;P range</h2>
        <p className="text-xs text-zinc-500" data-part="for">
          for {forDay}
        </p>
      </div>
      <p className={cn("mt-2 text-2xl font-bold tabular-nums", range.over ? "text-zinc-500" : "text-zinc-100")} data-part="figures">
        {range.low !== null && range.high !== null
          ? `${num(range.low)} to ${num(range.high)}`
          : `${percent(range.pct, 2)} either way`}
      </p>
      <p className="mt-1 text-xs text-zinc-400" data-part="around">
        {range.close !== null
          ? `${num(range.points)} points or ${percent(range.pct, 2)} each side of ${num(range.close, 2)}, the close of ${shortDate(range.day)}.`
          : `Around the close of ${shortDate(range.day)}, which Cboe publishes later in the evening.`}
        {range.spy && ` SPY: $${num(range.spy.low, 2)} to $${num(range.spy.high, 2)}.`}
      </p>
      {range.over && (
        <p className="mt-2 text-xs text-amber-300/90" data-part="over">
          That session has closed. The next range comes once Cboe has published the day&apos;s one-day VIX, in the evening.
        </p>
      )}
      <p className="mt-2 text-xs text-zinc-500">
        The move the one-day VIX expects from close to close ({num(range.vix1d, 2)} on {shortDate(range.day)}). It says how far, not which way.
      </p>

      <h3 className="mt-4 text-[11px] font-medium uppercase tracking-wide text-zinc-500">How often it held</h3>
      {record.days > 0 ? (
        <p className="mt-1 text-xs leading-relaxed text-zinc-300" data-part="record">
          {percent(record.inside_pct)} of {num(record.days)} sessions since {shortDate(record.from, true)} closed inside their range
          {record.weekday_pct !== null && range.for_day && `, ${percent(record.weekday_pct)} of the ${record.weekday_days} ${weekday(range.for_day)}s`}.
          {" "}Inside one and a half times the range: {percent(record.one_and_half_pct)}. Inside twice the range: {percent(record.twice_pct)}.
          {record.worst &&
            ` The worst miss: ${signed(record.worst.move_pct)} on ${shortDate(record.worst.day, true)}, ${num(record.worst.times, 1)} times the range.`}
        </p>
      ) : (
        <p className="mt-1 text-xs text-zinc-500">No session to count yet.</p>
      )}
      {recent.length > 0 && (
        <>
          <p className="mt-3 text-xs text-zinc-400" data-part="recent">
            The last {recent.length} sessions: {inside} inside, {recent.length - inside} outside.
          </p>
          <Strip recent={recent} />
          <p className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-zinc-500" data-part="key">
            <Key className="h-3 w-1.5 bg-zinc-700">range expected</Key>
            <Key className="h-2 w-2 bg-cyan-400">closed inside</Key>
            <Key className="h-2 w-2 bg-amber-400">closed outside</Key>
          </p>
          <details className="mt-2 text-xs text-zinc-400">
            <summary className="cursor-pointer text-zinc-500">As a table</summary>
            <table className="mt-2 w-full max-w-sm">
              <thead>
                <tr className="text-left text-zinc-500">
                  <th className="font-normal">Session</th>
                  <th className="text-right font-normal">Expected</th>
                  <th className="text-right font-normal">Came</th>
                  <th className="text-right font-normal">Inside</th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {recent.map((d) => (
                  <tr key={d.day} className="border-t border-zinc-800/50" data-part="day">
                    {[shortDate(d.day), ...rangeAndChange(d), d.inside ? "yes" : "no"].map((text, i) => (
                      <td key={i} className={cn("py-1", i > 0 && "text-right")}>
                        {text}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
    </section>
  );
}

function StockSize() {
  const [typed, setTyped] = useState("CLSK");
  const [symbol, setSymbol] = useState("CLSK");
  const { data, isLoading, isError, refetch } = useVixStock(symbol);
  return (
    <div className="mt-4 border-t border-zinc-800 pt-3" data-part="stock">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          const next = typed.trim().toUpperCase();
          if (next !== symbol) setSymbol(next);
          else if (next !== "") refetch();
        }}
      >
        <label className="flex items-center gap-2 text-xs text-zinc-400">
          The same for a stock
          <input
            type="text"
            autoComplete="off"
            autoCapitalize="characters"
            maxLength={7}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            className="w-24 rounded border border-zinc-700 bg-zinc-900 px-2 py-1.5 text-sm uppercase text-zinc-200"
          />
        </label>
        <button type="submit" className="rounded border border-zinc-700 px-3 py-1.5 text-xs text-cyan-400 hover:bg-zinc-800">
          Show
        </button>
      </form>
      {symbol === "" ? null : isError ? (
        <p className="mt-2 text-xs text-zinc-500">{symbol} could not be read just now. Press Show to ask again.</p>
      ) : isLoading || !data ? (
        <Skeleton className="mt-2 h-16 w-full bg-zinc-800" />
      ) : data.ok ? (
        <ul className="mt-2 space-y-1.5 text-xs leading-relaxed text-zinc-300" data-part="stock-lines">
          {stockLines(data).map((line, i) => (
            <li key={i}>{line}</li>
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-xs text-zinc-500">{data.note}</p>
      )}
    </div>
  );
}

export function SizeCard({ size }: { size: VixSize }) {
  const zones = Array.isArray(size.zones) ? size.zones : [];
  const now = zones[size.zone];
  const evening = shortDate(size.day); // not "now" while the last session's figure is not out: its zone can be another one
  return (
    <section className={BOX} data-part="size">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-200">How large the days are</h2>
        <p className="text-xs text-zinc-500" data-part="vix">
          VIX <span className="tabular-nums text-zinc-200">{num(size.vix, 2)}</span> at the close of {evening}
          {size.behind ? "; the last session's is not out yet" : ""}
        </p>
      </div>
      {now && (
        <p className="mt-2 text-xs leading-relaxed text-zinc-300" data-part="now">
          After evenings with the VIX {zoneName(now.from ?? 0, now.to ?? null)}, as {size.behind ? `on ${evening}` : "now"}, a typical
          S&amp;P day was <span className="text-zinc-100">{percent(now.typical_pct, 2)}</span> up or down.
        </p>
      )}
      <table className="mt-2 w-full text-xs" data-part="zones">
        <thead>
          <tr className="text-left align-bottom text-zinc-500">
            <th className="py-1 pr-2 font-normal">VIX the evening before</th>
            <th className="py-1 pr-2 text-right font-normal">Typical day</th>
            <th className="py-1 pr-2 text-right font-normal">Over {percent(size.large_is, 2)}</th>
            <th className="py-1 pr-2 text-right font-normal">Closed higher</th>
            <th className="py-1 text-right font-normal">Same swing</th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {zones.map((z, i) => (
            <tr key={i} className={cn("border-t border-zinc-800/50", i === size.zone ? "text-zinc-100" : "text-zinc-400")} data-part="zone">
              <td className="py-1 pr-2">
                {zoneName(z.from ?? 0, z.to ?? null)}
                {i === size.zone && <span className="ml-1.5 text-cyan-400">{size.behind ? evening : "now"}</span>}
              </td>
              <td className="py-1 pr-2 text-right">{percent(z.typical_pct, 2)}</td>
              <td className="py-1 pr-2 text-right">{percent(z.large_pct)}</td>
              <td className="py-1 pr-2 text-right">{percent(z.up_pct)}</td>
              <td className="py-1 text-right">{percent(z.size_pct)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-2 text-[11px] leading-snug text-zinc-500" data-part="reading">
        {num(size.days)} sessions since {shortDate(size.from, true)}. Typical is the middle one of their sizes. &quot;Same swing&quot; is the
        position that swings by as much money as a whole one on a calm day. The VIX tells the size of a day, not its direction: the share
        that closed higher hardly changes (any day {percent(size.up_pct)}).
      </p>
      <StockSize />
    </section>
  );
}

/** The two cards about the size of the next day, above the index cards. What cannot be read is said; the page stays. */
export function VixCards() {
  const queryClient = useQueryClient();
  const { data, isLoading, isError } = useVix();
  if (isLoading) {
    return (
      <div className="grid gap-4 xl:grid-cols-2">
        <Skeleton className="h-72 w-full bg-zinc-800" />
        <Skeleton className="h-72 w-full bg-zinc-800" />
      </div>
    );
  }
  const range = isError ? null : (data?.range ?? null);
  const size = isError ? null : (data?.size ?? null);
  return (
    <>
      {(range === null || size === null) && (
        <div className="rounded-lg border border-amber-800/30 bg-amber-900/10 p-3 text-xs text-amber-300/90" data-part="vix-unread">
          {range === null && size === null ? "The VIX and the expected range" : range === null ? "The expected range" : "The VIX"} could not be read
          just now. The page asks again within two minutes.{" "}
          <button onClick={() => queryClient.invalidateQueries({ queryKey: ["vix"] })} className="text-cyan-400 hover:underline">
            Try again
          </button>
        </div>
      )}
      {(range || size) && (
        <div className="grid items-start gap-4 xl:grid-cols-2" data-part="vix-cards">
          {range && <RangeCard range={range} />}
          {size && <SizeCard size={size} />}
        </div>
      )}
    </>
  );
}
