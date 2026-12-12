"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

// GET /buy-check/{symbol} (src/scanner/buy_check.py).
export interface BuyCheck {
  ok: boolean;
  symbol: string;
  verdict: "buy" | "wait" | "avoid";
  reasons: string[];
  checked_at?: string;
  session_open?: boolean;
  bars_to?: string | null;
  live_price?: number | null;
  price?: number | null;
  price_source?: "live" | "chart" | "daily" | null;
  pattern?: { pattern_type: string; move_pct: number } | null;
  plan?: { entry: number | null; stop: number | null; target: number | null } | null;
  choppy?: boolean | null;
  chop_score?: number | null;
  daily?: { verdict?: string; grade?: string; trend?: string } | null;
  track_record?: string[];
  note?: string;
}

export function useBuyCheck(symbol: string) {
  return useQuery({
    queryKey: ["buy-check", symbol],
    queryFn: () => apiFetch<BuyCheck>(`/buy-check/${encodeURIComponent(symbol)}`),
    enabled: !!symbol,
    // The server answers from a one-minute cache; the chart's bars move every 5 minutes.
    staleTime: 60 * 1000,
    refetchInterval: 5 * 60 * 1000,
  });
}
