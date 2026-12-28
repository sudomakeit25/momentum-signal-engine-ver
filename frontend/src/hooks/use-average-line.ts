"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

/** What the stock did in the 21 sessions after some closes: how many were looked at, and how often it was 20% or more lower or higher. */
export interface After {
  n: number;
  fell: number;
  rose: number;
}

/** A stock against the average of its last 20 closes. The sign: the first close under it after five or more over it. */
export interface AverageLine {
  ok: true;
  symbol: string;
  note: null;
  as_of: string; // the last close
  close: number;
  average: number;
  under: boolean;
  run: number; // closes in a row on that side
  since: string; // the first of them
  before: number | null; // closes in a row on the other side before that; null when the prices do not go back that far
  sign: boolean; // those under it now began with a sign
  turn: number; // the lowest price at which the next close is not under the average: in cents, under a dollar in hundredths of one
  from: string; // the signs are counted from this day on
  last: string | null; // the last sign
  after: After; // after the signs, without those of the last 21 sessions
  any: After; // after any day
}

const MINUTE = 60 * 1000;

/** GET /average-line. It changes once a day; what failed is asked for sooner. */
export function useAverageLine(symbol: string) {
  return useQuery({
    queryKey: ["average-line", symbol],
    queryFn: () => apiFetch<AverageLine | { ok: false; symbol: string; note: string }>(`/average-line?symbol=${encodeURIComponent(symbol)}`),
    staleTime: MINUTE,
    refetchInterval: ({ state: { status, data } }) => (status !== "error" && data?.ok ? 10 : 1) * MINUTE,
  });
}
