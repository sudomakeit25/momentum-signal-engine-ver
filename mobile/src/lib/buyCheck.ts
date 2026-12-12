// "Buy now?" for one stock (GET /buy-check/{symbol}, src/scanner/buy_check.py).
// Keep in step with frontend/src/hooks/use-buy-check.ts and
// frontend/src/components/chart/buy-check-panel.tsx.

export type BuyCheckVerdict = "buy" | "wait" | "avoid";

export type BuyCheck = {
  ok: boolean;
  symbol: string;
  verdict: BuyCheckVerdict;
  reasons: string[];
  checked_at?: string;
  session_open?: boolean;
  bars_to?: string | null;
  live_price?: number | null;
  price?: number | null;
  price_source?: "live" | "chart" | "daily" | null;
  pattern?: { pattern_type: string; move_pct: number } | null;
  plan?: { entry: number | null; stop: number | null; target: number | null } | null;
  choppy?: boolean | null;
  chop_score?: number | null;
  daily?: { verdict?: string; grade?: string; trend?: string } | null;
  track_record?: string[];
  note?: string;
};

export function verdictLabel(v: string | undefined): "BUY" | "WAIT" | "AVOID" {
  return v === "buy" ? "BUY" : v === "avoid" ? "AVOID" : "WAIT";
}

export function money(v: number | null | undefined): string {
  return typeof v === "number" && Number.isFinite(v) ? `$${v.toFixed(2)}` : "--";
}

export function entryLabel(d: Pick<BuyCheck, "live_price">): string {
  return d.live_price != null ? "Entry (live)" : "Entry (chart, about 15 min old)";
}

// The small print under the verdict: when it was checked, how far the chart
// goes (both New York time: `clock` must format in that zone), and where the
// price came from.
export function footerLine(
  d: Pick<BuyCheck, "checked_at" | "bars_to" | "price" | "price_source">,
  clock: (iso: string) => string,
): string {
  const parts: string[] = [];
  if (d.checked_at) parts.push(`Checked ${clock(d.checked_at)} ET`);
  if (d.bars_to) parts.push(`chart bars to ${d.bars_to} ET`);
  if (d.price != null && Number.isFinite(d.price)) {
    const src = d.price_source === "live" ? "live price" : d.price_source === "chart" ? "chart price" : "daily price";
    parts.push(`${src} ${money(d.price)}`);
  }
  return parts.join(", ");
}
