// What a chart pattern's target means right now (src/signals/chart_patterns.py):
// a target counts only once the price has closed beyond the pattern's
// breakout level ("confirmed"), and not once the price has passed it.
// Keep in step with frontend/src/lib/pattern-status.ts.
export type PatternLike = {
  bias?: string;
  target_price?: number | null;
  trigger_price?: number | null;
  confirmed?: boolean | null;
  target_reached?: boolean;
};

const money = (v: number) => `$${v.toFixed(2)}`;

export function patternStatus(p: PatternLike): string {
  const target = typeof p.target_price === "number" ? p.target_price : null;
  const trigger = typeof p.trigger_price === "number" ? p.trigger_price : null;
  const side = p.bias === "bearish" ? "below" : "above";
  if (p.confirmed === true) {
    if (target == null) return "Confirmed";
    return p.target_reached ? `Target ${money(target)} reached` : `Confirmed · target ${money(target)}`;
  }
  if (p.confirmed === false && trigger != null) {
    return `Not confirmed · a close ${side} ${money(trigger)} confirms it` + (target != null ? ` (target then ${money(target)})` : "");
  }
  if (p.confirmed === undefined && target != null) return `Target ${money(target)}`; // an older server without confirmation
  return "";
}

// Draw the target line on the chart only while it is live.
export function liveTarget(p: PatternLike): number | null {
  return p.confirmed === true && !p.target_reached && typeof p.target_price === "number" ? p.target_price : null;
}
