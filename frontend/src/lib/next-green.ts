import type { Dated, DayKind, NextGreen, NextGreenRow, NextGreenStock, SaidDay, Score } from "@/hooks/use-next-green";
import { num, percent, shortDate, signed, weekday } from "@/lib/vix";

export const UPS: Dated[] = ["green", "up5", "up10"];
export const NAME: Record<DayKind, string> = { green: "Green", up5: "+5%", up10: "+10%", down5: "-5%", down10: "-10%" };
/** Three colors that are told apart by color-blind eyes too, on the dark ground. */
export const COLOR: Record<Dated, string> = { green: "#00a888", up5: "#338ced", up10: "#e76624" };

/** "Tue, Dec 29" */
export const dayName = (day: unknown) => `${weekday(day).slice(0, 3)}, ${shortDate(day)}`;

/** A chance in whole percents. None is certain, and none is nothing. */
export function chance(p: unknown): string {
  if (typeof p !== "number" || !Number.isFinite(p)) return "n/a";
  return p < 0.01 ? "under 1%" : p > 0.99 ? "over 99%" : `${Math.round(p * 100)}%`;
}

/** "46%, its usual share" or "21%, usually 19%" */
function againstUsual(p: number, usual: number): string {
  return chance(p) === chance(usual) ? `${chance(p)}, its usual share` : `${chance(p)}, usually ${chance(usual)}`;
}

export interface Tile {
  title: string;
  date: string;
  lines: string[];
}

/** When such a day is likely to have come, and what that rests on. */
export function tile(kind: Dated, stock: NextGreenStock, sessions: string[]): Tile {
  const { next, by, likely, sure } = stock.chances[kind];
  const title = `Next ${kind === "green" ? "green" : NAME[kind]} day`;
  const first = dayName(sessions[0]);
  const last = shortDate(sessions[by.length - 1]);
  const alone = againstUsual(next, stock.own[kind]);
  const surer = sure !== null && sure !== likely ? [`80% by ${dayName(sessions[sure - 1])}.`] : [];
  if (likely === 1) return { title, date: first, lines: [`${alone}.`, ...surer] };
  return {
    title,
    date: likely === null ? `not by ${last}` : `by ${dayName(sessions[likely - 1])}`,
    lines: [
      likely === null ? `${chance(by[by.length - 1])} that it comes by ${last}, ${by.length} sessions ahead.` : `${chance(by[likely - 1])} that it has come by then.`,
      `${first} alone: ${alone}.`,
      ...surer,
    ],
  };
}

/** The same chances downwards: a stock that jumps falls as well. */
export function otherWay(stock: NextGreenStock, sessions: string[]): string {
  const { down5, down10 } = stock.chances;
  return `The other way on ${dayName(sessions[0])}: a fall of 5% or more ${againstUsual(down5.next, stock.own.down5)}; of 10% or more ${chance(down10.next)}.`;
}

/** When the company reports next, and the session that is counted as a wilder one for it. */
export function resultsNote(stock: NextGreenStock, sessions: string[]): string | null {
  if (stock.results === null) return "Its next results day is not known here, so no day is counted as a wilder one for it.";
  if (stock.jump === null) return null; // further ahead than the sessions here
  const priced = stock.jump === sessions[0] && stock.gap_pct !== null; // the price before the open takes the place of the wilder day
  return `Results on ${shortDate(stock.results)}${priced ? "" : `: ${dayName(stock.jump)} is counted as a wilder day`}.`;
}

/** What the chances of the first session ahead start from. */
export function basis(data: NextGreen, stock: NextGreenStock): string {
  const first = dayName(data.sessions?.[0]);
  if (stock.gap_pct !== null && data.gap_from === "now") {
    const price = num(stock.close * (1 + stock.gap_pct / 100), 2);
    return `Before the open ${data.symbol} trades at about $${price}, ${signed(stock.gap_pct, 1)} from that close (prices are 15 minutes old). The chances of ${first} start from there.`;
  }
  if (stock.gap_pct !== null) return `The chances of ${first} are those of 9:15, when ${data.symbol} traded ${signed(stock.gap_pct, 1)} from that close.`;
  if (data.stage !== "ahead") return `The chances of ${first} start from that close: there are none of 9:15 for ${data.symbol}.`;
  if (data.gap_from === "now")
    return (
      `The chances of ${first} still start from that close. No price of ${data.symbol} before the open is taken in: there is none yet ` +
      `(they come 15 minutes late), or it is too far from that close to be believed, as after a split.`
    );
  if (data.gap_from === "failed") return `The chances of ${first} still start from that close: the prices before the open could not be read just now.`;
  return (
    `The evening before, nothing tells whether the next day closes green: the chance is how often ${data.symbol} did so before. ` +
    `From 4:00 in the morning, New York time, its price before the open is taken in, and that tells more.`
  );
}

export function stageNote(stage: NextGreen["stage"]): string | null {
  if (stage === "open") return "That session is open now. What stands here is from before it. The next chances come after the close, from about 16:25, New York time.";
  if (stage === "over") return "That session is over. The next chances come once its prices are in, from about 16:25, New York time.";
  return null;
}

/** The sessions the chart shows: twenty, or all when a date lies further ahead. */
export function chartDays(stock: NextGreenStock, sessions: string[]): ({ day: string } & Record<Dated, number>)[] {
  const furthest = Math.max(...UPS.map((kind) => stock.chances[kind].likely ?? 0));
  return sessions.slice(0, furthest > 20 ? sessions.length : 20).map((day, i) => ({
    day,
    green: stock.chances.green.by[i] * 100,
    up5: stock.chances.up5.by[i] * 100,
    up10: stock.chances.up10.by[i] * 100,
  }));
}

/** What was said of a session: green, +5% and +10% in one cell. */
export function three(said: number[] | null): string {
  return said === null ? "none" : `${said.map((p) => Math.round(p * 100)).join(" / ")}%`;
}

export function whatCame(day: SaidDay): string {
  if (day.came !== null) return signed(day.came, 1);
  return day.marked ? "did not trade" : "not marked yet";
}

/** The highest chance for the first session ahead on top. */
export function ranked(rows: NextGreenRow[], kind: Dated): NextGreenRow[] {
  return rows.slice().sort((a, b) => b.next[kind] - a.next[kind]);
}

/** Month and day stay on one line in a narrow column. */
export function likelyBy(likely: number | null, sessions: string[]): string {
  return likely === null ? "no date" : likely === 1 ? "that day" : `by ${shortDate(sessions[likely - 1]).replace(" ", "\u00a0")}`;
}

/** How often it came, by what was said: a row for each tenth that was ever said. */
export function bySureness(tested: Score | undefined, live: Score | undefined) {
  const at = (score: Score | undefined, from: number) => score?.bins.find((b) => Math.abs(b.from - from) < 0.01);
  const cell = (b: { n: number; came: number } | undefined) => (b ? `${percent(b.came * 100)} of ${num(b.n)}` : "");
  return Array.from({ length: 10 }, (_, i) => i / 10).flatMap((from) => {
    const [t, l] = [at(tested, from), at(live, from)];
    return t || l ? [{ said: `${Math.round(from * 100)} to ${Math.round(from * 100) + 10}%`, tested: cell(t), live: cell(l) }] : [];
  });
}
