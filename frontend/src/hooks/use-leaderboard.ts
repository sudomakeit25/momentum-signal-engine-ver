"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

export interface LeaderboardStats {
  total_tracked: number;
  resolved: number;
  pending: number;
  expired?: number;   // closed as neither a win nor a loss (the stock stopped trading, or the price ended where it began)
  stats: {
    win_rate: number;
    total_wins: number;
    total_losses: number;
    periods: Record<string, { total: number; wins: number; win_rate: number }>;
  };
  by_setup: Record<string, { total: number; wins: number; win_rate: number }>;
  recent: Array<{
    symbol: string;
    action: string;
    setup_type: string;
    entry: number;
    target: number;
    stop_loss: number;
    confidence: number;
    recorded_at: string;
    outcome: string | null;
    exit_price: number | null;
    resolved_at: string | null;
    current_price: number | null;
    unrealized_pnl_pct: number | null;
  }>;
}

export function useLeaderboard() {
  return useQuery({
    queryKey: ["leaderboard"],
    queryFn: () => apiFetch<LeaderboardStats>("/leaderboard"),
    refetchInterval: 2 * 60_000,
  });
}
