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
