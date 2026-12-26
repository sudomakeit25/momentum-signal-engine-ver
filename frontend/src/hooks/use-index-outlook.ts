"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

/** One average and which side of it the last close is on (GET /market/outlook). */
export interface OutlookAverage {
  name: string; // "200-day", "55-day", "20-week"
  unit: "session" | "week";
  value: number;
  above: boolean;
  distance_pct: number;
  since: string; // first session (or the last session of the first week) of the run on this side
  periods: number;
  whole_history: boolean; // the run is as long as the history read: it began earlier
  under_way: boolean; // the run began in the session still open, or in the current week: no close has held it yet
}

export interface OutlookPattern {
  type: string;
  name: string;
  bias: "bullish" | "bearish";
  level: number; // a close beyond it confirms the pattern
  confirmed: boolean;
  so_far: boolean; // only the price of a session still open is beyond the level: no close has confirmed it
  target: number;
  to_target_pct: number;
}

/** One low (or high) of a divergence: the price's, and RSI's own near it with the day it was read on. */
export interface OutlookTurn {
  day: string;
  price: number;
  rsi: number;
  rsi_day: string; // within two sessions of `day`
}

export interface OutlookDivergence {
  kind: "bullish" | "bearish";
  price: "equal" | "lower" | "higher";
  first: OutlookTurn;
  second: OutlookTurn;
}

export interface OutlookLevel {
  price: number;
  label: string;
  reason: string;
  distance_pct: number;
}

export interface IndexOutlookCard {
  symbol: string;
  name: string;
  ok: boolean;
  note?: string; // why there is no card, when ok is false
  price?: number;
  day?: string;
  sessions?: number; // the daily bars it was read from
  in_progress?: boolean; // the last session is not over: the price is the price so far
  analysis?: boolean; // false: patterns and lines could not be worked out (not "none found")
  averages?: OutlookAverage[];
  patterns?: OutlookPattern[];
  rsi?: { value: number | null; divergence: OutlookDivergence | null };
  levels?: { above: OutlookLevel[]; below: OutlookLevel[] };
  reading?: string[];
}

export interface IndexOutlook {
  ok: boolean; // false: not one index could be read
  indexes: IndexOutlookCard[];
  missing: string[];
  note: string;
}

/** Whether every index has its card: the server keeps such an answer 10 minutes, any other about 90 seconds. */
export function isWhole(data: IndexOutlook | undefined): boolean {
  const cards = data?.indexes;
  return Array.isArray(cards) && cards.length > 0 && cards.every((card) => card?.ok === true);
}

export function useIndexOutlook() {
  return useQuery({
    queryKey: ["index-outlook"],
    queryFn: () => apiFetch<IndexOutlook>("/market/outlook"),
    // A whole answer is asked for again when the server's copy is due; one with an index missing, sooner. So is a
    // failed request, whatever answer came before it: the page shows the failure, not that answer.
    staleTime: (query) => (isWhole(query.state.data) ? 10 * 60 * 1000 : 60 * 1000),
    refetchInterval: (query) =>
      query.state.status !== "error" && isWhole(query.state.data) ? 10 * 60 * 1000 : 2 * 60 * 1000,
  });
}
