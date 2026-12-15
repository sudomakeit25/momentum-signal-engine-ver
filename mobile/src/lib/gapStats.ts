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
  | "overnight_avg"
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
  overnight_trimmed?: number;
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
  overnight_avg: "Biggest avg night",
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

// GET /overnight-picks (src/scanner/overnight_picks.py): sent to Telegram at 15:25.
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
  avg_after_costs?: number | null;
  last_close: number;
  earnings_known?: boolean;
};
export type OvernightBigPick = {
  symbol: string;
  avg_night: number;
  avg_after_costs?: number | null;
  typical_night?: number | null;
  few_nights?: boolean;
  beyond_chance: boolean;
  recent_avg_night: number;
  recent_sessions: number;
  up: number;
  sessions: number;
  avg_up_night: number | null;
  avg_down_night: number | null;
  last_close: number;
  earnings_known?: boolean;
};
export type OvernightPicks = {
  ok: boolean;
  retry?: boolean;
  picks: OvernightPick[];
  big?: OvernightBigPick[];
  spy_avg_night?: number | null;
  record_big?: { nights: number; up: number; avg: number | null; avg_after_costs?: number | null };
  cost_bp?: number;
  night_cost?: number;
  left_out: { symbol: string; why: string; list?: "picks" | "big" }[];
  notes?: string[];
  record?: { nights: number; up: number; avg: number | null; avg_after_costs?: number | null };
  note?: string;
};

// "up 63/100 nights (+6 on SPY), within chance"
export function pickLine(p: OvernightPick): string {
  return `up ${p.up}/${p.sessions} nights (+${Math.round(p.edge)} on SPY), ${p.beyond_chance ? "beyond" : "within"} chance`;
}

// "avg night +0.43%, typical +0.13% (mostly a few big nights), within chance · up nights +2.25% / down -1.63%"
export function bigPickLine(p: OvernightBigPick): string {
  const few = p.few_nights ? " (mostly a few big nights)" : "";
  return (
    `avg night ${signedPct(p.avg_night, 2)}${afterCosts(p.avg_after_costs)}, typical ${signedPct(p.typical_night ?? null, 2)}${few}, ` +
    `${p.beyond_chance ? "beyond" : "within"} chance · ` +
    `up nights ${signedPct(p.avg_up_night, 2)} / down ${signedPct(p.avg_down_night, 2)}`
  );
}

// "avg night +0.43%, typical +0.13%": the average, and without the biggest and smallest 5% of nights
export function avgTypical(r: Pick<OvernightRow, "overnight_avg" | "overnight_trimmed">): string {
  return `avg night ${signedPct(r.overnight_avg ?? null, 2)}, typical ${signedPct(r.overnight_trimmed ?? null, 2)}`;
}

// One line per list: "Left out: A (why)" and "Left out of the biggest average nights: B (why)".
// An entry without a list (an older server) belongs to the first list.
export function leftOutLines(xs: OvernightPicks["left_out"]): string[] {
  const join = (ys: OvernightPicks["left_out"]) => ys.map((x) => `${x.symbol} (${x.why})`).join("; ");
  const first = xs.filter((x) => (x.list ?? "picks") === "picks");
  const big = xs.filter((x) => x.list === "big");
  return [
    ...(first.length ? [`Left out: ${join(first)}`] : []),
    ...(big.length ? [`Left out of the biggest average nights: ${join(big)}`] : []),
  ];
}

export function recordLine(r: OvernightPicks["record"]): string {
  return r && r.nights > 0 && r.avg != null
    ? `Picks so far: up ${r.up} of ${r.nights} nights, avg ${signedPct(r.avg, 2)}${afterCosts(r.avg_after_costs)}`
    : "No scored picks yet";
}

// " (+0.12% after costs)": an average night less a buy at the close and a sell
// at the open; nothing from an older server without the figure.
export function afterCosts(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "" : ` (${signedPct(v, 2)} after costs)`;
}

// "After costs: 2bp on each buy and sell, 0.04% a night", or "" from an older server.
export function costLine(d: Pick<OvernightPicks, "cost_bp" | "night_cost">): string {
  return d.cost_bp != null && d.night_cost != null
    ? `After costs: ${d.cost_bp}bp on each buy and sell, ${d.night_cost.toFixed(2)}% a night`
    : "";
}

