"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

/** GET /mining-earnings. "usd" is what one PH/s earns a day. Times are in seconds. */
export interface MiningEarnings {
  ok: boolean;
  note?: string;
  stale?: boolean; // the last reading failed: these are the figures from read_at
  read_at?: string;
  hash_price?: {
    usd: number;
    coins: number;
    low: number;
    low_on: string;
    high: number;
    high_on: string;
    month_ago: number | null;
    month_on: string | null; // its day: 30 days back, or up to three days more
    month_pct: number | null;
    days_lower_pct: number;
  };
  price?: number;
  subsidy?: number;
  fee_share_pct?: number;
  difficulty?: {
    last_pct: number;
    last_at: number;
    next_pct: number;
    next_at: number;
    blocks_left: number;
    early: boolean; // too early in the period for more than a rough estimate
    earnings_pct: number;
    changes: { at: number; pct: number }[];
  };
  fleet?: { company: string; symbol: string; hashrate_eh: number; joules_per_th: number; as_of: string; source: string };
  series?: [string, number][];
}

export function useMiningEarnings() {
  return useQuery({
    queryKey: ["mining-earnings"],
    queryFn: () => apiFetch<MiningEarnings>("/mining-earnings"),
    staleTime: 5 * 60 * 1000,
    // The server reads its source every ten minutes. Old figures, or none, mean that somebody else's reading is under way, or that one failed.
    refetchInterval: (query) => (query.state.status !== "error" && query.state.data?.ok && !query.state.data.stale ? 10 : 1) * 60 * 1000,
  });
}
