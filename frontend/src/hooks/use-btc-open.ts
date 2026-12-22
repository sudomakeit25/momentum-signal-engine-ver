import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

// GET /btc-open (src/scanner/btc_open.py): the crypto miners' opening gaps
// from bitcoin's move since the last close.
export interface BtcOpenStock {
  symbol: string;
  ratio: number;
  typical_miss: number;
  corr: number | null;
  big_same_pct: number | null;
  big_n: number;
  range_miss: number;
  record: {
    days: number;
    median_miss?: number;
    inside_pct?: number;
    moved_days?: number;
    same_direction_pct?: number | null;
  };
  last_close?: number;
  gap_pct?: number;
  open?: number;
  low?: number;
  high?: number;
  today?: { date: string; btc_pct: number; said_gap_pct: number; actual_gap_pct: number; miss: number };
}

export interface BtcOpen {
  ok: boolean;
  retry?: boolean;
  phase?: "before_open" | "session";
  last_close_at?: string;
  next_open_at?: string | null;
  closes_final?: boolean;
  built_at?: string | null;
  btc?: { at_close: number | null; now: number | null; move_pct: number | null };
  stocks: BtcOpenStock[];
  note?: string;
}

// Every minute before the open (bitcoin keeps moving), after a busy answer,
// and in the session until the open has come in; then every 5 minutes, so
// the page turns back to the next estimate after the close.
export function btcPollMs(d?: Pick<BtcOpen, "retry" | "phase" | "stocks">): number {
  if (!d || d.retry || d.phase !== "session") return 60_000;
  return d.stocks.length > 0 && d.stocks.every((s) => s.today) ? 300_000 : 60_000;
}

export function useBtcOpen() {
  return useQuery({
    queryKey: ["btc-open"],
    queryFn: () => apiFetch<BtcOpen>("/btc-open"),
    staleTime: 60 * 1000,
    refetchInterval: (q) => btcPollMs(q.state.data),
  });
}
