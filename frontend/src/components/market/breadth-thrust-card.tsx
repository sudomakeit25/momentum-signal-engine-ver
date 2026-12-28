"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useBreadthThrust } from "@/hooks/use-breadth-thrust";
import type { BreadthThrust, ThrustNow } from "@/hooks/use-breadth-thrust";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { average, behind, doubt, inWords, shown, stands, status } from "@/lib/breadth-thrust";
import { num, percent, shortDate, signed } from "@/lib/vix";

const BOX = "min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4";
const HEAD = "text-[11px] font-medium uppercase tracking-wide text-zinc-500";
const WIDTH = 360;
const HEIGHT = 130;
const LEFT = 42; // room for the names of the two lines
const RIGHT = 6;
const LATER = ["1 month", "3 months", "6 months", "1 year"];
const STATE = { fired: "text-emerald-400", armed: "text-cyan-400", close: "text-amber-300/90", waiting: "text-zinc-400" };

/** Whether the last session has a mark of its own: one that it fired on, or that is under the line, has that mark. */
const own = (now: ThrustNow) => now.day !== now.low?.day && now.day !== now.fired?.day;

/** The average of the last sessions, oldest on the left, and the two lines it has to go between. */
function Graph({ d, now }: { d: BreadthThrust; now: ThrustNow }) {
  const { days } = d;
  const values = days.map((x) => x.average_pct);
  const top = Math.max(d.high_pct, ...values) + 4;
  const bottom = Math.min(d.low_pct, ...values) - 4;
  const step = (WIDTH - LEFT - RIGHT) / Math.max(days.length - 1, 1);
  const x = (i: number) => LEFT + i * step;
  const y = (pct: number) => HEIGHT * (1 - (pct - bottom) / (top - bottom));
  const mark = (day: string | undefined, name: string, className: string) => {
    const i = days.findIndex((one) => one.day === day);
    return i < 0 ? null : <circle key={name} cx={x(i)} cy={y(values[i])} r={4} strokeWidth={2} className={className} data-mark={name} />;
  };
  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      className="mt-3 w-full max-w-md"
      role="img"
      aria-label={`The average after each of the last ${days.length} sessions, ${average(values[0])} on ${shortDate(days[0].day)} and ${average(now.average_pct)} on ${shortDate(now.day)}`}
      data-part="graph"
    >
      {[d.low_pct, d.high_pct].map((line) => (
        <g key={line} data-line={line}>
          <line x1={LEFT} x2={WIDTH - RIGHT} y1={y(line)} y2={y(line)} className="stroke-zinc-600" strokeWidth={1} strokeDasharray="3 3" />
          <text x={0} y={y(line) + 4} fontSize={11} className="fill-zinc-400">
            {line}%
          </text>
        </g>
      ))}
      <path
        d={values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join("")}
        className="fill-none stroke-cyan-400"
        strokeWidth={2}
        strokeLinejoin="round"
      />
      {mark(now.low?.day, "low", "fill-zinc-900 stroke-amber-400")}
      {own(now) && mark(now.day, "last", "fill-cyan-400 stroke-zinc-900")}
      {mark(now.fired?.day, "fired", "fill-emerald-400 stroke-zinc-900")}
      {days.map((one, i) => (
        <rect key={one.day} x={x(i) - step / 2} y={0} width={step} height={HEIGHT} fill="transparent" data-day={one.day}>
          <title>{`${shortDate(one.day)}: average ${average(one.average_pct)}. ${num(one.up)} rose and ${num(one.down)} fell, ${percent(one.share_pct, 1)} up.`}</title>
        </rect>
      ))}
    </svg>
  );
}

function Key({ className, children }: { className: string; children: React.ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className={cn("inline-block h-2 w-2 rounded-full", className)} />
      {children}
    </span>
  );
}

