"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

/** What followed a set of past sessions (src/scanner/what_followed.py, `outcome`). */
export interface FollowedOutcome {
  cases: number;
  enough: boolean;                 // false: too few cases for odds; only `cases` is sent
  green_pct?: number;
  green_low?: number;
  green_high?: number;
  avg_next?: number;
  median_next?: number;
  cases_5?: number;
  avg_5?: number | null;
  green_5_pct?: number | null;
}

export type FollowedBucket = "deep_fall" | "fall" | "middle" | "rise" | "sharp_rise";
export type CoinMove = "down" | "flat" | "up";

export interface FollowedCoinRow extends FollowedOutcome {
  coin: CoinMove;
  sessions: number;
}

export interface FollowedRow extends FollowedOutcome {
  bucket: FollowedBucket;
  sessions: number;
  by_coin: FollowedCoinRow[];
}

export interface FollowedLean {
  sessions: number;
  green_pct: number | null;
}

export type FollowedVerdict = "better" | "no better" | "worse";

/** One group's own record in the check: the checked sessions that were in it, as it was cut at the time. */
export interface FollowedGroupRecord {
  bucket: FollowedBucket;
  sessions: number;
  green_pct: number | null;
  green_low: number | null;
  green_high: number | null;
  usual_pct: number | null;        // the plain share of green days on those same sessions
  against_usual: "above" | "below" | "within" | null;   // null: too few sessions to judge
}

export interface FollowedCheck {
  sessions: number;
  from: string;
  to: string;
  green_pct: number;
  brier_usual: number;
  brier_groups: number;
  brier_with_coin: number;
  skill_groups: number | null;
  skill_with_coin: number | null;
  verdict_groups: FollowedVerdict | null;
  verdict_with_coin: FollowedVerdict | null;
  leaned_up: FollowedLean;
  leaned_down: FollowedLean;
  no_lean: FollowedLean;
  lean_points: number;
  by_group?: FollowedGroupRecord[];
  min_group_sessions?: number;
}

export interface WhatFollowed {
  symbol: string;
  covered: boolean;                // false: the card is not for this stock; nothing else is sent
  coin?: string;
  coin_name?: string;
  ok?: boolean;
  note?: string | null;
  retry?: boolean;                 // with ok false: whether asking again can help (false: not enough history)
  window?: number;
  horizon_long?: number;
  coin_move?: number;
  min_cases?: number;
  sessions?: number;
  first_date?: string;
  last_date?: string;
  coin_sessions?: number;
  latest?: {
    date: string;
    close: number;
    change_pct: number;
    bucket: FollowedBucket | null;
    coin_change_pct: number | null;
    coin: CoinMove | null;
  };
  cuts?: { deep_fall: number; fall: number; rise: number; sharp_rise: number };
  usual?: FollowedOutcome;
  rows?: FollowedRow[];
  check?: FollowedCheck | null;
}

export function useWhatFollowed(symbol: string) {
  return useQuery({
    queryKey: ["what-followed", symbol],
    queryFn: () => apiFetch<WhatFollowed>(`/what-followed/${encodeURIComponent(symbol)}`),
    enabled: !!symbol,
    // It changes once a session; the server keeps a good answer 30 minutes
    // and a failed one 90 seconds, so a failed one is asked again sooner.
    staleTime: (query) => (query.state.data?.covered && query.state.data.ok === false ? 60 * 1000 : 15 * 60 * 1000),
  });
}
