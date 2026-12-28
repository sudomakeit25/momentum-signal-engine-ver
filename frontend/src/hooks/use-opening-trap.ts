"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

export interface TrapStats {
  n: number;
  won_pct: number;
  avg_pct: number;
  /** twice the average's standard error, by day; null while there are too few days */
  give_pct: number | null;
  goal: number;
  stop: number;
  time: number;
}

export interface TrapTrade {
  day: string;
  symbol: string;
  up: boolean;
  in: string;
  price: number;
  stop: number;
  goal: number;
  out: string;
  exit: number;
  how: "goal" | "stop" | "time";
  pct: number;
}

export interface OpeningTrap {
  ok: boolean;
  since: string;
  needed: number;
  costs_pct: number;
  stocks: string[];
  tested: { from: string; to: string; sessions: number; all: TrapStats; clsk: TrapStats };
  sessions: number;
  latest: string | null;
  /** sessions that are over and not on record yet; null while the exchange's calendar cannot be read */
  waiting: string[] | null;
  /** the first `needed` sessions, judged once; null until they are over */
  judged: { holds: boolean; avg_pct: number | null; give_pct: number | null } | null;
  all: TrapStats | null;
  clsk: TrapStats | null;
  trades: TrapTrade[];
}

/** Its record was read, and no session is missing from it as far as the calendar tells. */
export const whole = (d: OpeningTrap) => d.ok && d.waiting?.length === 0;

const MINUTE = 60 * 1000;

export function useOpeningTrap() {
  return useQuery({
    queryKey: ["opening-trap"],
    queryFn: () => apiFetch<OpeningTrap>("/scorecard/opening-trap"),
    staleTime: 5 * MINUTE,
    // what failed, here or on the server, and what is still to come is asked for again
    refetchInterval: ({ state: { status, data } }) => (status === "error" || (data && !whole(data)) ? MINUTE : false),
  });
}
