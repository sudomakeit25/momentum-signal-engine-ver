"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

export interface SpikeEvent {
  symbol: string;
  kind: string;
  direction: "up" | "down";
  price: number;
  time: string;
  detail: string;
  headline?: string;
  multiple?: number;
  level?: number;
  chop?: number;
  choppy?: boolean;
}

export interface StretchedRow {
  symbol: string;
  price: number;
  move_5d_pct: number;
  direction: "up" | "down";
  headline?: string;
  chop?: number;
  choppy?: boolean;
}

export interface SympathyRow {
  group: string;
  leader: string;
  leader_change_pct: number;
  leader_rvol: number;
  laggards: { symbol: string; change_pct: number }[];
  headline?: string;
}

export interface SpikeWatch {
  events: SpikeEvent[];
  stretched: StretchedRow[];
  sympathy: SympathyRow[];
  data_ok: boolean;
  notes: string[];
  market_open: boolean;
  as_of: string;
}

export function useSpikeWatch() {
  return useQuery({
    queryKey: ["spike-watch"],
    queryFn: () => apiFetch<SpikeWatch>("/scanner/spike-watch"),
    refetchInterval: 60_000,
  });
}

export interface PremarketGap {
  symbol: string;
  name: string;
  direction: "up" | "down";
  gap_pct: number;
  prior_close: number;
  price: number;
  pre_volume: number;
  day_share_pct: number;
  time: string;
  open_price: number | null;
  now_pct: number;
  reported: boolean;
  surprise_pct: number | null;
  headline?: string;
}

export interface PremarketGaps {
  gaps: PremarketGap[];
  data_ok: boolean;
  notes: string[];
  phase: "closed" | "premarket" | "open" | "after" | "";
  as_of: string;
  data_as_of?: string;
  delay_minutes?: number | null;
}

export function usePremarketGaps() {
  return useQuery({
    queryKey: ["premarket-gaps"],
    queryFn: () => apiFetch<PremarketGaps>("/scanner/premarket-gaps"),
    refetchInterval: 2 * 60_000,
  });
}

export interface HorizonStat {
  n: number;
  win_pct: number | null;
  avg_pct: number | null;
  // against the market over the same windows (src/scanner/scorecard.py):
  // vs_market, the stock's result minus its beta x SPY's (with the average
  // beta); vs_spy, minus SPY's; each the average and the share that beat it
  // (daily windows only; left_out: alerts with |beta| > 4, mostly leveraged and inverse funds)
  vs_market?: { n: number; avg: number; beat_pct: number; beta: number; left_out?: number } | null;
  vs_spy?: { n: number; avg: number; beat_pct: number } | null;
}

export interface ScorecardRow {
  kind: string;
  direction: "up" | "down";
  alerts: number;
  m15: HorizonStat;
  h1: HorizonStat;
  eod: HorizonStat;
  d1: HorizonStat;
  d5: HorizonStat;
  first_touch: { n: number; target: number; stop: number; neither: number } | null;
}

export interface ScorecardRecord {
  id: string;
  ts: string;
  date: string;
  symbol: string;
  kind: string;
  direction: "up" | "down";
  price: number;
  stop: number | null;
  target: number | null;
  outcome: Partial<Record<"m15" | "h1" | "eod" | "d1" | "d5", number>> & {
    first_touch?: string;
    // the price and time a delayed-price alert is graded from (scorecard.real_entry)
    entry?: { price: number | null; at: string | null };
    spy?: Partial<Record<"m15" | "h1" | "eod" | "d1" | "d5" | "night" | "entry", number>>;
  };
  final: boolean;
}

export interface Scorecard {
  days: number;
  whole?: boolean; // false: some alerts could not be read just now
  total_alerts: number;
  first_date: string;
  summary: ScorecardRow[];
  // alerts split by whether the tape was Choppy when they fired
  by_chop?: { choppy: boolean; alerts: number; m15: HorizonStat; h1: HorizonStat; eod: HorizonStat; d1: HorizonStat; d5: HorizonStat }[];
  recent: ScorecardRecord[];
  horizons: Record<string, string>;
}

/** `refresh` false: as the server has it, without making it fetch prices for new results first. */
export function useScorecard(days: number, refresh = true) {
  return useQuery({
    queryKey: ["scorecard", days, refresh],
    queryFn: () => apiFetch<Scorecard>("/scorecard", { days, refresh: refresh ? undefined : "false" }),
    staleTime: 5 * 60 * 1000,
  });
}
