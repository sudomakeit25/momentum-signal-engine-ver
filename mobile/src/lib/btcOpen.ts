// GET /btc-open (src/scanner/btc_open.py): the crypto miners' opening gaps
// from bitcoin's move since the last close.
export type BtcOpenStock = {
  symbol: string;
  ratio: number;
  typical_miss: number;
  range_miss?: number;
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
};
export type BtcOpen = {
  ok: boolean;
  retry?: boolean;
  phase?: "before_open" | "session";
  closes_final?: boolean;
  btc?: { at_close: number | null; now: number | null; move_pct: number | null };
  stocks: BtcOpenStock[];
  note?: string;
};

const signed = (v: number, d = 1) => `${v >= 0 ? "+" : ""}${v.toFixed(d)}%`;

// "Bitcoin +0.44% since the last close" or the session line
export function btcHeadline(d: Pick<BtcOpen, "phase" | "btc" | "closes_final">): string {
  if (d.phase === "session") return "Session open: what bitcoin said at 9:30 against the actual open";
  const m = d.btc?.move_pct;
  if (m == null) return "Bitcoin's price could not be read right now";
  const settling = d.closes_final === false ? " (closing prices not final yet)" : "";
  return `Bitcoin ${signed(m, 2)} since the last close${settling}`;
}

// Every minute before the open (bitcoin keeps moving), after a busy answer,
// and in the session until the open has come in; then every 5 minutes, so
// the card turns back to the next estimate after the close.
export function btcPollMs(d?: Pick<BtcOpen, "retry" | "phase" | "stocks">): number {
  if (!d || d.retry || d.phase !== "session") return 60_000;
  return d.stocks.length > 0 && d.stocks.every((s) => s.today) ? 300_000 : 60_000;
}

// "$5.13 (+0.5%), range $5.07 to $5.20" before the open; "said +1.6%, opened -0.8%" during the session
export function btcStockLine(s: BtcOpenStock): string {
  if (s.today) return `bitcoin ${signed(s.today.btc_pct, 2)} overnight: said ${signed(s.today.said_gap_pct)}, opened ${signed(s.today.actual_gap_pct)}`;
  if (s.open == null || s.gap_pct == null) return "no estimate right now";
  const range = s.low != null && s.high != null ? `, range $${s.low.toFixed(2)} to $${s.high.toFixed(2)}` : "";
  return `$${s.open.toFixed(2)} (${signed(s.gap_pct)})${range}`;
}

// "1.10x bitcoin · right way 95% of 39 · in range 80% · miss 1.6 pts"
export function btcRecordLine(s: BtcOpenStock): string {
  const r = s.record;
  const inRange = r.inside_pct != null ? ` · in range ${r.inside_pct.toFixed(0)}%` : "";
  const rec = r.same_direction_pct != null && r.moved_days
    ? ` · right way ${r.same_direction_pct.toFixed(0)}% of ${r.moved_days}${inRange} · miss ${(r.median_miss ?? 0).toFixed(1)} pts`
    : "";
  return `${s.ratio.toFixed(2)}x bitcoin${rec}`;
}
