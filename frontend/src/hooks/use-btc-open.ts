import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

// GET /btc-open (src/scanner/btc_open.py): stocks' opening gaps from their
// driver's move since the last close (a coin and the chip stocks for the
// crypto stocks, the market for the space stocks) and, on the morning of the
// open, from each stock's own last trade before it.
export type OpenGroup = "crypto" | "space";

export interface BtcOpenStock {
  symbol: string;
  group?: OpenGroup; // the page's section (servers from before the space stocks send none: crypto)
  driver?: string; // "BTC/USD", "ETH/USD" or "QQQ"
  driver_name?: string; // "bitcoin", "ether" or "the Nasdaq 100"
  ratio: number; // its gap per 1% of its coin's move, with nothing else known
  coin_weight?: number; // fitted with the chip stocks: per 1% of its coin's move
  chip_ratio?: number; // and per 1% of the chip ETF's (0: its coin alone)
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
  band?: number; // the range's half width in points (wider the more hours are left)
  method?: "model" | "own"; // from its coin and the chips, or from its own price before the open
  coin_part?: number; // points of the estimate from its coin
  chip_part?: number | null; // and from the chip stocks (null: their move is not known yet)
  own_price?: number;
  own_at?: string; // New York time of that trade
  model_gap_pct?: number; // with method "own": what its coin and the chips say
  today?: {
    date: string;
    coin_pct?: number;
    chip_pct?: number;
    btc_pct: number;
    said_gap_pct: number;
    actual_gap_pct: number;
    miss: number;
  };
}

export interface CoinMove {
  name: string;
  at_close: number | null;
  now: number | null;
  move_pct: number | null;
}

// the chip ETF since its close: its latest trade outside the session, 15 minutes late
export interface ChipMove extends CoinMove {
  symbol: string;
  as_of: string | null;
}

// "BTC" from "BTC/USD"
export const coinShort = (pair?: string) => (pair ?? "BTC/USD").split("/")[0];

// cents, or four places under $1 (a cent is 2% of a $0.50 stock)
export const money = (v: number) => `$${v.toFixed(v < 1 ? 4 : 2)}`;

// "bitcoin +1.49%, ether +1.67%, chip stocks -1.20%", and "ether price unavailable" when one
// could not be read (the chip stocks are simply left out until they have traded since the close)
export function coinMovesLine(coins: Record<string, CoinMove>, chip?: ChipMove | null): string {
  const all = Object.values(coins);
  const read = all.filter((c) => c.move_pct != null);
  if (read.length === 0) return "";
  const signed = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
  const moves = read.map((c) => `${c.name} ${signed(c.move_pct as number)}`);
  if (chip?.move_pct != null) moves.push(`${chip.name} ${signed(chip.move_pct)}`);
  const line = moves.join(", ");
  const missing = all.filter((c) => c.move_pct == null).map((c) => `${c.name} price unavailable`);
  return `${line.charAt(0).toUpperCase()}${line.slice(1)}${missing.length ? ` (${missing.join(", ")})` : ""}`;
}

// "The Nasdaq 100 -0.50%": the ETF drivers that have traded since the close ("" when none has)
export function marketMovesLine(markets?: Record<string, ChipMove> | null): string {
  const signed = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
  const line = Object.values(markets ?? {})
    .filter((m) => m.move_pct != null)
    .map((m) => `${m.name} ${signed(m.move_pct as number)}`)
    .join(", ");
  return `${line.charAt(0).toUpperCase()}${line.slice(1)}`;
}

// the stocks of one section, in the order sent
export const groupStocks = (stocks: BtcOpenStock[], group: OpenGroup) =>
  stocks.filter((s) => (s.group ?? "crypto") === group);

// a chip ratio this small is not shown: the stock follows its coin alone (MSTR, COIN)
const CHIP_SHOWN = 0.05;
export const usesChips = (s: Pick<BtcOpenStock, "chip_ratio">) => Math.abs(s.chip_ratio ?? 0) >= CHIP_SHOWN;

// "0.57 × BTC + 0.92 × chips" (the two fitted together), or "1.31 × BTC" for a stock that follows its coin alone
export function ratiosLabel(s: Pick<BtcOpenStock, "ratio" | "coin_weight" | "chip_ratio" | "driver">): string {
  const coin = coinShort(s.driver);
  return usesChips(s)
    ? `${(s.coin_weight ?? s.ratio).toFixed(2)} × ${coin} + ${(s.chip_ratio as number).toFixed(2)} × chips`
    : `${s.ratio.toFixed(2)} × ${coin}`;
}

// what the estimate rests on: "its last trade, 08:45", "bitcoin + chips" or "bitcoin"
export function fromLabel(s: Pick<BtcOpenStock, "method" | "own_at" | "driver_name" | "chip_ratio" | "chip_part">): string {
  if (s.method === "own") return `its last trade${s.own_at ? `, ${s.own_at.slice(11, 16)}` : ""}`;
  const coin = s.driver_name ?? "bitcoin";
  return usesChips(s) && s.chip_part != null ? `${coin} + chips` : coin;
}

export interface BtcOpen {
  ok: boolean;
  retry?: boolean;
  phase?: "before_open" | "session";
  last_close_at?: string;
  next_open_at?: string | null;
  closes_final?: boolean;
  built_at?: string | null;
  coins?: Record<string, CoinMove>;
  btc?: { at_close: number | null; now: number | null; move_pct: number | null };
  chip?: ChipMove | null;
  markets?: Record<string, ChipMove>; // the ETF drivers since their close ({"QQQ": ...}); none in the session
  own_from?: string; // "08:00": from then a stock's own last trade is its estimate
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
