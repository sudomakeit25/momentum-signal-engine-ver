import React from "react";
import { renderWithProviders } from "./_helpers";
import ComparisonScreen from "../app/comparison";

const days = Array.from({ length: 10 }, (_, i) => `2026-12-${String(i + 1).padStart(2, "0")}`);
const bar = (day: string, close: number) => ({ timestamp: `${day}T05:00:00Z`, open: close, high: close, low: close, close, volume: 1 });

// SPY has all ten days: flat for five, then 30% up. QQQ was "listed" on the sixth day.
const SPY = { symbol: "SPY", bars: days.map((d, i) => bar(d, i < 5 ? 100 : 130)) };
const QQQ = { symbol: "QQQ", bars: days.slice(5).map((d, i) => bar(d, 20 + i)) };

describe("ComparisonScreen", () => {
  beforeEach(() => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn((url: string) =>
      Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve(String(url).includes("/chart/SPY") ? SPY : QQQ),
      }),
    );
  });

  it("measures both from the first day they share, and says which day that is", async () => {
    // Paired bar by bar from the start, SPY's flat first half was drawn against QQQ's
    // days and the legend showed SPY +0.0% for a period in which it never moved... because
    // those were not the same days at all.
    const { findByText, getByText } = renderWithProviders(<ComparisonScreen />);
    expect(await findByText("Both measured since 2026-12-06, the first day they share.")).toBeTruthy();
    expect(getByText(/\+0\.0+%/)).toBeTruthy();          // SPY from the 6th: 130 to 130
    expect(getByText(/\+20\.0+%/)).toBeTruthy();         // QQQ from the 6th: 20 to 24
  });

  it("says when the prices could not be loaded (it read \"No chart data.\")", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn(() =>
      Promise.resolve({ ok: false, status: 500, json: () => Promise.resolve({}) }));
    const { findByText, queryByText } = renderWithProviders(<ComparisonScreen />);
    expect(await findByText(/The prices could not be loaded: API error 500/)).toBeTruthy();
    expect(queryByText("No chart data.")).toBeNull();
  });

  it("says there is nothing to draw when the two share no day", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn((url: string) =>
      Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve(String(url).includes("/chart/SPY")
          ? { symbol: "SPY", bars: [bar("2026-11-01", 1), bar("2026-11-02", 2)] }
          : { symbol: "QQQ", bars: [bar("2026-12-01", 1), bar("2026-12-02", 2)] }),
      }),
    );
    const { findByText } = renderWithProviders(<ComparisonScreen />);
    expect(await findByText("No chart data.")).toBeTruthy();
  });
});
