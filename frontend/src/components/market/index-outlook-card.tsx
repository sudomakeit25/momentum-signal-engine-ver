import Link from "next/link";
import type { IndexOutlookCard, OutlookAverage, OutlookLevel, OutlookPattern } from "@/hooks/use-index-outlook";
import { cn } from "@/lib/utils";

/** "Dec 23" from "2026-12-23", without the viewer's time zone moving the day. */
export function shortDay(day: string): string {
  if (typeof day !== "string") return "";
  const [year, month, date] = day.split("-").map(Number);
  if (!year || !month || !date) return day;
  return new Date(Date.UTC(year, month - 1, date)).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

/** A number that can be shown, or null. The answer's types are checked when the app is built, not when it
 *  arrives: a figure sent as text or left out is shown as "n/a" and does not take the page down. */
function shown(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function money(value: number): string {
  const n = shown(value);
  return n === null ? "n/a" : `$${n.toFixed(2)}`;
}

/** "+1.01%" or "-0.84%": always signed, so a distance reads as a direction. */
export function signedPct(value: number, digits = 2): string {
  const n = shown(value);
  return n === null ? "n/a" : `${n >= 0 ? "+" : ""}${n.toFixed(digits)}%`;
}

function oneDecimal(value: number | null | undefined): string {
  const n = shown(value);
  return n === null ? "n/a" : n.toFixed(1);
}

export function list<T>(value: T[] | undefined | null): T[] {
  return Array.isArray(value) ? value : [];
}

/** "since Dec 23 (2 sessions)", "since the week ending Oct 30 (9 weeks)"; "so far today" or "this week"
 *  for a side taken in the session or the week still under way (no close has held it yet); and
 *  "for the 145 sessions read, and longer" when the run began before the history read. */
export function sinceText(a: OutlookAverage): string {
  const unit = a.unit === "week" ? "week" : "session";
  const periods = shown(a.periods);
  const count = `${periods ?? "n/a"} ${unit}${periods === 1 ? "" : "s"}`;
  if (a.whole_history) return `for the ${count} read, and longer`;
  if (a.under_way) return unit === "week" ? "this week" : "so far today";
  return unit === "week" ? `since the week ending ${shortDay(a.since)} (${count})` : `since ${shortDay(a.since)} (${count})`;
}

/** One average on one line. The first three parts have least widths, so they line up from row to row and
 *  fit a 320 px screen together (232 px of 254), and still grow for a figure longer than usual (a fixed
 *  width let "+111.54%" spill over its neighbour); the last part, the long one, takes a line of its own on
 *  a phone and the rest of the row from `sm` up. Nothing here scrolls sideways or is cut off. */
function AverageRow({ a }: { a: OutlookAverage }) {
  return (
    <li className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 border-t border-zinc-800/60 py-1.5" data-average={a.name}>
      <span className="min-w-14 text-zinc-300" data-cell="name">
        {a.name}
      </span>
      <span className="min-w-16 text-right tabular-nums text-zinc-300" data-cell="value">
        {money(a.value)}
      </span>
      <span className={cn("min-w-24 whitespace-nowrap font-medium", a.above ? "text-emerald-400" : "text-red-400")} data-cell="side">
        {a.above ? "Above" : "Below"}
        <span className="ml-1.5 font-normal tabular-nums text-zinc-500">{signedPct(a.distance_pct)}</span>
      </span>
      <span className="basis-full text-zinc-500 sm:flex-1" data-cell="since">
        {sinceText(a)}
      </span>
    </li>
  );
}

function PatternRow({ p, inProgress }: { p: OutlookPattern; inProgress: boolean }) {
  const bullish = p.bias === "bullish";
  const side = bullish ? "above" : "below";
  // "So far today": only the price of a session still open is beyond the level. Not a close, so not "Confirmed".
  const state = p.so_far ? "So far today" : p.confirmed ? "Confirmed" : "Not confirmed";
  return (
    <li className="rounded-md border border-zinc-800 bg-zinc-950/40 p-2.5" data-pattern={p.type}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="text-sm font-medium text-zinc-200">{p.name}</span>
        <span className={cn("text-xs", bullish ? "text-emerald-400" : "text-red-400")}>{bullish ? "Bullish" : "Bearish"}</span>
        <span
          className={cn(
            "rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide",
            p.so_far ? "bg-amber-500/15 text-amber-300" : p.confirmed ? "bg-emerald-500/15 text-emerald-300" : "bg-zinc-700/40 text-zinc-400"
          )}
          data-part="state"
        >
          {state}
        </span>
      </div>
      <p className="mt-1 text-xs text-zinc-400">
        {p.so_far ? (bullish ? "Above" : "Below") : p.confirmed ? `Closed ${side}` : `Needs a close ${side}`}{" "}
        <span className="tabular-nums text-zinc-200">{money(p.level)}</span>
        {p.so_far ? ` so far today; a close ${side} it would confirm it` : ""}. Measured target{" "}
        <span className="tabular-nums text-zinc-200">{money(p.target)}</span>{" "}
        <span className="tabular-nums text-zinc-500">
          ({signedPct(p.to_target_pct, 1)} from {inProgress ? "the price so far" : "the close"})
        </span>
        .
      </p>
    </li>
  );
}

function LevelRow({ level }: { level: OutlookLevel }) {
  return (
    <li className="py-0.5" data-level={level.label}>
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-zinc-400">{level.label}</span>
        <span className="whitespace-nowrap tabular-nums text-zinc-200">
          {money(level.price)} <span className="text-zinc-500">{signedPct(level.distance_pct)}</span>
        </span>
      </div>
      {/* on the page, not in a hover title: a phone has no hover */}
      {level.reason ? (
        <p className="text-[11px] leading-snug text-zinc-500" data-part="reason">
          {level.reason}
        </p>
      ) : null}
    </li>
  );
}

/** One index, read the way a daily recap reads it. Everything shown comes from the server's answer. */
export function IndexOutlookCardView({ card }: { card: IndexOutlookCard }) {
  if (!card.ok) {
    return (
      <section className="min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4" data-index={card.symbol}>
        <h2 className="text-sm font-semibold text-zinc-200">
          {card.name} <span className="font-normal text-zinc-500">{card.symbol}</span>
        </h2>
        <p className="mt-2 text-xs text-zinc-500">{card.note || "Its outlook could not be worked out."}</p>
      </section>
    );
  }
  const averages = list(card.averages);
  const patterns = list(card.patterns);
  const reading = list(card.reading);
  const divergence = card.rsi?.divergence ?? null;
  const above = list(card.levels?.above);
  const below = list(card.levels?.below);
  const inProgress = card.in_progress === true;
  const price = inProgress ? "the price so far" : "the close";
  const low = divergence?.kind === "bullish";
  return (
    <section className="min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4" data-index={card.symbol}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-200">
          {card.name}{" "}
          <Link href={`/chart/${card.symbol}`} className="font-normal text-cyan-400 hover:underline">
            {card.symbol}
          </Link>
        </h2>
        <p className="text-xs text-zinc-500" data-part="price">
          <span className="tabular-nums text-zinc-200">{card.price !== undefined ? money(card.price) : ""}</span>
          {card.day ? (inProgress ? ` so far on ${shortDay(card.day)}` : ` at the close of ${shortDay(card.day)}`) : ""}
        </p>
      </div>

      {reading.length > 0 && (
        <ul className="mt-3 space-y-1.5 text-xs leading-relaxed text-zinc-300" data-part="reading">
          {reading.map((line, i) => (
            <li key={i}>{line}</li>
          ))}
        </ul>
      )}

      <h3 className="mt-4 text-[11px] font-medium uppercase tracking-wide text-zinc-500">Averages</h3>
      {averages.length > 0 ? (
        <ul className="mt-1 text-xs" data-part="averages">
          {averages.map((a) => (
            <AverageRow key={a.name} a={a} />
          ))}
        </ul>
      ) : (
        <p className="mt-1 text-xs text-zinc-500">Too little history for the averages.</p>
      )}

      <h3 className="mt-4 text-[11px] font-medium uppercase tracking-wide text-zinc-500">Pattern in play</h3>
      {card.analysis === false ? (
        <p className="mt-1 text-xs text-amber-400/80">Patterns and lines could not be worked out for it.</p>
      ) : patterns.length > 0 ? (
        <ul className="mt-1 space-y-2" data-part="patterns">
          {patterns.map((p) => (
            <PatternRow key={`${p.type}-${p.level}`} p={p} inProgress={inProgress} />
          ))}
        </ul>
      ) : (
        <p className="mt-1 text-xs text-zinc-500">No chart pattern with an open target.</p>
      )}

      <h3 className="mt-4 text-[11px] font-medium uppercase tracking-wide text-zinc-500">RSI against price</h3>
      <p className="mt-1 text-xs text-zinc-400" data-part="rsi">
        RSI (14) <span className="tabular-nums text-zinc-200">{oneDecimal(card.rsi?.value)}</span>
        {divergence ? (
          <>
            .{" "}
            <span className={low ? "text-emerald-400" : "text-red-400"}>{low ? "Bullish" : "Bearish"} divergence</span>
            {/* each RSI reading on the day it was read, which can be a session or two from the price's own */}
            : RSI {oneDecimal(divergence.first?.rsi)} on {shortDay(divergence.first?.rsi_day)}, then{" "}
            {oneDecimal(divergence.second?.rsi)} on {shortDay(divergence.second?.rsi_day)}, while the price{" "}
            {low ? "low" : "high"} was {divergence.price} ({money(divergence.first?.price)} on{" "}
            {shortDay(divergence.first?.day)}, then {money(divergence.second?.price)} on {shortDay(divergence.second?.day)}).
          </>
        ) : (
          ". No divergence at the last two lows or highs."
        )}
      </p>

      <h3 className="mt-4 text-[11px] font-medium uppercase tracking-wide text-zinc-500">Nearest levels</h3>
      <div className="mt-1 grid gap-3 text-xs sm:grid-cols-2" data-part="levels">
        <div data-part="above">
          <p className="text-zinc-500">Above {price}</p>
          {above.length > 0 ? (
            <ul>
              {above.map((level, i) => (
                <LevelRow key={i} level={level} />
              ))}
            </ul>
          ) : (
            <p className="text-zinc-600">None found.</p>
          )}
        </div>
        <div data-part="below">
          <p className="text-zinc-500">Below {price}</p>
          {below.length > 0 ? (
            <ul>
              {below.map((level, i) => (
                <LevelRow key={i} level={level} />
              ))}
            </ul>
          ) : (
            <p className="text-zinc-600">None found.</p>
          )}
        </div>
      </div>

      {shown(card.sessions) !== null && (
        <p className="mt-3 text-[11px] text-zinc-600" data-part="sessions">
          Read from {card.sessions} daily bars.
        </p>
      )}
    </section>
  );
}
