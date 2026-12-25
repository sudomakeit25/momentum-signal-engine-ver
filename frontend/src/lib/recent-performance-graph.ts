// Numbers and words for the graph in the Recent performance card
// (components/chart/recent-performance-panel.tsx). Kept apart from the
// component so they can be checked on their own.

import type { TurnBlock, Turns } from "@/hooks/use-recent-performance";

/** The largest rise and the largest fall among the days, both as positive numbers. */
export type Scale = { up: number; down: number };

function known(v: number | null | undefined): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

export function barScale(changes: (number | null | undefined)[]): Scale {
  let up = 0;
  let down = 0;
  for (const c of changes) {
    if (!known(c)) continue;
    if (c > up) up = c;
    if (-c > down) down = -c;
  }
  return { up, down };
}

/** How far down the plot the zero line sits, in percent of the plot's height.
 *  With nothing but level days it is in the middle. */
export function zeroLinePct(s: Scale): number {
  const total = s.up + s.down;
  return total > 0 ? (s.up / total) * 100 : 50;
}

/** Where one day's bar sits, in percent of the plot's height. An up bar is
 *  measured from the bottom of the plot and a down bar from the top, so each
 *  starts on the zero line and grows away from it. */
export type BarBox = { side: "up" | "down"; fromEdgePct: number; heightPct: number };

/** null for a day that closed level or whose change is not known. */
export function barBox(change: number | null | undefined, s: Scale): BarBox | null {
  if (!known(change) || change === 0) return null;
  const total = s.up + s.down;
  if (!(total > 0)) return null;
  const up = change > 0;
  // never past the plot's edge, whatever scale was handed in
  const size = Math.min(Math.abs(change), up ? s.up : s.down);
  return {
    side: up ? "up" : "down",
    fromEdgePct: ((up ? s.down : s.up) / total) * 100,
    heightPct: (size / total) * 100,
  };
}

/** A percent with its sign: "+3.5%", "-7.7%", "0.0%". */
export function signedPct(v: number, digits = 1): string {
  const text = Math.abs(v).toFixed(digits);
  if (Number(text) === 0) return `${text}%`;
  return `${v > 0 ? "+" : "-"}${text}%`;
}

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

type Day = (iso: string) => string;

/** "Dec 15 to Dec 18", or "Dec 15" for a single day. */
export function span(b: TurnBlock, day: Day): string {
  return b.start === b.end ? day(b.start) : `${day(b.start)} to ${day(b.end)}`;
}

/** What a block of the strip says when pointed at. */
export function blockText(b: TurnBlock, day: Day): string {
  const when = span(b, day);
  const move = b.change_pct == null ? "" : `: ${signedPct(b.change_pct)}`;
  if (b.colour === "green") return `${count(b.days, "green day", "green days")}, ${when}${move}`;
  if (b.colour === "red") return `${count(b.days, "red day", "red days")}, ${when}${move}`;
  if (b.colour === "level") return `${count(b.days, "day", "days")} closed level, ${when}`;
  return `${count(b.days, "day", "days")} with no known change, ${when}`;
}

/** The sentences under the graph. `sessions` is the number of days drawn. */
export function turnsText(t: Turns, sessions: number, day: Day): string[] {
  const over = count(sessions, "session", "sessions");
  if (!t.blocks.some((b) => b.colour === "green" || b.colour === "red")) {
    return [`No green or red day in ${over}.`];
  }
  const out = [
    t.switches === 0
      ? `Did not change direction in ${over}.`
      : `Changed direction ${count(t.switches, "time", "times")} in ${over}.`,
  ];
  const longest: [string, TurnBlock | null][] = [["green", t.longest_green], ["red", t.longest_red]];
  for (const [name, b] of longest) {
    if (!b) continue;
    const move = b.change_pct == null ? "" : ` (${signedPct(b.change_pct)})`;
    out.push(`Longest ${name} run: ${count(b.days, "day", "days")}, ${span(b, day)}${move}.`);
  }
  if (t.current) {
    out.push(
      t.current.days === 1
        ? `The last session was ${t.current.colour}.`
        : `${t.current.colour === "green" ? "Green" : "Red"} for the last ${t.current.days} sessions.`,
    );
  } else if (t.blocks[t.blocks.length - 1]?.colour === "level") {
    out.push("The last session closed level.");
  }
  return out;
}
