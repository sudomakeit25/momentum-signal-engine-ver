import type { BreadthThrust } from "@/hooks/use-breadth-thrust";
import { num, percent, shortDate, weekday } from "@/lib/vix";

const sessions = (n: number) => `${num(n)} ${n === 1 ? "session" : "sessions"}`;
const WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
export const inWords = (n: number) => WORDS[n] ?? num(n);

/** "59.3%", and "61.46%" where the server sends two decimals because one would put it on a line. */
export const average = (pct: number) => percent(pct, Number.isInteger(Math.round(pct * 100) / 10) ? 1 : 2);
/** "23%"; under a half it is not nought. */
const often = (pct: number | null) => (pct !== null && pct < 1 ? "less than 1%" : percent(pct));

/** While it can fire: whether all the sessions left for that are over, and not counted yet. */
const passed = ({ now, waiting }: BreadthThrust) => (waiting ?? []).length >= (now?.left ?? 0);

/** "can fire, 3 sessions left" */
export function status(d: BreadthThrust): string | null {
  const { now } = d;
  if (!now) return null;
  if (now.state === "fired") return `fired on ${shortDate(now.fired?.day)}`;
  if (now.state === "armed") return passed(d) ? "not known yet" : `can fire, ${sessions(now.left)} left`;
  return now.state === "close" ? "too close to call" : "no signal";
}

/** Whether the graph and the table reach back to that session. */
export const shown = (d: BreadthThrust, day: string | undefined) => d.days.some((one) => one.day === day);

/** Where it stands, a sentence each: what has to come, and how often it came. */
export function stands(d: BreadthThrust): string[] {
  const { now, next, until } = d;
  if (!now) return [];
  const [low, high, within] = [percent(d.low_pct), percent(d.high_pct, 1), `${inWords(d.within)} sessions`];
  const { fired } = now;
  if (now.state === "fired" && fired) {
    return [
      `It fired on ${shortDate(fired.day)}: from ${average(fired.low.average_pct)} on ${shortDate(fired.low.day)} to ${average(fired.average_pct)} in ${sessions(fired.sessions)}.`,
      "What it speaks of is the S&P 500 in the months after, not the next days.",
    ];
  }
  if (now.state === "armed" && now.low) {
    if (passed(d) && until) {
      return [
        `It was last under ${low} on ${shortDate(now.low.day)} and could fire until ${weekday(until)}, ${shortDate(until)}. Whether it did is known once the closes since ${shortDate(now.day)} are counted.`,
      ];
    }
    const day = next ? weekday(next) : "the next session";
    const alone = now.left > 1 && now.next_pct !== null;
    return [
      `${now.low.day === now.day ? `It is under ${low}` : `It was last under ${low} on ${shortDate(now.low.day)}`}, and fires if it gets over ${high} ${
        until ? `by ${weekday(until)}, ${shortDate(until)}` : `within ${sessions(now.left)}`
      }.`,
      `That takes about ${percent(now.needs_pct)} of the stocks rising on ${now.left > 1 ? `each of the ${now.left} sessions left` : `${day}, the last session left`}${
        alone ? `, or about ${percent(now.next_pct)} on ${day} alone` : ""
      }.`,
      `From 2000 to 2020 ${now.left > 1 ? `any ${now.left} sessions in a row were` : "a single session was"} strong enough for that ${often(now.chance_pct)} of the time${
        alone ? `, and a single one ${often(now.next_chance_pct)}` : ""
      }.`,
    ];
  }
  if (now.state === "close") return [`By the app's count it did not fire, and the next one takes a fall under ${low} first.`];
  const again = `The next one takes a fall under ${low} first.`;
  if (fired && fired.low.day === now.low?.day) return [`It last fired on ${shortDate(fired.day, true)}.`, again];
  if (now.low) {
    return [
      `It was last under ${low} on ${shortDate(now.low.day, !shown(d, now.low.day))} and ${now.left > 0 ? "can no longer" : "did not"} get over ${high} within ${within}${
        now.best ? ` (${average(now.best.average_pct)} at best, on ${shortDate(now.best.day, !shown(d, now.best.day))})` : ""
      }.`,
      again,
    ];
  }
  return [`It was not under ${low} on any of the last ${sessions(d.days.length)}.`, again];
}

/** The app's count can be a point off the exchange's: said where that can decide it, either way. */
export function doubt(d: BreadthThrust): string | null {
  const { now, margin_pct: margin } = d;
  const point = margin === 1 ? "a point" : `${num(margin, 1)} points`;
  const others = `The app's count can be ${point} off the exchange's, so see whether others report the signal.`;
  if (now?.close) {
    const { low, average_pct, day } = now.close;
    return `Too close to call: from ${average(low.average_pct)} on ${shortDate(low.day)} to ${average(average_pct)} on ${shortDate(day)}. ${others}`;
  }
  return now?.state === "fired" && !now.fired?.clear ? `It fired by less than ${point}. ${others}` : null;
}

/** What is over and not counted yet; nothing while that is not known. */
export function behind(d: BreadthThrust): string | null {
  const days = d.waiting ?? [];
  if (days.length === 0) return null;
  return days.length === 1 ? `The close of ${shortDate(days[0])} is not counted yet.` : `The last ${sessions(days.length)} are not counted yet.`;
}
