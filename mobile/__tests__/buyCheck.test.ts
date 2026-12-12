import { entryLabel, footerLine, money, verdictLabel } from "../src/lib/buyCheck";

const clock = (iso: string) => iso.slice(11, 16);

describe("buyCheck helpers", () => {
  it("labels the three verdicts, and anything unknown as WAIT", () => {
    expect(verdictLabel("buy")).toBe("BUY");
    expect(verdictLabel("avoid")).toBe("AVOID");
    expect(verdictLabel("wait")).toBe("WAIT");
    expect(verdictLabel(undefined)).toBe("WAIT");
    expect(verdictLabel("strong_buy")).toBe("WAIT");
  });

  it("says live only when the entry is the live price", () => {
    expect(entryLabel({ live_price: 99 })).toBe("Entry (live)");
    expect(entryLabel({ live_price: null })).toBe("Entry (chart, about 15 min old)");
    expect(entryLabel({})).toBe("Entry (chart, about 15 min old)");
  });

  it("formats prices and refuses non-numbers", () => {
    expect(money(4.585)).toBe("$4.58");
    expect(money(null)).toBe("--");
    expect(money(Number.NaN)).toBe("--");
  });

  it("names where the price came from", () => {
    const base = { checked_at: "2026-12-14T10:47:00-05:00", bars_to: "10:30" };
    expect(footerLine({ ...base, price: 99, price_source: "live" }, clock)).toBe(
      "Checked 10:47 ET, chart bars to 10:30 ET, live price $99.00");
    expect(footerLine({ ...base, price: 98, price_source: "chart" }, clock)).toBe(
      "Checked 10:47 ET, chart bars to 10:30 ET, chart price $98.00");
    expect(footerLine({ checked_at: base.checked_at, price: 195.5, price_source: "daily" }, clock)).toBe(
      "Checked 10:47 ET, daily price $195.50");
    expect(footerLine({}, clock)).toBe("");
  });
});
