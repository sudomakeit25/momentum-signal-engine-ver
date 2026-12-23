// GET /btc-open (src/scanner/btc_open.py): stocks' opening gaps from their
// driver's move since the last close (a coin and the chip stocks for the
// crypto stocks, the market for the space stocks), and on the morning of the
// open from each stock's own last trade before it.
export type OpenGroup = "crypto" | "space";
export type BtcOpenStock = {
  symbol: string;
  group?: OpenGroup; // the card it belongs to (servers from before the space stocks send none: crypto)
  driver?: string; // "BTC/USD", "ETH/USD" or "QQQ"
  driver_name?: string; // "bitcoin", "ether" or "the Nasdaq 100"
  ratio: number; // its gap per 1% of its coin's move, with nothing else known
  coin_weight?: number; // fitted with the chip stocks: per 1% of its coin's move
  chip_ratio?: number; // and per 1% of the chip ETF's (0: its coin alone)
  method?: "model" | "own"; // from its coin and the chips, or from its own price before the open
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
  today?: {
    date: string;
    coin_pct?: number;
    chip_pct?: number;
    btc_pct: number;
    said_gap_pct: number;
    actual_gap_pct: number;
    miss: number;
  };
};
export type CoinMove = { name: string; at_close: number | null; now: number | null; move_pct: number | null };
export type BtcOpen = {
  ok: boolean;
  retry?: boolean;
  phase?: "before_open" | "session";
  closes_final?: boolean;
  coins?: Record<string, CoinMove>;
  btc?: { at_close: number | null; now: number | null; move_pct: number | null };
  chip?: (CoinMove & { symbol: string; as_of: string | null }) | null; // the chip ETF since its close
  markets?: Record<string, CoinMove & { symbol: string; as_of: string | null }>; // the ETF drivers ({"QQQ": ...})
  stocks: BtcOpenStock[];
  note?: string;
};

const signed = (v: number, d = 1) => `${v >= 0 ? "+" : ""}${v.toFixed(d)}%`;
const coinName = (s: BtcOpenStock) => s.driver_name ?? "bitcoin";
// cents, or four places under $1 (a cent is 2% of a $0.50 stock)
const money = (v: number) => `$${v.toFixed(v < 1 ? 4 : 2)}`;

// "Bitcoin +0.44%, ether +2.00%, chip stocks -1.20% since the last close" or the session line
export function btcHeadline(d: Pick<BtcOpen, "phase" | "btc" | "coins" | "closes_final" | "chip">): string {
  if (d.phase === "session") return "Session open: what the estimate said at 9:30 against the actual open";
  // older servers send only btc
  const coins = Object.values(d.coins ?? (d.btc ? { "BTC/USD": { name: "bitcoin", ...d.btc } } : {}));
  const moves = coins.filter((c) => c.move_pct != null).map((c) => `${c.name} ${signed(c.move_pct as number, 2)}`);
  if (moves.length === 0) return "Coin prices could not be read right now";
  // left out until the chip stocks have traded since the close
  if (d.chip?.move_pct != null) moves.push(`${d.chip.name} ${signed(d.chip.move_pct, 2)}`);
  const line = moves.join(", ");
  const notes = coins.filter((c) => c.move_pct == null).map((c) => `${c.name} price unavailable`);
  if (d.closes_final === false) notes.push("closing prices not final yet");
  const settling = notes.length ? ` (${notes.join(", ")})` : "";
  return `${line.charAt(0).toUpperCase()}${line.slice(1)} since the last close${settling}`;
}

// the stocks of one card, in the order sent
export const groupStocks = (stocks: BtcOpenStock[], group: OpenGroup) =>
  stocks.filter((s) => (s.group ?? "crypto") === group);

// "The Nasdaq 100 -0.50% since the last close" for the space stocks' card, or the session line
export function marketHeadline(d: Pick<BtcOpen, "phase" | "markets" | "closes_final">): string {
  if (d.phase === "session") return "Session open: what the estimate said at 9:30 against the actual open";
  const moves = Object.values(d.markets ?? {})
    .filter((m) => m.move_pct != null)
    .map((m) => `${m.name} ${signed(m.move_pct as number, 2)}`);
  if (moves.length === 0) return "The Nasdaq 100 has not traded since the close yet";
  const line = moves.join(", ");
  const settling = d.closes_final === false ? " (closing prices not final yet)" : "";
  return `${line.charAt(0).toUpperCase()}${line.slice(1)} since the last close${settling}`;
}

// Every minute before the open (the coins keep moving), after a busy answer,
// and in the session until the open has come in; then every 5 minutes, so
// the card turns back to the next estimate after the close.
export function btcPollMs(d?: Pick<BtcOpen, "retry" | "phase" | "stocks">): number {
  if (!d || d.retry || d.phase !== "session") return 60_000;
  return d.stocks.length > 0 && d.stocks.every((s) => s.today) ? 300_000 : 60_000;
}

// "$5.13 (+0.5%), range $5.07 to $5.20" before the open; "ether +2.00% overnight: said ..." during the session
export function btcStockLine(s: BtcOpenStock): string {
  if (s.today) {
    const move = s.today.coin_pct ?? s.today.btc_pct;
    const chips = s.today.chip_pct != null ? `, chips ${signed(s.today.chip_pct, 2)}` : "";
    return `${coinName(s)} ${signed(move, 2)}${chips} overnight: said ${signed(s.today.said_gap_pct)}, opened ${signed(s.today.actual_gap_pct)}`;
  }
  if (s.open == null || s.gap_pct == null) return "no estimate right now";
  const range = s.low != null && s.high != null ? `, range ${money(s.low)} to ${money(s.high)}` : "";
  // from 8:00 on the morning of the open: the stock's own last trade before it
  const own = s.method === "own" ? " at its last trade" : "";
  return `${money(s.open)} (${signed(s.gap_pct)})${own}${range}`;
}

// a chip ratio this small is not shown: the stock follows its coin alone
const usesChips = (s: BtcOpenStock) => Math.abs(s.chip_ratio ?? 0) >= 0.05;

// "0.57x bitcoin + 0.92x chips · right way 95% of 39 · in range 80% · miss 1.6 pts"
export function btcRecordLine(s: BtcOpenStock): string {
  const r = s.record;
  const inRange = r.inside_pct != null ? ` · in range ${r.inside_pct.toFixed(0)}%` : "";
  const rec = r.same_direction_pct != null && r.moved_days
    ? ` · right way ${r.same_direction_pct.toFixed(0)}% of ${r.moved_days}${inRange} · miss ${(r.median_miss ?? 0).toFixed(1)} pts`
    : "";
  // the two fitted together, or the coin alone
  const ratios = usesChips(s)
    ? `${(s.coin_weight ?? s.ratio).toFixed(2)}x ${coinName(s)} + ${(s.chip_ratio as number).toFixed(2)}x chips`
    : `${s.ratio.toFixed(2)}x ${coinName(s)}`;
  return `${ratios}${rec}`;
}
