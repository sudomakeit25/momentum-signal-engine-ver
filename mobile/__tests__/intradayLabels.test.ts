import { actionHint, actionLabel, recoveryLabel } from "../src/lib/intradayLabels";

// Values are what the backend sends for each pattern type
// (src/scanner/intraday_patterns.py), e.g. PLTR, SHOP and TXN breakouts on
// 2026-12-09 arrived with recovery_pct -8.1, -12.3 and -8.2.
describe("recoveryLabel", () => {
  it("breakout: the share of the run given back, not a price change", () => {
    expect(recoveryLabel({ pattern_type: "breakout", recovery_pct: -8.1 })).toBe("gave back 8.1% of run");
    expect(recoveryLabel({ pattern_type: "breakout", recovery_pct: -12.34 })).toBe("gave back 12.3% of run");
  });

  it("breakout at its high: nothing given back, and no '-0.0'", () => {
    expect(recoveryLabel({ pattern_type: "breakout", recovery_pct: -0 })).toBe("gave back 0.0% of run");
    expect(recoveryLabel({ pattern_type: "breakout", recovery_pct: 0 })).toBe("gave back 0.0% of run");
  });

  it("breakdown: the share of the drop bounced back", () => {
    expect(recoveryLabel({ pattern_type: "breakdown", recovery_pct: 12.0 })).toBe("bounced 12.0% of drop");
  });

  it("gap recovery: share of the loss from the prior close won back", () => {
    // CLSK 2026-12-03: prior close 5.81, low 5.10, 5.46 at 09:50 -> 50.7%
    expect(recoveryLabel({ pattern_type: "gap_recovery", recovery_pct: 50.7 })).toBe("won back 51% of gap");
    expect(recoveryLabel({ pattern_type: "gap_recovery", recovery_pct: 108.2 })).toBe("won back 108% of gap");
  });

  it("V-reversal: price % above the low", () => {
    expect(recoveryLabel({ pattern_type: "v_reversal", recovery_pct: 6.48 })).toBe("+6.5% off low");
  });

  it("inverted V: price % below the high, given as a negative number", () => {
    expect(recoveryLabel({ pattern_type: "inverted_v", recovery_pct: -2.06 })).toBe("-2.1% off high");
  });

  it("does not trust the sign it is given", () => {
    // a sign flipped by a future backend change must not turn a pullback into a gain
    expect(recoveryLabel({ pattern_type: "breakout", recovery_pct: 8.1 })).toBe("gave back 8.1% of run");
    expect(recoveryLabel({ pattern_type: "inverted_v", recovery_pct: 2.0 })).toBe("-2.0% off high");
    expect(recoveryLabel({ pattern_type: "v_reversal", recovery_pct: -3.0 })).toBe("+3.0% off low");
  });

  it("unknown pattern type keeps the plain signed value", () => {
    expect(recoveryLabel({ pattern_type: "something_new", recovery_pct: -4.25 })).toBe("now -4.3%");
    expect(recoveryLabel({ pattern_type: "something_new", recovery_pct: 1 })).toBe("now +1.0%");
  });

  it("missing or bad value shows nothing rather than NaN", () => {
    expect(recoveryLabel({ pattern_type: "breakout", recovery_pct: NaN })).toBe("");
    expect(recoveryLabel({ pattern_type: "v_reversal", recovery_pct: Infinity })).toBe("");
    expect(recoveryLabel({ pattern_type: "breakout", recovery_pct: undefined as unknown as number })).toBe("");
  });
});

import { entryPrice, planLabel } from "../src/lib/intradayLabels";

// The trade plan the backend now sends with each pattern (src/scanner/trade_plan.py).
describe("entryPrice and planLabel", () => {
  it("shows the live entry and the plan", () => {
    const p = { trigger_price: 98, entry_price: 99, stop_price: 95, target_price: 107 };
    expect(entryPrice(p)).toBe(99);
    expect(planLabel(p)).toBe("stop $95.00 · target $107.00");
  });

  it("falls back to the trigger price, and shows no plan, for older patterns", () => {
    const p = { trigger_price: 98 };
    expect(entryPrice(p)).toBe(98);
    expect(planLabel(p)).toBe("");
  });

  it("an entry without a plan (risk too wide, or broke before sending)", () => {
    const p = { trigger_price: 98, entry_price: 101, stop_price: null, target_price: null };
    expect(entryPrice(p)).toBe(101);
    expect(planLabel(p)).toBe("");
  });

  it("a V-reversal's plan has a stop and no target: it is sold by the close", () => {
    expect(planLabel({ trigger_price: 98, entry_price: 99, stop_price: 95, target_price: null })).toBe(
      "stop $95.00 · sell by the close",
    );
    expect(planLabel({ trigger_price: 98, stop_price: 95 })).toBe("stop $95.00 · sell by the close");
    expect(planLabel({ trigger_price: 98, stop_price: 95, target_price: 0 })).toBe("stop $95.00 · sell by the close");
    // a target without a stop is no plan
    expect(planLabel({ trigger_price: 98, stop_price: null, target_price: 107 })).toBe("");
  });

  it("ignores zero, negative and non-numbers", () => {
    expect(entryPrice({ trigger_price: 98, entry_price: 0 })).toBe(98);
    expect(planLabel({ trigger_price: 98, stop_price: -1, target_price: 107 })).toBe("");
    expect(planLabel({ trigger_price: 98, stop_price: Number.NaN, target_price: 107 })).toBe("");
  });
});


describe("actionLabel", () => {
  it("says BUY or SELL from the alert's action", () => {
    expect(actionLabel({ action: "SELL", pattern_type: "breakdown" })).toBe("SELL");
    expect(actionLabel({ action: "BUY", pattern_type: "v_reversal" })).toBe("BUY");
  });
  it("falls back on the pattern when the action is missing", () => {
    expect(actionLabel({ pattern_type: "breakdown" })).toBe("SELL");
    expect(actionLabel({ action: null, pattern_type: "inverted_v" })).toBe("SELL");
    expect(actionLabel({ action: "", pattern_type: "breakout" })).toBe("BUY");
    expect(actionLabel({ pattern_type: "gap_recovery" })).toBe("BUY");
  });
  it("explains why a SELL's target is below the price", () => {
    expect(actionHint("SELL")).toMatch(/target is where it may drop to; the stop above/);
    expect(actionHint("BUY")).toMatch(/target is above the price; the stop below/);
  });
});
