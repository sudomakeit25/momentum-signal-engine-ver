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


// --- Is the stored batch of intraday patterns live? ---
// Keep in step with frontend/src/components/scanner/intraday-reversals.tsx.
// The server writes a batch every 5 minutes in market hours and nothing at
// any other time, and the stored batch has no expiry: three missed batches
// means the loop is not running and what is stored is the last session's.
export const NOT_LIVE_AFTER_MS = 15 * 60_000;

export function newestDetection(patterns: { detected_at?: string | null }[]): number | null {
  const times = (patterns ?? []).map((p) => Date.parse(p.detected_at ?? "")).filter((t) => Number.isFinite(t));
  return times.length ? Math.max(...times) : null;
}

export function isLive(newest: number | null, now: number): boolean {
  return newest !== null && now - newest <= NOT_LIVE_AFTER_MS;
}
