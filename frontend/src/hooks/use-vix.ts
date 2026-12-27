"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

/** Days that followed evenings of one kind. A null: too few of them to tell. */
export interface VixGroup {
  days: number;
  typical_pct: number | null; // the middle one of their sizes
  up_pct: number | null; // the share that closed higher
  size_pct: number | null; // the position that swings by as much money as 100% on a calm day
  from?: number;
  to?: number | null; // null: no upper end
  large_pct?: number | null;
}

export interface VixSize {
  vix: number;
  day: string;
  zone: number; // the row of `zones` it is in
  zones: VixGroup[];
  large_is: number | null; // a large day moved more than this, in percent
  up_pct: number;
  from: string;
  to: string;
  days: number;
  behind: boolean; // the last session's figure is not out yet
}

export interface RangeDay {
  day: string;
  expected_pct: number;
  move_pct: number;
  inside: boolean;
}

export interface VixRange {
  vix1d: number;
  day: string;
  pct: number;
  close: number | null; // null until Cboe has published that day's S&P close, a few hours after the one-day VIX
  points: number | null;
  low: number | null;
  high: number | null;
  spy: { close: number; low: number; high: number } | null;
  for_day: string | null; // null when the exchange's calendar cannot be read
  over: boolean; // that session has closed; the next range is not out yet
  record: {
    days: number;
    from: string | null;
    to: string | null;
    inside: number;
    inside_pct: number | null;
    one_and_half_pct: number | null;
    twice_pct: number | null;
    weekday_days: number;
    weekday_pct: number | null;
    worst: { day: string; move_pct: number; times: number } | null;
  };
  recent: RangeDay[]; // newest first
}

/** GET /market/vix */
export interface Vix {
  ok: boolean;
  note: string | null;
  size: VixSize | null;
  range: VixRange | null;
}

/** GET /market/vix/{symbol}: how much the VIX, and the stock's own last 20 days, say about the size of its next day. */
export interface VixStock {
  symbol: string;
  ok: boolean;
  note: string | null;
  zone?: number; // the row of `by_vix` that the VIX of `vix_day` is in
  vix_day?: string;
  day?: string; // its last session
  from?: string;
  days?: number;
  typical_pct?: number;
  by_vix?: VixGroup[];
  vix_says?: number;
  vix_word?: "nothing" | "a little" | "a lot";
  by_own?: VixGroup[];
  own_now_pct?: number;
  own_now?: number;
  own_says?: number;
  own_word?: "nothing" | "a little" | "a lot";
}

const MINUTE = 60 * 1000;

export function useVix() {
  return useQuery({
    queryKey: ["vix"],
    queryFn: () => apiFetch<Vix>("/market/vix"),
    staleTime: 5 * MINUTE,
    // Cboe publishes in the evening. A part that is missing is asked for sooner, and so is a failed request, whatever
    // answer came before it: the page shows the failure, not that answer.
    refetchInterval: (query) => (query.state.status !== "error" && query.state.data?.ok ? 10 : 2) * MINUTE,
  });
}

export function useVixStock(symbol: string) {
  return useQuery({
    queryKey: ["vix", symbol],
    queryFn: () => apiFetch<VixStock>(`/market/vix/${encodeURIComponent(symbol)}`),
    enabled: symbol !== "",
    staleTime: (query) => (query.state.data?.ok ? 30 : 1) * MINUTE,
    refetchInterval: 10 * MINUTE,
  });
}
