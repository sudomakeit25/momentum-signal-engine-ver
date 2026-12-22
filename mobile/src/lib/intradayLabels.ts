// The backend's recovery_pct means something different per pattern type
// (src/scanner/intraday_patterns.py):
//   v_reversal  — % the price is above the low (positive)
//   inverted_v  — % the price is below the high (negative)
//   breakout    — share of the run-up given back, negated (0 to -15)
//   breakdown   — share of the drop bounced back (0 to 15)
//   gap_recovery — share of the loss from the prior close won back (50 and up)
// Showing it as one "now x% off extreme" read like a price drop on
// breakouts, so each type gets its own wording. Keep in step with
// frontend/src/lib/intraday-labels.ts.

type PatternLike = { pattern_type: string; recovery_pct: number };

export function recoveryLabel(p: PatternLike): string {
  const pct = p.recovery_pct;
  if (typeof pct !== "number" || !Number.isFinite(pct)) return "";
  const abs = Math.abs(pct).toFixed(1);
  switch (p.pattern_type) {
    case "v_reversal":
      return `+${abs}% off low`;
    case "inverted_v":
      return `-${abs}% off high`;
    case "breakout":
      return `gave back ${abs}% of run`;
    case "breakdown":
      return `bounced ${abs}% of drop`;
    case "gap_recovery":
      return `won back ${Math.abs(pct).toFixed(0)}% of gap`;
    default:
      return `now ${pct >= 0 ? "+" : "-"}${abs}%`;
  }
}


// The alert's trade plan (src/scanner/trade_plan.py): entry is the live
// price when the alert went out, stop where the pattern is proven wrong,
// target at 2R (none for V-reversals, which are sold by the close). Older
// patterns and ones without a plan fall back to the scanner's (about 15
// minutes delayed) trigger price.
type PlanLike = {
  trigger_price: number;
  entry_price?: number | null;
  stop_price?: number | null;
  target_price?: number | null;
};

const usable = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v > 0;

export function entryPrice(p: PlanLike): number {
  return usable(p.entry_price) ? p.entry_price : p.trigger_price;
}

export function planLabel(p: PlanLike): string {
  if (!usable(p.stop_price)) return "";
  // a V-reversal's plan has no target: it is held to the close (trade_plan.CLOSE_EXIT)
  return usable(p.target_price)
    ? `stop $${p.stop_price.toFixed(2)} · target $${p.target_price.toFixed(2)}`
    : `stop $${p.stop_price.toFixed(2)} · sell by the close`;
}


// "BUY" or "SELL": which way the alert points. A SELL (breakdown, inverted V)
// expects a fall, so its target sits below the price and its stop above.
// From the alert's action, or its pattern when the action is missing.
const SELL_PATTERNS = new Set(["breakdown", "inverted_v"]);

export function actionLabel(p: { action?: string | null; pattern_type: string }): "BUY" | "SELL" {
  if (p.action === "BUY" || p.action === "SELL") return p.action;
  return SELL_PATTERNS.has(p.pattern_type) ? "SELL" : "BUY";
}

// The tag's hover text: why a SELL's target is below the price.
export function actionHint(action: "BUY" | "SELL"): string {
  return action === "SELL"
    ? "Sell signal: expected to fall. The target is where it may drop to; the stop above is where the signal fails."
    : "Buy signal: expected to rise. The target is above the price; the stop below is where the signal fails.";
}
