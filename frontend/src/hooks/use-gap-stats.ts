"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

// GET /gap-stats/{symbol} and /overnight-screen (src/scanner/gap_stats.py).
export interface GapSide {
  n: number;
  avg_gap: number | null;
  held: number;
  kept: number;
  filled: number;
}

export interface GapWindow {
  sessions: number;
  from?: string;
  to?: string;
  up: GapSide;
  down: GapSide;
  level: number;
}

export interface GapStats {
  ok: boolean;
  retry?: boolean;
  symbol: string;
  windows?: GapWindow[];
  today?: { date: string; open: number; prev_close: number; gap: number; smaller_than: number | null; of: number } | null;
  first?: string | null;
  last?: string | null;
  note?: string;
}

export interface OvernightRow {
  symbol: string;
  sessions: number;
  opened_higher: number;
  opened_higher_pct: number;
  up_half: number;
  up_half_pct: number;
  down_half: number;
  half_net: number;
  avg_up_night: number | null;
  avg_down_night: number | null;
  median_night: number;
  overnight_trimmed?: number;
  paired_t?: number | null;
  up_night_down_day: number;
  overnight_avg: number;
  day_avg: number;
  overnight_total: number;
  day_total: number;
  night_minus_day: number;
  last_close: number;
  big_up: number;
  big_down: number;
  big_days: number;
  big_swing_days: number | null;
  biggest_up: number;
  biggest_down: number;
  from: string;
  to: string;
}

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

export interface OvernightScreen {
  ok: boolean;
  retry?: boolean;
  sessions?: number;
  sort?: OvernightSort;
  scanned?: number;
  with_data?: number;
  built?: string;
  rows: OvernightRow[];
  baseline?: OvernightRow | null;
  up_step_pct?: number;
  note?: string;
}

export function useGapStats(symbol: string) {
  return useQuery({
    queryKey: ["gap-stats", symbol],
    queryFn: () => apiFetch<GapStats>(`/gap-stats/${encodeURIComponent(symbol)}`),
    enabled: !!symbol,
    staleTime: 10 * 60 * 1000,
    // a passing failure ("could not be loaded") is asked again a minute later;
    // "Not a stock ticker" or "Not enough price history" is not
    refetchInterval: (q) => (q.state.data?.retry ? 60 * 1000 : false),
  });
}

export function useOvernightScreen(sessions: number, sort: OvernightSort, limit = 50) {
  return useQuery({
    queryKey: ["overnight-screen", sessions, sort, limit],
    queryFn: () => apiFetch<OvernightScreen>("/overnight-screen", { sessions, sort, limit }),
    staleTime: 30 * 60 * 1000,
    // "busy, try again in a minute" (or a failed load) is asked again a minute later
    refetchInterval: (q) => (q.state.data?.retry ? 60 * 1000 : false),
  });
}

// GET /overnight-picks (src/scanner/overnight_picks.py): sent to Telegram at 15:25.
export interface OvernightPick {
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
  avg_up_night: number | null;
  avg_down_night: number | null;
  last_close: number;
  earnings_known?: boolean;
}

export interface OvernightBigPick {
  symbol: string;
  avg_night: number;
  avg_after_costs?: number | null;
  spy_avg_night: number;
  edge: number;
  t: number | null;
  beyond_chance: boolean;
  typical_night: number | null;
  few_nights: boolean;
  recent_avg_night: number;
  recent_sessions: number;
  up: number;
  sessions: number;
  avg_up_night: number | null;
  avg_down_night: number | null;
  last_close: number;
  earnings_known?: boolean;
}

export interface OvernightPicks {
  ok: boolean;
  retry?: boolean;
  date?: string;
  next_session?: string;
  spy_up_pct?: number | null;
  spy_sessions?: number | null;
  picks: OvernightPick[];
  left_out: { symbol: string; why: string; list?: "picks" | "big" }[];
  notes?: string[];
  record?: { nights: number; up: number; avg: number | null; avg_after_costs?: number | null };
  big?: OvernightBigPick[];
  spy_avg_night?: number | null;
  spy_typical_night?: number | null;
  record_big?: { nights: number; up: number; avg: number | null; avg_after_costs?: number | null };
  cost_bp?: number;
  night_cost?: number;
  rules_big?: string;
  rules?: string;
  note?: string;
}

export function useOvernightPicks() {
  return useQuery({
    queryKey: ["overnight-picks"],
    queryFn: () => apiFetch<OvernightPicks>("/overnight-picks"),
    staleTime: 10 * 60 * 1000,
    refetchInterval: (q) => (q.state.data?.retry ? 60 * 1000 : false),
  });
}

// GET /whole-market (src/scanner/whole_market.py): every liquid US stock's
// nights from the close to the open, rebuilt about once a week.
export type WholeMarketSort = "typical" | "t" | "up" | "recent" | "net100" | "avg";

export interface WholeMarketRow {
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
}

export interface WholeMarketSummary {
  stocks_listed: number;
  funds_left_out: number;
  others_left_out: number;
  liquid: number;
  passed: number;
  kept: number;
  batches_failed: number;
  t2: number;
  t3: number;
  chance_t2: number;
  chance_t3: number;
  spy: { avg_night: number; typical_night: number; up: number; net100: number; net20: number };
}

export interface WholeMarket {
  ok: boolean;
  retry?: boolean;
  building?: boolean;
  sort?: WholeMarketSort;
  rules?: string;
  note?: string;
  built_at?: string;
  through?: string;
  age_days?: number | null;
  took_seconds?: number;
  cost_bp?: number;
  night_cost?: number;
  summary?: Partial<WholeMarketSummary>;
  rows: WholeMarketRow[];
}

export function useWholeMarket(sort: WholeMarketSort, limit = 100, enabled = true) {
  return useQuery({
    queryKey: ["whole-market", sort, limit],
    queryFn: () => apiFetch<WholeMarket>("/whole-market", { sort, limit }),
    enabled,
    staleTime: 30 * 60 * 1000,
    // the first build takes a minute or two: ask again until it is there
    refetchInterval: (q) => (q.state.data?.retry ? 60 * 1000 : false),
  });
}
