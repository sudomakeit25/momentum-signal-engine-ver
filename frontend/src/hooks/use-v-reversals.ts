import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import type { HorizonStat } from "@/hooks/use-spike-watch";

// GET /v-reversals (src/scanner/v_page.py)
export interface VRow {
  ts: string;
  symbol: string;
  kind: "v_reversal" | "v_reversal_wide";
  wide: boolean;
  price: number;
  stop: number | null;
  target: number | null;
  choppy: boolean | null;
  // the price it is graded from: the first trade after it when the alert's price
  // was the delayed bars' (src/scanner/scorecard.py real_entry)
  graded_from?: number | null;
  no_trade_after?: boolean;
  outcome: Partial<Record<"m15" | "h1" | "eod" | "d1" | "d5" | "night" | "r", number>> & { first_touch?: string };
}

export interface VRecord {
  kind: string;
  alerts: number;
  m15: HorizonStat;
  h1: HorizonStat;
  eod: HorizonStat;
  d1: HorizonStat;
  d5: HorizonStat;
  night: HorizonStat;
  r: { n: number; avg: number; win_pct: number } | null;
}

export interface VBottomRow {
  symbol: string;
  close: number;
  drop_pct: number;
  days_down: number;
  low_date: string;
  won_back_pct: number;
}

export interface VPage {
  ok: boolean;
  days: number;
  day: string | null;
  v_only: boolean;
  latest: VRow[];
  latest_count: number;
  record: Record<"v_reversal" | "v_reversal_wide" | "v_bottom", VRecord | null>;
  bottoms: {
    ok?: boolean;
    date?: string;
    built_at?: string;
    scanned?: number;
    note?: string;
    rows: VBottomRow[];
    count: number;
  };
}

export function useVReversals(days = 30) {
  return useQuery({
    queryKey: ["v-reversals", days],
    queryFn: () => apiFetch<VPage>("/v-reversals", { days }),
    staleTime: 60 * 1000,
    refetchInterval: 2 * 60 * 1000,      // new Vs come every 5 to 15 minutes in the session
  });
}
