import type { HorizonStat, Scorecard } from "@/hooks/use-spike-watch";
import { num, percent, shortDate, signed } from "@/lib/vix";

const SIGNALS = { failed_breakout: "failed breakouts", failed_breakdown: "failed breakdowns" };
const ENOUGH = 100; // closes on record, before anything is said of a signal
const HALF = 55; // %: right by the close less often than this is a coin flip, if on average it also made no more than COSTS
const COSTS = 0.2; // %: what a trade is taken to cost, a cent or two on a share of $5 to $10

/** What the Scorecard has on the breaks that failed, in words. "A coin flip" is its only verdict, and only when it holds for all it
 *  names: better figures can still be luck, or the whole market's move. Null while there is no answer, or too little in it. */
export function failedBreaks(card: Scorecard | undefined): string | null {
  const rows = Array.isArray(card?.summary) ? card.summary : [];
  const known = Object.entries(SIGNALS).flatMap(([kind, name]) => {
    const { n, win_pct: share, avg_pct: average }: Partial<HorizonStat> = rows.find((row) => row?.kind === kind)?.eod ?? {};
    if (typeof n !== "number" || n < ENOUGH || typeof share !== "number" || typeof average !== "number") return [];
    return [{ name, n, share, average }];
  });
  const since = shortDate(card?.first_date);
  if (!known.length || !since) return null;
  const each = (say: (signal: (typeof known)[number]) => string) => known.map(say).join(" and ");
  const flips = known.every((signal) => signal.share < HALF && signal.average <= COSTS);
  return `After a failed breakout the price should fall, after a failed breakdown it should rise. Since ${since}, ${each((s) => `${percent(s.share)} of ${num(s.n)} ${s.name}`)} had done so by the close of the same day. Traded that way they made ${each((s) => signed(s.average))} on average, before costs (${COSTS}% assumed)${flips ? ": no better than a coin flip" : ""}.`;
}
