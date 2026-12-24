import { liveTarget, patternStatus } from "../src/lib/patternStatus";

describe("patternStatus", () => {
  it("shows a target only once the pattern is confirmed and not yet reached", () => {
    const wedge = { bias: "bullish", trigger_price: 96.3, target_price: 160.77 };
    expect(patternStatus({ ...wedge, confirmed: false })).toBe(
      "Not confirmed · a close above $96.30 confirms it (target then $160.77)");
    expect(patternStatus({ ...wedge, confirmed: true })).toBe("Confirmed · target $160.77");
    expect(patternStatus({ ...wedge, confirmed: true, target_reached: true })).toBe("Target $160.77 reached");
    expect(liveTarget({ ...wedge, confirmed: false })).toBeNull();
    expect(liveTarget({ ...wedge, confirmed: true })).toBe(160.77);
    expect(liveTarget({ ...wedge, confirmed: true, target_reached: true })).toBeNull();
  });
  it("words a bearish breakout as a close below", () => {
    expect(patternStatus({ bias: "bearish", trigger_price: 172.74, target_price: 137.14, confirmed: false })).toBe(
      "Not confirmed · a close below $172.74 confirms it (target then $137.14)");
  });
  it("handles patterns without a level and older servers", () => {
    expect(patternStatus({ bias: "neutral", confirmed: null })).toBe("");
    expect(patternStatus({ bias: "bullish", confirmed: true })).toBe("Confirmed");
    expect(patternStatus({ bias: "bullish", target_price: 110.49 })).toBe("Target $110.49");
    expect(liveTarget({ bias: "bullish", target_price: 110.49 })).toBeNull();
  });
});


describe("is the stored batch of intraday patterns live", () => {
  const { isLive, newestDetection, NOT_LIVE_AFTER_MS } = require("../src/lib/patternStatus");
  const t0 = Date.parse("2026-12-23T20:55:00+00:00");
  const rows = [{ detected_at: "2026-12-23T20:50:00+00:00" }, { detected_at: "2026-12-23T20:55:00+00:00" }, { detected_at: "junk" }];

  it("finds the newest detection, whatever the order, ignoring junk", () => {
    expect(newestDetection(rows)).toBe(t0);
    expect(newestDetection([...rows].reverse())).toBe(t0);
    expect(newestDetection([])).toBeNull();
    expect(newestDetection([{ detected_at: "junk" }, {}])).toBeNull();
  });

  it("is live for 15 minutes and not after", () => {
    expect(NOT_LIVE_AFTER_MS).toBe(15 * 60_000);
    expect(isLive(t0, t0 + 14 * 60_000)).toBe(true);
    expect(isLive(t0, t0 + 15 * 60_000)).toBe(true);
    expect(isLive(t0, t0 + 16 * 60_000)).toBe(false);
    expect(isLive(t0, t0 + 17 * 3600_000)).toBe(false);     // the next morning
    expect(isLive(null, t0)).toBe(false);
  });
});