// GET /whole-market (src/scanner/whole_market.py): every liquid US stock's
// nights from the close to the open, rebuilt about once a week.
export type WholeMarketSort = "typical" | "t" | "up" | "recent" | "net100" | "avg";
export type WholeMarketRow = {
  symbol: string;
  name: string;
  adr: boolean;
  price: number;
  dollar_volume_m: number;
  sessions: number;
  up: number;
  avg_night: number;
  typical_night: number;
  first_half: number;
  second_half: number;
  recent_sessions: number;
  recent_avg_night: number;
  net100: number;
  net20: number;
  t: number | null;
  avg_up_night: number | null;
  avg_down_night: number | null;
  few_nights: boolean;
  fading: boolean;
};
export type WholeMarketSummary = {
  stocks_listed?: number;
  liquid?: number;
  batches_failed?: number;
  passed?: number;
  kept?: number;
  t2?: number;
  t3?: number;
  chance_t2?: number;
  chance_t3?: number;
  spy?: { avg_night: number; typical_night: number; up: number; net100: number; net20: number };
};
export type WholeMarket = {
  ok: boolean;
  retry?: boolean;
  building?: boolean;
  note?: string;
  rules?: string;
  built_at?: string;
  through?: string;
  cost_bp?: number;
  night_cost?: number;
  summary?: WholeMarketSummary;
  rows: WholeMarketRow[];
};

export const MARKET_SORT_LABEL: Record<WholeMarketSort, string> = {
  typical: "Typical night",
  t: "Clearest vs SPY",
  up: "Most up nights",
  recent: "Last 20 nights",
  net100: "100 nights",
  avg: "Biggest avg night",
};

// "typical +0.50%, avg +0.53% · halves +0.54% / +0.51% · up 65/100"
export function marketLine(r: WholeMarketRow): string {
  return (
    `typical ${signedPct(r.typical_night, 2)}, avg ${signedPct(r.avg_night, 2)} · ` +
    `halves ${signedPct(r.first_half, 2)} / ${signedPct(r.second_half, 2)} · up ${r.up}/${r.sessions}`
  );
}

// "after costs: +58.1% over 100 nights, +3.6% over the last 20 · 2.3 SE vs SPY"
export function marketReturns(r: WholeMarketRow): string {
  const t = num(r.t) ? ` · ${r.t.toFixed(1)} SE vs SPY` : "";
  return `after costs: ${signedPct(r.net100)} over ${r.sessions} nights, ${signedPct(r.net20)} over the last ${r.recent_sessions}${t}`;
}

// "ADR · few big nights · fading", or ""
export function marketFlags(r: Pick<WholeMarketRow, "adr" | "few_nights" | "fading">): string {
  return [r.adr ? "ADR" : "", r.few_nights ? "few big nights" : "", r.fading ? "fading" : ""].filter(Boolean).join(" · ");
}

// "27 beat SPY by 2+ standard errors where luck alone gives about 44: no more than luck"
export function chanceLine(s: WholeMarketSummary | undefined): string {
  if (!s || !num(s.t2) || !num(s.chance_t2)) return "";
  const verdict = s.t2 <= s.chance_t2 ? "no more than luck, a list to watch" : "more than luck alone";
  return `${s.t2} beat SPY by 2+ standard errors where luck alone gives about ${s.chance_t2}: ${verdict}`;
}

// "1,929 stocks scanned, 499 pass · nights through Fri, Dec 12" (and "· 2 batches unread")
export function marketSummary(d: Pick<WholeMarket, "summary" | "through">): string {
  const s = d.summary ?? {};
  const n = (v?: number) => (num(v) ? v.toLocaleString("en-US") : "--");
  const through = d.through ? new Date(`${d.through}T12:00:00`) : null;
  const when = through && !Number.isNaN(through.getTime())
    ? ` · nights through ${through.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" })}`
    : "";
  const unread = num(s.batches_failed) && s.batches_failed > 0 ? ` · ${s.batches_failed} batches unread` : "";
  return `${n(s.liquid)} stocks scanned, ${n(s.passed)} pass${when}${unread}`;
}
