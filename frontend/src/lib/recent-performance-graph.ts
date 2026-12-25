// Numbers and words for the graph in the Recent performance card
// (components/chart/recent-performance-graph.tsx). Everything the graph
// decides is decided here, so it can be checked without a browser
// (tests/web/recent_performance_graph.check.cjs); the component only draws
// what graphModel() hands it.

import type { PerformanceRow, TurnBlock, Turns } from "@/hooks/use-recent-performance";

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

/** A percent with its sign: "+3.5%", "-7.7%", "0.0%". One decimal, or two
 *  where one would print a real move as nothing ("+0.03%", not "+0.0%"). */
export function signedPct(v: number, digits?: number): string {
  const size = Math.abs(v);
  const text = size.toFixed(digits ?? (size >= 0.005 && size < 0.1 ? 2 : 1));
  if (Number(text) === 0) return `${text}%`;
  return `${v > 0 ? "+" : "-"}${text}%`;
}

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

type Day = (iso: string) => string;

function coloured(b: TurnBlock): boolean {
  return b.colour === "green" || b.colour === "red";
}

/** "Dec 15 to Dec 18", or "Dec 15" for a single day. */
export function span(b: TurnBlock, day: Day): string {
  return b.start === b.end ? day(b.start) : `${day(b.start)} to ${day(b.end)}`;
}

/** What a block of the strip says when pointed at. `forming` is true for the
 *  newest block while its last day is still trading. */
export function blockText(b: TurnBlock, day: Day, forming = false): string {
  const when = span(b, day);
  const move = b.change_pct == null ? "" : `: ${signedPct(b.change_pct)}`;
  // the table shows only part of a run that was already under way on its first day
  const earlier = b.began_earlier ? "; it began before the first day shown" : "";
  // its last day is not over, so nothing is said to have closed
  const soFar = forming ? ", counting today so far" : "";
  if (b.colour === "green") return `${count(b.days, "green day", "green days")}, ${when}${move}${earlier}${soFar}`;
  if (b.colour === "red") return `${count(b.days, "red day", "red days")}, ${when}${move}${earlier}${soFar}`;
  if (b.colour === "level") {
    return forming
      ? `${count(b.days, "day", "days")} level, ${when}${soFar}`
      : `${count(b.days, "day", "days")} closed level, ${when}`;
  }
  return `${count(b.days, "day", "days")} with no known change, ${when}`;
}

/** The sentences under the graph. `sessions` is the number of days drawn;
 *  `forming` is true while the newest day is still trading. */
export function turnsText(t: Turns, sessions: number, day: Day, forming = false): string[] {
  const over = count(sessions, "session", "sessions");
  if (!t.blocks.some(coloured)) return [`No green or red day in ${over}.`];
  const out = [
    t.switches === 0
      ? `Did not change direction in ${over}.`
      : `Changed direction ${count(t.switches, "time", "times")} in ${over}.`,
  ];
  const longest: [string, TurnBlock | null][] = [["green", t.longest_green], ["red", t.longest_red]];
  for (const [name, b] of longest) {
    if (!b) continue;
    const move = b.change_pct == null ? "" : ` (${signedPct(b.change_pct)})`;
    const earlier = b.began_earlier ? ", and it began before the first day shown" : "";
    out.push(`Longest ${name} run: ${count(b.days, "day", "days")}, ${span(b, day)}${move}${earlier}.`);
  }
  const c = t.current;
  if (c) {
    const name = c.colour === "green" ? "Green" : "Red";
    if (forming) {
      // the newest day is not over: say so, not that it "was" or "closed"
      out.push(
        c.days === 1 ? `Today is ${c.colour} so far.` : `${name} for the last ${c.days} sessions, counting today so far.`,
      );
    } else if (c.began_earlier) {
      // the run fills the table and reaches back before it
      out.push(
        c.days === 1
          ? `The last session was ${c.colour}, in a run that began earlier.`
          : `${name} for all ${c.days} sessions shown, in a run that began earlier.`,
      );
    } else {
      out.push(c.days === 1 ? `The last session was ${c.colour}.` : `${name} for the last ${c.days} sessions.`);
    }
  } else if (t.blocks[t.blocks.length - 1]?.colour === "level") {
    out.push(forming ? "Today is level so far." : "The last session closed level.");
  }
  return out;
}

/** The day of the month under a bar: "2026-12-04" gives "4". */
export function dayNumber(iso: string): string {
  return iso.slice(8, 10).replace(/^0/, "");
}

/** How the card writes a date and a change, handed in by the component. */
export type Fmt = { day: Day; shortDay: Day; pct: (v: number | null) => string };

