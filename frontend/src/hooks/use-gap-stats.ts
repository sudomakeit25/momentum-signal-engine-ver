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
