import type { AverageLine } from "@/hooks/use-average-line";
import { dayName } from "@/lib/next-green";
import { num, percent, shortDate } from "@/lib/vix";

const FEW = 20; // signs: the shares of fewer say little
const times = (n: number) => (n === 1 ? "once" : `${n} times`);
/** "February 2020" */
const month = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });

export const answer = (line: AverageLine) => (line.under ? `Yes, since ${dayName(line.since)}` : "No");

/** Where the last close stands. */
export function standing({ symbol, as_of, close, average, under, run, turn }: AverageLine): string {
  const digits = [2, 3, 4].find((n) => num(close, n) !== num(average, n)) ?? 2; // enough of them to show which is higher
  const side = under ? "under" : "over";
  const next = `$${num(turn, turn < 1 ? 4 : 2)}`;
  return (
    `${symbol} closed at $${num(close, digits)} on ${dayName(as_of)}; the average of its last 20 closes is $${num(average, digits)}. ` +
    (run === 1 ? `It is the first close ${side} it. ` : `It has closed ${side} it ${run} times in a row. `) +
    (under ? `A next close of ${next} or more would be back over it.` : `A next close under ${next} would be under it.`)
  );
}

/** What the sign is worth: how often it was the start of a slide, and how often not. */
export function record({ symbol, under, sign, before, last, from, after, any }: AverageLine): string[] {
  const out: string[] = [];
  if (under && sign) out.push(`Before that it was over it for ${before} closes: this is the sign described below.`);
  else if (under && before !== null)
    out.push(
      `Before that it was over it for only ${before} close${before === 1 ? "" : "s"}, so this is no new sign.` +
        (last === null ? "" : ` The last one came on ${shortDate(last, true)}.`),
    );

  const what = "The first close under it, after five or more in a row over it, can be the start of a long slide.";
  if (after.n === 0) return [...out, `${what} ${symbol} has had none since ${month(from)} that is a month old, so what it is worth is not known.`];

  const wrong = after.n - after.fell;
  const against = (key: "fell" | "rose") =>
    `${times(after[key])} (${percent((100 * after[key]) / after.n)}; on any day ${percent((100 * any[key]) / any.n)})`;
  return [
    ...out,
    `${what} That came ${times(after.n)} from ${month(from)} to a month ago. A month (21 sessions) later ${symbol} was 20% or more lower ` +
      `${against("fell")} and 20% or more higher ${against("rose")}. By that measure it was a false alarm ${wrong === after.n && wrong > 1 ? "every time" : times(wrong)}.` +
      (after.n < FEW ? " So few cases say little." : ""),
  ];
}
