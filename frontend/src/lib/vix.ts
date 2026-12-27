import type { RangeDay, VixGroup, VixStock } from "@/hooks/use-vix";

function date(day: unknown): Date | null {
  if (typeof day !== "string") return null;
  const [year, month, dayOf] = day.split("-").map(Number);
  return year && month && dayOf ? new Date(Date.UTC(year, month - 1, dayOf)) : null;
}

/** "Monday" from "2026-12-28", without the viewer's time zone moving the day. */
export function weekday(day: unknown): string {
  return date(day)?.toLocaleDateString("en-US", { weekday: "long", timeZone: "UTC" }) ?? "";
}

/** "Dec 28", and "Dec 28, 2026" with the year. */
export function shortDate(day: unknown, year = false): string {
  return date(day)?.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC", ...(year ? { year: "numeric" } : {}) }) ?? "";
}

/** The answer's types are checked when the app is built, not when it arrives: what is no number is shown as "n/a". */
export function num(value: unknown, digits = 0): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })
    : "n/a";
}

export function percent(value: unknown, digits = 0): string {
  const text = num(value, digits);
  return text === "n/a" ? text : `${text}%`;
}

export function signed(value: unknown, digits = 2): string {
  const text = percent(value, digits);
  if (/^-?[0.]+%$/.test(text)) return text.replace("-", ""); // no sign on a zero
  return text === "n/a" || text.startsWith("-") ? text : `+${text}`;
}

/** The range and the change of one session, with a third decimal where two do not show which was the larger. */
export function rangeAndChange(day: RangeDay): [string, string] {
  const digits = percent(day.expected_pct, 2) === signed(day.move_pct).replace(/^[+-]/, "") ? 3 : 2;
  return [percent(day.expected_pct, digits), signed(day.move_pct, digits)];
}

/** "under 16", "16 to 20", "30 and over" */
export function zoneName(from: number, to: number | null): string {
  return from <= 0 && to !== null ? `under ${to}` : to === null ? `${from} and over` : `${from} to ${to}`;
}

export const ZONES = ["under 16", "16 to 20", "20 to 25", "25 to 30", "30 and over"];
/** "nothing sure": the figures beside it can differ and still be chance. */
const says = (word: VixStock["vix_word"]) => (word === "nothing" ? "nothing sure" : word);
const FIFTHS = ["the calmest fifth", "the second calmest fifth", "the middle fifth", "the second wildest fifth", "the wildest fifth"];

/** What the stock's card says, a sentence a line. Only the size of its days: neither measure says which way. The two can
 *  disagree (a low VIX over a stock in a wild spell of its own), so the last line names each that says anything. */
export function stockLines(card: VixStock): string[] {
  const name = card.symbol;
  const byVix = card.by_vix ?? [];
  const byOwn = card.by_own ?? [];
  const lines: string[] = [];
  const typical = (group: VixGroup | undefined) => percent(group?.typical_pct, 1);

  const calm = byVix[0];
  const top = byVix.reduce((found, group, i) => (i > 0 && group.typical_pct !== null ? i : found), -1);
  let vix = `The VIX says ${says(card.vix_word)} about the size of ${name}'s days`;
  if (calm?.typical_pct != null && top > 0) {
    vix += `: typically ${typical(calm)} after evenings with it ${ZONES[0]}, ${typical(byVix[top])} with it ${ZONES[top]}`;
  }
  lines.push(`${vix}.`);

  const now = byOwn[card.own_now ?? -1];
  if (now) {
    lines.push(
      `Its own 20 days to ${shortDate(card.day)} moved ${percent(card.own_now_pct, 1)} a day on average, up or down: ${FIFTHS[card.own_now ?? 0]} of the days since ` +
        `${shortDate(card.from, true)}. The day after such a stretch was typically ${typical(now)}, after its calmest ${typical(byOwn[0])}. ` +
        `That says ${says(card.own_word)} about the next day.`,
    );
  }

  const guides = [
    { word: card.vix_word, says: card.vix_says ?? 0, size: byVix[card.zone ?? -1]?.size_pct, by: `the VIX of ${shortDate(card.vix_day)}` },
    { word: card.own_word, says: card.own_says ?? 0, size: now?.size_pct, by: `its own 20 days to ${shortDate(card.day)}` },
  ].filter((guide) => guide.word !== "nothing");
  if (guides.length === 0) {
    lines.push(`Neither is a guide here: its typical day was ${percent(card.typical_pct, 1)}, up or down, whatever came before.`);
  }
  const sizes = guides
    .sort((a, b) => b.says - a.says)
    .flatMap(({ size, by }) => (typeof size === "number" ? [`${Math.min(100, size)}% as large by ${by}`] : []));
  if (sizes.length > 0) {
    lines.push(`To swing by as much money as on its calmest days, a position would be ${sizes.join(" and ")}.`);
  }
  return lines;
}