export type GraphBar = {
  date: string;
  /** up and down are bars; level is a mark on the zero line; none draws nothing */
  kind: "up" | "down" | "level" | "none";
  /** where it sits in the plot, as CSS */
  style: Record<string, string>;
  big: boolean;
  forming: boolean;
  title: string;
};

export type GraphRun = {
  key: string;
  /** as wide as its days: the strip's blocks share the width in this proportion */
  flex: string;
  colour: string;
  /** the count of days, for a green or red run only */
  label: string;
  title: string;
};

export type GraphModel = {
  caption: string;
  label: string;
  /** CSS top of the zero line */
  zeroTop: string;
  axis: {
    up: string | null;                    // the largest rise, when there is room to print it
    down: string | null;                  // the largest fall, likewise
    zero: "top" | "bottom" | "line";      // where the "0%" label goes: pinned to an edge, or on the line
  };
  bars: GraphBar[];                       // oldest first: the order they are drawn in, left to right
  runs: GraphRun[];                       // empty when the server sent no runs
  /** the day of the month under each bar: always, only on wide screens, or never */
  dayNumbers: "always" | "wide" | "never";
  sentence: string;
  note: string;
};

type GraphInput = {
  rows: PerformanceRow[];
  turns?: Turns | null;
  in_progress: boolean;
  up_days: number;
  down_days: number;
};

/** Everything the graph draws, from the card's answer. null when there is no day to draw. */
export function graphModel(d: GraphInput, fmt: Fmt): GraphModel | null {
  const rows = d.rows ?? [];
  if (rows.length === 0) return null;
  const scale = barScale(rows.map((r) => r.change_pct));
  const zero = zeroLinePct(scale);
  const zeroTop = `${zero}%`;
  const newest = rows.length - 1;
  const forming = d.in_progress === true;

  const bars = rows.map((r, i): GraphBar => {
    const box = barBox(r.change_pct, scale);
    const stillForming = forming && i === newest;
    const close = known(r.close) ? `$${r.close.toFixed(2)}` : "--";
    const title =
      `${fmt.day(r.date)}: ${fmt.pct(r.change_pct)}, close ${close}` +
      `${r.big ? ", big day" : ""}${stillForming ? ", still forming" : ""}`;
    if (box) {
      const style: Record<string, string> =
        box.side === "up"
          ? { bottom: `${box.fromEdgePct}%`, height: `${box.heightPct}%` }
          : { top: `${box.fromEdgePct}%`, height: `${box.heightPct}%` };
      return { date: r.date, kind: box.side, style, big: !!r.big, forming: stillForming, title };
    }
    if (r.change_pct === 0) {
      return { date: r.date, kind: "level", style: { top: zeroTop }, big: !!r.big, forming: stillForming, title };
    }
    return { date: r.date, kind: "none", style: {}, big: !!r.big, forming: stillForming, title };
  });

  const t = d.turns ?? null;
  const blocks = t?.blocks ?? [];
  const runs: GraphRun[] = blocks.map((b, i) => ({
    key: b.start,
    flex: `${b.days} 1 0%`,
    colour: b.colour,
    label: coloured(b) ? String(b.days) : "",
    // the newest block holds the day that is still trading
    title: blockText(b, fmt.shortDay, forming && i === blocks.length - 1),
  }));

  const lines = t ? turnsText(t, rows.length, fmt.shortDay, forming) : [];
  if (forming) lines.push("Today's bar is still forming, so its colour can change.");

  const notes = ["A green day closed above the close before it; a red day, below it."];
  if (runs.length > 0) notes.push("The strip under the bars counts the days in each run.");
  if (bars.some((b) => b.big)) notes.push("A bar with an amber edge is a big day.");

  return {
    caption: `Each day's change, ${fmt.day(rows[0].date)} to ${fmt.day(rows[newest].date)}, oldest on the left`,
    label: `Daily change over ${count(rows.length, "session", "sessions")}: ${d.up_days} up, ${d.down_days} down.`,
    zeroTop,
    axis: {
      // a label at the top or bottom edge would sit on the "0%" label when the zero line is close to that edge
      up: scale.up > 0 && zero >= 15 ? signedPct(scale.up) : null,
      down: scale.down > 0 && zero <= 85 ? signedPct(-scale.down) : null,
      zero: zero < 5 ? "top" : zero > 95 ? "bottom" : "line",
    },
    bars,
    runs,
    dayNumbers: rows.length <= 10 ? "always" : rows.length <= 20 ? "wide" : "never",
    sentence: lines.join(" "),
    note: notes.join(" "),
  };
}
