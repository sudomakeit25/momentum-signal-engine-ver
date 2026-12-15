import { bigDays, bigDetail, nightSizes, pickLine, recordLine, share, sideLine, signedPct, todayLine, upNights, windowLine } from "../src/lib/gapStats";

describe("gapStats helpers", () => {
  it("counts with a share, and nothing to count", () => {
    expect(share(7, 20)).toBe("7 (35%)");
    expect(share(0, 0)).toBe("--");
  });

  it("signs percentages and refuses non-numbers", () => {
    expect(signedPct(2.881)).toBe("+2.9%");
    expect(signedPct(-0.76, 2)).toBe("-0.76%");
    expect(signedPct(null)).toBe("--");
    expect(signedPct(Number.NaN)).toBe("--");
  });

  it("describes a window and each side of it", () => {
    const w = {
      sessions: 20,
      up: { n: 8, avg_gap: 4.63, held: 2, kept: 4, filled: 3 },
      down: { n: 12, avg_gap: -3.29, held: 5, kept: 7, filled: 6 },
      level: 0,
    };
    expect(windowLine(w)).toBe("Last 20: opened higher 8 (40%), lower 12 (60%)");
    expect(sideLine(w.up, true)).toBe(
      "Gap ups avg +4.63%: kept going 2 (25%), closed above prior close 4 (50%), filled 3 (38%)");
    expect(sideLine({ n: 0, avg_gap: null, held: 0, kept: 0, filled: 0 }, false)).toBe("Gap downs: none");
  });

  it("puts today's gap against the history", () => {
    expect(todayLine({ date: "2026-12-14", open: 4.55, prev_close: 4.585, gap: -0.76, smaller_than: 20, of: 131 })).toBe(
      "Today opened -0.76% ($4.55 vs $4.58), bigger than 20 of the last 131 gap downs");
    expect(todayLine(null)).toBe("");
    expect(todayLine({ date: "x", open: 1, prev_close: 1, gap: 0.5, smaller_than: null, of: 0 })).toBe(
      "Today opened +0.50% ($1.00 vs $1.00)");
  });
});


describe("overnight rows", () => {
  it("shows up nights of any size with the share, and typical night sizes", () => {
    expect(upNights({ opened_higher: 63, opened_higher_pct: 63, sessions: 100 })).toBe("63% (63/100)");
    expect(upNights({ opened_higher: 11, opened_higher_pct: 55.0, sessions: 20 })).toBe("55% (11/20)");
    expect(nightSizes({ avg_up_night: 0.78, avg_down_night: -0.87 })).toBe("avg up night +0.78%, avg down night -0.87%");
    expect(nightSizes({ avg_up_night: null, avg_down_night: undefined })).toBe("avg up night --, avg down night --");
  });
});


describe("5% movers rows", () => {
  it("counts the days and names the extremes", () => {
    expect(bigDays({ big_days: 12, big_up: 4, big_down: 8 })).toBe("12 5% days (4 up, 8 down)");
    expect(bigDays({})).toBe("0 5% days (0 up, 0 down)");
    expect(bigDetail({ biggest_up: 20.3, biggest_down: -17.8, big_swing_days: 19 })).toBe(
      "biggest +20.3% / -17.8% · swung 5%+ on 19");
    expect(bigDetail({ biggest_up: 1, biggest_down: -1, big_swing_days: null })).toBe("biggest +1.0% / -1.0%");
  });
});


describe("tonight's picks", () => {
  const p = { symbol: "GE", up: 63, sessions: 100, up_pct: 63, recent_up: 13, recent_sessions: 20, edge: 6.2,
              beyond_chance: false, avg_night: 0.16, last_close: 338.4 };
  it("says how far over SPY and whether that is beyond chance", () => {
    expect(pickLine(p)).toBe("up 63/100 nights (+6 on SPY), within chance");
    expect(pickLine({ ...p, edge: 11, beyond_chance: true })).toBe("up 63/100 nights (+11 on SPY), beyond chance");
  });
  it("gives the record so far, or says there is none", () => {
    expect(recordLine({ nights: 4, up: 3, avg: 0.21 })).toBe("Picks so far: up 3 of 4 nights, avg +0.21%");
    expect(recordLine({ nights: 0, up: 0, avg: null })).toBe("No scored picks yet");
    expect(recordLine(undefined)).toBe("No scored picks yet");
  });
});
