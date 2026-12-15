// Gap statistics and the overnight screen (GET /gap-stats/{symbol} and
// /overnight-screen, src/scanner/gap_stats.py). Keep in step with
// frontend/src/hooks/use-gap-stats.ts.

export type GapSide = { n: number; avg_gap: number | null; held: number; kept: number; filled: number };
export type GapWindow = { sessions: number; up: GapSide; down: GapSide; level: number };
export type GapToday = { date: string; open: number; prev_close: number; gap: number; smaller_than: number | null; of: number };
export type GapStats = {
  ok: boolean;
  retry?: boolean;
  symbol: string;
  windows?: GapWindow[];
  today?: GapToday | null;
  first?: string | null;
  last?: string | null;
  note?: string;
};

export type OvernightSort =
  | "opened_higher"
  | "half_net"
  | "up_half"
  | "night_minus_day"
  | "up_night_down_day"
  | "big_days"
  | "big_up"
  | "big_down";
export type OvernightRow = {
  symbol: string;
  sessions: number;
  opened_higher: number;
  opened_higher_pct: number;
  up_half?: number;
  down_half?: number;
  avg_up_night?: number | null;
  avg_down_night?: number | null;
  median_night?: number;
  up_night_down_day: number;
  overnight_avg: number;
  day_avg: number;
  overnight_total: number;
  day_total: number;
  night_minus_day: number;
  last_close: number;
  big_up?: number;
  big_down?: number;
  big_days?: number;
  big_swing_days?: number | null;
  biggest_up?: number;
  biggest_down?: number;
  from: string;
  to: string;
};
export type OvernightScreen = {
  ok: boolean;
  retry?: boolean;
  sessions?: number;
  sort?: OvernightSort;
  scanned?: number;
  with_data?: number;
  rows: OvernightRow[];
  baseline?: OvernightRow | null;
  note?: string;
};

const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

export function signedPct(v: number | null | undefined, digits = 1): string {
  return num(v) ? `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%` : "--";
}

// "7 (35%)" of n; "--" when there is nothing to count.
export function share(k: number, n: number): string {
  return n > 0 ? `${k} (${Math.round((k / n) * 100)}%)` : "--";
}

export function windowLine(w: GapWindow): string {
  return `Last ${w.sessions}: opened higher ${share(w.up.n, w.sessions)}, lower ${share(w.down.n, w.sessions)}`;
}

export function sideLine(s: GapSide, up: boolean): string {
  if (!s.n) return `${up ? "Gap ups" : "Gap downs"}: none`;
  return (
    `${up ? "Gap ups" : "Gap downs"} avg ${signedPct(s.avg_gap, 2)}: kept going ${share(s.held, s.n)}, ` +
    `closed ${up ? "above" : "below"} prior close ${share(s.kept, s.n)}, filled ${share(s.filled, s.n)}`
  );
}

export function todayLine(t: GapToday | null | undefined): string {
  if (!t || !num(t.gap)) return "";
  const dir = t.gap > 0 ? "ups" : "downs";
  const rank = t.smaller_than != null && t.of > 0 ? `, bigger than ${t.smaller_than} of the last ${t.of} gap ${dir}` : "";
  return `Today opened ${signedPct(t.gap, 2)} ($${t.open.toFixed(2)} vs $${t.prev_close.toFixed(2)})${rank}`;
}

export const SORT_LABEL: Record<OvernightSort, string> = {
  opened_higher: "Up most nights",
  half_net: "Net 0.5% nights",
  up_half: "Up 0.5%+ nights",
  night_minus_day: "Night vs day",
  up_night_down_day: "Up night, down day",
  big_days: "Most 5% days",
  big_up: "Up 5%+",
  big_down: "Down 5%+",
};

// "12 5% days (4 up, 8 down)"
export function bigDays(r: Pick<OvernightRow, "big_days" | "big_up" | "big_down">): string {
  return `${r.big_days ?? 0} 5% days (${r.big_up ?? 0} up, ${r.big_down ?? 0} down)`;
}

// "biggest +20.3% / -17.8% · swung 5%+ on 19"
export function bigDetail(r: Pick<OvernightRow, "biggest_up" | "biggest_down" | "big_swing_days">): string {
  const swing = r.big_swing_days == null ? "" : ` · swung 5%+ on ${r.big_swing_days}`;
  return `biggest ${signedPct(r.biggest_up ?? null)} / ${signedPct(r.biggest_down ?? null)}${swing}`;
}

// "63% (63/100)": how many nights it opened above the prior close, any amount.
export function upNights(r: Pick<OvernightRow, "opened_higher" | "opened_higher_pct" | "sessions">): string {
  return `${Math.round(r.opened_higher_pct)}% (${r.opened_higher}/${r.sessions})`;
}

// "avg up night +0.78%, avg down night -0.87%" (means: one big night can pull them)
export function nightSizes(r: Pick<OvernightRow, "avg_up_night" | "avg_down_night">): string {
  return `avg up night ${signedPct(r.avg_up_night ?? null, 2)}, avg down night ${signedPct(r.avg_down_night ?? null, 2)}`;
}

// GET /overnight-picks (src/scanner/overnight_picks.py): sent to Telegram at 15:35.
export type OvernightPick = {
  symbol: string;
  up: number;
  sessions: number;
  up_pct: number;
  recent_up: number;
  recent_sessions: number;
  edge: number;
  beyond_chance: boolean;
  avg_night: number;
  last_close: number;
  earnings_known?: boolean;
};
export type OvernightPicks = {
  ok: boolean;
  retry?: boolean;
  picks: OvernightPick[];
  left_out: { symbol: string; why: string }[];
  notes?: string[];
  record?: { nights: number; up: number; avg: number | null };
  note?: string;
};

// "up 63/100 nights (+6 on SPY), within chance"
export function pickLine(p: OvernightPick): string {
  return `up ${p.up}/${p.sessions} nights (+${Math.round(p.edge)} on SPY), ${p.beyond_chance ? "beyond" : "within"} chance`;
}

export function recordLine(r: OvernightPicks["record"]): string {
  return r && r.nights > 0 && r.avg != null
    ? `Picks so far: up ${r.up} of ${r.nights} nights, avg ${signedPct(r.avg, 2)}`
    : "No scored picks yet";
}