function Standing({ d, now }: { d: BreadthThrust; now: ThrustNow }) {
  const unsure = doubt(d);
  const late = behind(d);
  return (
    <div className="min-w-0">
      <p className="text-2xl font-bold tabular-nums text-zinc-100" data-part="average">
        {average(now.average_pct)}
      </p>
      <p className="mt-1 text-xs text-zinc-400" data-part="what">
        of the NYSE&apos;s stocks rose, averaged over about ten sessions to {shortDate(now.day)}. That day {num(now.up)} rose and {num(now.down)} fell.
      </p>
      {stands(d).map((line, i) => (
        <p key={i} className="mt-2 text-xs leading-relaxed text-zinc-300" data-part="stands">
          {line}
        </p>
      ))}
      {unsure && (
        <p className="mt-2 text-xs leading-relaxed text-amber-300/90" data-part="doubt">
          {unsure}
        </p>
      )}
      {late && (
        <p className="mt-2 text-xs text-zinc-500" data-part="behind">
          {late}
        </p>
      )}
      <Graph d={d} now={now} />
      <p className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-zinc-500" data-part="key">
        {now.low && shown(d, now.low.day) && <Key className="border-2 border-amber-400">last under {percent(d.low_pct)}, {shortDate(now.low.day)}</Key>}
        {now.fired && shown(d, now.fired.day) && <Key className="bg-emerald-400">fired, {shortDate(now.fired.day)}</Key>}
        {own(now) && <Key className="bg-cyan-400">{shortDate(now.day)}</Key>}
      </p>
      <details className="mt-2 text-xs text-zinc-400">
        <summary className="cursor-pointer text-zinc-500">As a table</summary>
        <table className="mt-2 w-full max-w-sm">
          <thead>
            <tr className="text-left text-zinc-500">
              {["Session", "Rose", "Fell", "Up", "Average"].map((name, i) => (
                <th key={name} className={cn("font-normal", i > 0 && "text-right")}>
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {d.days
              .slice()
              .reverse()
              .map((one) => (
                <tr key={one.day} className="border-t border-zinc-800/50" data-part="day">
                  {[shortDate(one.day), num(one.up), num(one.down), percent(one.share_pct, 1), average(one.average_pct)].map((text, i) => (
                    <td key={i} className={cn("py-1", i > 0 && "text-right")}>
                      {text}
                    </td>
                  ))}
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}

function Row({ name, cells, className }: { name: string; cells: string[]; className?: string }) {
  return (
    <tr className={cn("border-t border-zinc-800/50", className)} data-part="row">
      <td className="py-1 pr-2">{name}</td>
      {cells.map((text, i) => (
        <td key={i} className="py-1 pl-2 text-right">
          {text}
        </td>
      ))}
    </tr>
  );
}

function Past({ d }: { d: BreadthThrust }) {
  const { record } = d;
  // the server and the page go live minutes apart: what an answer of another version does not have is left out, and the page stays up
  const parts = record && [record.from, record.to, record.signals, record.average, record.any_day, record.any_day_up_pct, record.nearly?.average, record.nearly?.worst];
  if (!parts?.every(Boolean)) return null;
  const { signals, nearly } = record;
  const n = signals.length;
  const years = (day: string) => day.slice(0, 4);
  const heads = (first: string) => (
    <thead>
      <tr className="text-left text-zinc-500">
        <th className="py-1 pr-2 font-normal">{first}</th>
        {LATER.map((name) => (
          <th key={name} className="py-1 pl-2 text-right font-normal">
            {name}
          </th>
        ))}
      </tr>
    </thead>
  );
  return (
    <div className="min-w-0">
      <h3 className={HEAD}>The S&amp;P 500 after the {n} signals since {years(record.from)}</h3>
      <table className="mt-1 w-full max-w-md text-xs text-zinc-400" data-part="record">
        {heads("After")}
        <tbody className="tabular-nums">
          <Row name="On average" cells={record.average.map((v) => signed(v, 1))} className="text-zinc-100" />
          <Row name="From any day" cells={record.any_day.map((v) => signed(v, 1))} />
          <Row name="Higher" cells={LATER.map((_, i) => `${signals.filter((s) => s.after[i] > 0).length} of ${n}`)} className="text-zinc-100" />
          <Row name="From any day" cells={record.any_day_up_pct.map((v) => percent(v))} />
        </tbody>
      </table>
      <details className="mt-2 text-xs text-zinc-400">
        <summary className="cursor-pointer text-zinc-500">All {n}, one by one</summary>
        <table className="mt-1 w-full max-w-md" data-part="signals">
          {heads("Fired")}
          <tbody className="tabular-nums">
            {signals.map((s) => (
              <Row key={s.day} name={shortDate(s.day, true)} cells={s.after.map((v) => signed(v, 1))} />
            ))}
          </tbody>
        </table>
      </details>
      <p className="mt-3 text-xs leading-relaxed text-zinc-300" data-part="rate">
        Most falls under {percent(d.low_pct)} come to nothing: from {years(record.from)} to {years(record.to)} there were {num(record.dips)}, those within{" "}
        {inWords(d.within)} sessions of each other taken as one, and it fired {num(record.fired)} times.
      </p>
      <p className="mt-2 text-xs leading-relaxed text-amber-300/90" data-part="caution">
        {n} cases are few, and nearly is not the same: {num(nearly.times)} times in those years it came within a point of firing and no further. A year later the
        S&amp;P 500 was up {percent(nearly.average[3], 1)} on average (from any day: {percent(record.any_day[3], 1)}), and down {percent(-nearly.worst.pct, 1)} after{" "}
        {shortDate(nearly.worst.day, true)}.
      </p>
      <p className="mt-2 text-[11px] leading-snug text-zinc-500" data-part="source">
        It says nothing about a single stock. Signals to {years(record.to)} are by the exchange&apos;s own counts, the later ones as others reported them,
        the S&amp;P 500 without dividends. The average is the app&apos;s own count of all NYSE issues after each close, within about a point of the
        exchange&apos;s. On the day it fires, or is too close to call, a message goes to Telegram.
      </p>
    </div>
  );
}

/** The breadth thrust, a rare signal for the months ahead: where it stands, and what followed it. */
export function BreadthThrustCard() {
  const queryClient = useQueryClient();
  const { data, isLoading, isError } = useBreadthThrust();
  if (isLoading) return <Skeleton className="h-72 w-full bg-zinc-800" />;
  if (isError || !data?.ok) {
    return (
      <div className="rounded-lg border border-amber-800/30 bg-amber-900/10 p-3 text-xs text-amber-300/90" data-part="thrust-unread">
        The breadth thrust could not be read just now. The page asks again within a minute.{" "}
        <button onClick={() => queryClient.invalidateQueries({ queryKey: ["breadth-thrust"] })} className="text-cyan-400 hover:underline">
          Try again
        </button>
      </div>
    );
  }
  const { now } = data;
  return (
    <section className={BOX} data-part="thrust">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-200">Breadth thrust</h2>
        {now && (
          <p className={cn("text-xs font-medium", STATE[now.state])} data-part="status">
            {status(data)}
          </p>
        )}
      </div>
      <p className="mt-1 text-xs leading-relaxed text-zinc-500" data-part="rule">
        A rare signal: within two weeks the market goes from most stocks falling to most stocks rising. It fires when the average below goes from
        under {percent(data.low_pct)} to over {percent(data.high_pct, 1)} within {data.within} sessions.
      </p>
      <div className="mt-3 grid items-start gap-6 xl:grid-cols-2">
        {now ? (
          <Standing d={data} now={now} />
        ) : (
          <p className="text-xs text-zinc-400" data-part="none">
            Nothing is counted yet. The server makes the first count by itself, which takes a few minutes, and tries again when it fails.
          </p>
        )}
        <Past d={data} />
      </div>
    </section>
  );
}
