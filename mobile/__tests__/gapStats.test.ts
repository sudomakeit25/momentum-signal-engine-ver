import { afterCosts, avgTypical, chanceLine, marketFlags, marketLine, marketReturns, marketSummary, bigDays, bigDetail, bigPickLine, costLine, leftOutLines, nightSizes, pickLine, recordLine, share, sideLine, signedPct, todayLine, upNights, windowLine } from "../src/lib/gapStats";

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


describe("biggest average nights", () => {
  it("shows the average night, chance and the size of up and down nights", () => {
    const p = { symbol: "NET", avg_night: 0.43, beyond_chance: false, recent_avg_night: 1.05, recent_sessions: 20,
                up: 53, sessions: 100, avg_up_night: 2.25, avg_down_night: -1.63, last_close: 311.54 };
    expect(bigPickLine({ ...p, typical_night: 0.13, few_nights: true })).toBe(
      "avg night +0.43%, typical +0.13% (mostly a few big nights), within chance · up nights +2.25% / down -1.63%");
    expect(bigPickLine({ ...p, avg_up_night: null, beyond_chance: true, typical_night: 0.3 })).toBe(
      "avg night +0.43%, typical +0.30%, beyond chance · up nights -- / down -1.63%");
    expect(avgTypical({ overnight_avg: 0.43, overnight_trimmed: 0.13 })).toBe("avg night +0.43%, typical +0.13%");
    expect(avgTypical({ overnight_avg: Number.NaN })).toBe("avg night --, typical --");
  });
});


describe("left out, by list", () => {
  it("names each list's exclusions on its own line", () => {
    expect(leftOutLines([])).toEqual([]);
    expect(
      leftOutLines([
        { symbol: "A", why: "reports earnings before the next open", list: "picks" },
        { symbol: "B", why: "goes ex-dividend $0.50 at the next open", list: "big" },
        { symbol: "C", why: "x" },
      ]),
    ).toEqual([
      "Left out: A (reports earnings before the next open); C (x)",
      "Left out of the biggest average nights: B (goes ex-dividend $0.50 at the next open)",
    ]);
  });
});


describe("after costs", () => {
  it("shows an average night less the night's trading cost, or nothing from an older server", () => {
    expect(afterCosts(0.12)).toBe(" (+0.12% after costs)");
    expect(afterCosts(-0.02)).toBe(" (-0.02% after costs)");
    expect(afterCosts(0)).toBe(" (+0.00% after costs)");                     // signed like the Telegram text
    expect(afterCosts(null)).toBe("");
    expect(afterCosts(undefined)).toBe("");
    expect(afterCosts(Number.NaN)).toBe("");
  });
  it("adds it to the record and the second list's line", () => {
    expect(recordLine({ nights: 4, up: 3, avg: 0.21, avg_after_costs: 0.17 })).toBe(
      "Picks so far: up 3 of 4 nights, avg +0.21% (+0.17% after costs)");
    const p = { symbol: "NET", avg_night: 0.43, avg_after_costs: 0.39, typical_night: 0.13, few_nights: true,
                beyond_chance: false, recent_avg_night: 1.05, recent_sessions: 20, up: 53, sessions: 100,
                avg_up_night: 2.25, avg_down_night: -1.63, last_close: 311.54 };
    expect(bigPickLine(p)).toBe("avg night +0.43% (+0.39% after costs), typical +0.13% (mostly a few big nights), " +
      "within chance · up nights +2.25% / down -1.63%");
  });
  it("names the assumed cost", () => {
    expect(costLine({ cost_bp: 2, night_cost: 0.04 })).toBe("After costs: 2bp on each buy and sell, 0.04% a night");
    expect(costLine({ cost_bp: 0.5, night_cost: 0.01 })).toBe("After costs: 0.5bp on each buy and sell, 0.01% a night");
    expect(costLine({})).toBe("");
  });
});


describe("whole market", () => {
  const r = { symbol: "DPC", name: "DPC Holdings PLC", adr: false, price: 34.72, dollar_volume_m: 50, sessions: 100, up: 65,
              avg_night: 0.53, typical_night: 0.5, first_half: 0.54, second_half: 0.51, recent_sessions: 20,
              recent_avg_night: 0.2, net100: 58.1, net20: 3.6, t: 2.26, avg_up_night: 1.1, avg_down_night: -0.9,
              few_nights: false, fading: false };
  it("describes a stock's nights", () => {
    expect(marketLine(r)).toBe("typical +0.50%, avg +0.53% · halves +0.54% / +0.51% · up 65/100");
    expect(marketReturns(r)).toBe("after costs: +58.1% over 100 nights, +3.6% over the last 20 · 2.3 SE vs SPY");
    expect(marketReturns({ ...r, t: null })).toBe("after costs: +58.1% over 100 nights, +3.6% over the last 20");
  });
  it("flags foreign companies, a few big nights and fading", () => {
    expect(marketFlags(r)).toBe("");
    expect(marketFlags({ adr: true, few_nights: true, fading: true })).toBe("ADR · few big nights · fading");
  });
  it("says whether more stocks beat SPY than luck would give", () => {
    expect(chanceLine({ t2: 27, chance_t2: 44 })).toBe(
      "27 beat SPY by 2+ standard errors where luck alone gives about 44: no more than luck, a list to watch");
    expect(chanceLine({ t2: 60, chance_t2: 44 })).toBe(
      "60 beat SPY by 2+ standard errors where luck alone gives about 44: more than luck alone");
    expect(chanceLine(undefined)).toBe("");
    expect(chanceLine({ t2: 27 })).toBe("");
  });
  it("summarises the scan", () => {
    expect(marketSummary({ summary: { liquid: 1929, passed: 499 }, through: "2026-12-11" })).toBe(
      "1,929 stocks scanned, 499 pass · nights through Fri, Dec 11");
    expect(marketSummary({})).toBe("-- stocks scanned, -- pass");
    expect(marketSummary({ summary: { liquid: 1800, passed: 400, batches_failed: 2 } })).toBe(
      "1,800 stocks scanned, 400 pass · 2 batches unread");
  });
});
