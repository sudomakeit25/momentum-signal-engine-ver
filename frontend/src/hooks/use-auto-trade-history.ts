"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

export interface HistoryTrade {
  date: string;
  symbol: string;
  setup: string;
  side: string;
  qty: number;
  entry_price: number | null;
  entry_time: number | null;
  stop: number | null;
  target: number | null;
  exit_price: number | null;
  exit_qty: number;
  exit_reason: string;
  exit_reasons: Record<string, number>;
  exit_time: number | null;
  outcome: "closed" | "open" | "closed outside the bot";
  open_qty: number;
  pnl: number | null;
  r_multiple: number | null;
  client_order_id: string;
  // the quote when the bot ordered, its limit, and the fill against the quote
  intended_price?: number | null;
  limit_price?: number | null;
  slippage?: number | null;
  slippage_pct?: number | null;
  slippage_usd?: number | null;
}

export interface HistoryGroup {
  date?: string;
  setup?: string;
  trades: number;
  closed: number;
  open: number;
  wins: number;
  losses: number;
  win_rate: number | null;
  pnl: number;
  avg_r: number | null;
}

export interface HistoryTotals {
  trades: number;
  closed: number;
  open: number;
  closed_outside: number;
  not_filled: number;
  wins: number;
  losses: number;
  win_rate: number | null;
  pnl: number;
  avg_r: number | null;
  slipped_trades?: number;
  avg_slippage_pct?: number | null;
  slippage_usd?: number;
  best: { symbol: string; date: string; pnl: number } | null;
  worst: { symbol: string; date: string; pnl: number } | null;
}

export interface AutoTradeHistory {
  data_ok: boolean;
  days: number;
  note: string | null;
  since?: string;
  as_of?: string;
  totals?: HistoryTotals;
  by_day?: HistoryGroup[];
  by_setup?: HistoryGroup[];
  trades?: HistoryTrade[];
}

export interface ChopSkip {
  ts: string;
  date: string;
  symbol: string;
  setup: string;
  where: "alert" | "auto-trader";
  direction?: string;
  score: number | null;
  efficiency?: number | null;
}

export function useChopSkips(days: number) {
  return useQuery({
    queryKey: ["chop-skips", days],
    queryFn: () => apiFetch<{ days: number; skips: ChopSkip[] }>("/chop/skips", { days: Math.min(days, 60) }),
    refetchInterval: 60 * 1000,
  });
}

export function useAutoTradeHistory(days: number) {
  return useQuery({
    queryKey: ["auto-trade-history", days],
    queryFn: () => apiFetch<AutoTradeHistory>("/trading/auto/history", { days }),
    refetchInterval: 60 * 1000,
  });
}
