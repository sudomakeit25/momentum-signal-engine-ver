import { alignByDate } from "../src/lib/compare";

const bar = (day: string, close: number) => ({ timestamp: `${day}T05:00:00Z`, close });

describe("alignByDate", () => {
  it("measures both series from the first date they share", () => {
    const a = [bar("2026-12-01", 100), bar("2026-12-02", 110), bar("2026-12-03", 121)];
    const b = [bar("2026-12-01", 50), bar("2026-12-02", 50), bar("2026-12-03", 55)];
    const got = alignByDate(a, b);
    expect(got.dates).toEqual(["2026-12-01", "2026-12-02", "2026-12-03"]);
    expect(got.aPct.map((v) => Math.round(v))).toEqual([0, 10, 21]);
    expect(got.bPct.map((v) => Math.round(v))).toEqual([0, 0, 10]);
  });

  it("pairs by date when one series is shorter (the reviewed case)", () => {
    // A is flat for the first half and then gains 30%; B was listed halfway through.
    const days = Array.from({ length: 10 }, (_, i) => `2026-12-${String(i + 1).padStart(2, "0")}`);
    const a = days.map((d, i) => bar(d, i < 5 ? 100 : 130));
    const b = days.slice(5).map((d) => bar(d, 20));
    const got = alignByDate(a, b);
    expect(got.dates).toEqual(days.slice(5));          // only the days both have
    expect(got.aPct[got.aPct.length - 1]).toBe(0);      // from the first shared day A did not move
    expect(got.bPct[got.bPct.length - 1]).toBe(0);
  });

  it("gives the same answer for input in reverse order", () => {
    const a = [bar("2026-12-01", 100), bar("2026-12-02", 110), bar("2026-12-03", 121)];
    const b = [bar("2026-12-01", 50), bar("2026-12-02", 55), bar("2026-12-03", 60)];
    expect(alignByDate([...a].reverse(), [...b].reverse())).toEqual(alignByDate(a, b));
  });

  it("skips a day only one of them has", () => {
    const a = [bar("2026-12-01", 100), bar("2026-12-02", 105), bar("2026-12-03", 110)];
    const b = [bar("2026-12-01", 10), bar("2026-12-03", 12)];
    expect(alignByDate(a, b).dates).toEqual(["2026-12-01", "2026-12-03"]);
  });

  it.each([
    [[], []],
    [[bar("2026-12-01", 100)], [bar("2026-12-01", 5)]],                               // one shared day is not a line
    [[bar("2026-12-01", 100), bar("2026-12-02", 101)], []],
    [[bar("2026-12-01", 100), bar("2026-12-02", 101)], [bar("2026-11-01", 5), bar("2026-11-02", 6)]],   // no day shared
  ])("is empty when there is nothing to draw (%#)", (a, b) => {
    expect(alignByDate(a, b)).toEqual({ dates: [], aPct: [], bPct: [] });
  });

  it("ignores bars with no usable price or date", () => {
    const a = [bar("2026-12-01", 100), { timestamp: "", close: 5 }, bar("2026-12-02", NaN), bar("2026-12-03", 110)];
    const b = [bar("2026-12-01", 10), bar("2026-12-02", 0), bar("2026-12-03", 11)];
    expect(alignByDate(a, b).dates).toEqual(["2026-12-01", "2026-12-03"]);
  });
});
