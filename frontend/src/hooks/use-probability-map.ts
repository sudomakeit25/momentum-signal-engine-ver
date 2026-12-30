"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

export interface MapRow {
  level_pct: number;
  price: number;
  // one per horizon; null if it could not be computed
  odds: (number | null)[];
  usual: (number | null)[];
}

export interface MapBin {
  lo: number;
  hi: number;
  n: number;
  said: number;
  happened: number;
}

export interface MapCheck {
  sessions: number;
  from?: string;
  to?: string;
  skill?: number | null;
  skill_10?: number | null;
  verdict?: string | null;
  bins?: MapBin[];
  big_day?: {
    sessions: number;
    happened: number;
    from: string;
    to: string;
    skill: number | null;
    verdict: string | null;
    open_skill: number | null;
    open_verdict: string | null;
  };
}

export interface LiveWindow {
  sessions: number;
  days: number;
  cells: number;
  skill: number | null;
}

// Totals from forecasts saved after each close and scored once their windows finished.
export interface LiveSummary {
  days: Record<string, number>;
  cells: number;
  skill: number | null;
  skill_10: number | null;
  verdict: string | null;
  by_window: LiveWindow[];
  bins: MapBin[];
  next: {
    days: number;
    open_days: number;
    happened: number;
    skill: number | null;
    verdict: string | null;
    open_skill: number | null;
    open_verdict: string | null;
  };
  min_days: number;
}

// One stock's live record; days is null when the stock is not in the daily record.
export type LiveRecord =
  | ({ since: string; last_saved: string } & LiveSummary)
  | { since: string; last_saved: string; days: null };

// The last finished session beside the odds given after the close before it.
export interface MapLastSession {
  date: string;
  from: string; // the close the odds and the moves count from
  from_close: number;
  close: number;
  high_pct: number;
  low_pct: number;
  close_pct: number;
  // from +30% down to -30%, as in the grid; came: it traded at or beyond the level
  rows: { level_pct: number; said: number | null; usual: number | null; came: boolean }[];
  big_day: { up: number | null; down: number | null; came: "up" | "down" | null }; // a close that far away
  saved: boolean; // the odds are the ones saved after that close; if not, worked out later from what was known then
  // the largest move up and down with odds over 50%, where there is one; a server from before them does not send it
  over_half?: { level_pct: number; came: boolean }[];
  over_half_saved?: boolean; // as `saved`, for these moves
}

export interface ProbabilityMapOk {
  symbol: string;
  data_ok: true;
  note: null;
  as_of: string;
  last_close: number;
  history_sessions: number;
  history_from: string;
  vol_pct: number;
  vol_usual_pct: number;
  levels: number[];
  horizons: number[];
  rows: MapRow[];
  over_half?: { up: number[]; down: number[] }; // the largest move with odds over 50%, one per horizon; 0: under 0.1%
  big_day: {
    level_pct: number;
    up: number;
    down: number;
    usual_up: number;
    usual_down: number;
    cases: number;
  };
  today: {
    date: string | null;
    open: number;
    gap_pct: number;
    up: number;
    down: number;
    cases: number;
  } | null;
  last_session?: MapLastSession | null; // a server from before it existed does not send it
  calibration: MapCheck | null;
  earnings: { known: boolean; date: string | null; sessions_away: number | null };
  in_progress: boolean;
  live: LiveRecord | null;
}

// retry: the server was busy or a download failed; worth asking again shortly.
export type ProbabilityMap =
  | ProbabilityMapOk
  | { symbol: string; data_ok: false; note: string; retry?: boolean };

export function useProbabilityMap(symbol: string) {
  return useQuery({
    queryKey: ["probability-map", symbol],
    queryFn: () => apiFetch<ProbabilityMap>(`/probability-map/${encodeURIComponent(symbol)}`),
    enabled: !!symbol,
    // The server caches a good answer for 10 minutes; a failed one is retried sooner.
    staleTime: (query) => (query.state.data?.data_ok === false ? 30 * 1000 : 10 * 60 * 1000),
    // A busy or failed build is temporary: ask again every 5 seconds for the
    // first minute, then every 30 seconds for about five more, then stop.
    refetchInterval: (query) => {
      const d = query.state.data;
      if (!d || d.data_ok || !d.retry || query.state.dataUpdateCount > MAX_TRIES) return false;
      return query.state.dataUpdateCount <= 12 ? 5000 : 30000;
    },
  });
}

export const MAX_TRIES = 22;

// True once the panel has stopped asking again for a map that kept failing.
export function useProbabilityMapGaveUp(symbol: string): boolean {
  const tries = useQueryClient().getQueryState(["probability-map", symbol])?.dataUpdateCount ?? 0;
  return tries > MAX_TRIES;
}
