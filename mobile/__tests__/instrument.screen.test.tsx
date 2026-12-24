import React from "react";
import { fireEvent, waitFor } from "@testing-library/react-native";
import { renderWithProviders } from "./_helpers";
import InstrumentScreen from "../app/instrument/[symbol]";

const ANALYZER = {
  symbol: "NVDA",
  price: 201.68,
  change_pct: 3.2,
  trend: "bullish",
  verdict: "strong_buy",
  grade: "A",
  composite_score: 88,
  scores: { trend: 80, momentum: 85, quality: 75, risk: 70 },
  strengths: ["EMAs stacked", "Relative strength high"],
  weaknesses: ["Overbought RSI"],
};

const TRENDS = {
  symbol: "NVDA",
  regime: "secular_uptrend",
  returns: { "1y_pct": 98.7, "3y_pct": 210, "5y_pct": 2721 },
};

const SEASONALITY = {
  symbol: "NVDA",
  years_covered: 2,
  months: [
    { month: 1, label: "Jan", avg_pct: 5.2, win_rate: 70, sample_size: 2 },
    { month: 7, label: "Jul", avg_pct: 8.1, win_rate: 80, sample_size: 2 },
  ],
  heatmap: [
    { year: 2024, Jan: 5.2, Jul: 8.1 },
    { year: 2023, Jan: -2.3, Jul: 4.0 },
  ],
  best_month: { month: 7, label: "Jul", avg_pct: 8.1, win_rate: 80, sample_size: 2 },
  worst_month: { month: 1, label: "Jan", avg_pct: -2.3, win_rate: 40, sample_size: 2 },
};

const FUNDAMENTALS_EMPTY = {
  header: {
    symbol: "NVDA",
    name: "NVDA",
    sector: "",
    industry: "",
    market_cap: 0,
    price: 0,
    pe_ttm: 0,
    eps_ttm: 0,
  },
  has_fundamentals: false,
};

const CHART = {
  symbol: "NVDA",
  bars: Array.from({ length: 10 }, (_, i) => ({
    timestamp: `2026-04-${String(i + 1).padStart(2, "0")}T00:00:00Z`,
    open: 100 + i,
    high: 102 + i,
    low: 99 + i,
    close: 101 + i,
    volume: 1_000_000,
  })),
};

const INDICATORS = {
  symbol: "NVDA",
  snapshot: {
    price: 201.68,
    rsi: 68.4,
    macd_line: 1.23,
    macd_signal: 0.98,
    macd_hist: 0.25,
    bb_upper: 210,
    bb_lower: 180,
    bb_pct: 0.72,
    stoch_k: 74,
    stoch_d: 68,
    williams_r: -22,
    roc_10: 4.2,
    roc_21: 12.1,
    roc_63: 28.5,
  },
  mood: { score: 72.3, label: "greed" },
  verdict: "neutral",
};

const AGENT_TOPICS = [
  { key: "whats_happening", label: "What's happening?" },
  { key: "full_analysis", label: "Full Analysis" },
];

const AGENT_RESPONSE = {
  markdown: "## Summary\nNVDA is riding an AI wave with strong DC revenue.",
  model: "claude-opus-4-7",
};

const BUY_CHECK_BUY = {
  ok: true,
  symbol: "NVDA",
  verdict: "buy",
  reasons: ["V reversal setup now, tape not Choppy, stop $95.00", "Daily trend bullish, rated buy (grade B)"],
  checked_at: "2026-12-14T10:47:00-05:00",
  session_open: true,
  bars_to: "10:30",
  live_price: 99,
  price: 99,
  price_source: "live",
  plan: { entry: 99, stop: 95, target: 107 },
  track_record: ["V reversal alerts: right at the close 57% of 47 in 30 days"],
  note: "A fixed rule set, not advice.",
};

const GAP_STATS = {
  ok: true,
  symbol: "NVDA",
  windows: [
    {
      sessions: 20,
      up: { n: 8, avg_gap: 4.63, held: 2, kept: 4, filled: 3 },
      down: { n: 12, avg_gap: -3.29, held: 5, kept: 7, filled: 6 },
      level: 0,
    },
  ],
  today: { date: "2026-12-14", open: 4.55, prev_close: 4.585, gap: -0.76, smaller_than: 20, of: 131 },
  note: "Past frequencies, not a forecast.",
};

let buyCheckReply: unknown = BUY_CHECK_BUY;
let analyzerReply: unknown = ANALYZER;

// Rows as the data source sends them: a coded type and the letter A or D.
const today = new Date().toISOString().slice(0, 10);
const insiderRow = (transaction_type: string, acquired_disposed: string, value: number, shares: number | null = 1000) => ({
  filing_date: today, transaction_date: today, reporter_name: "Jane Doe", reporter_title: "CFO",
  transaction_type, shares, price: 50, value, acquired_disposed, link: "",
});
const INSIDER = {
  symbol: "NVDA",
  count: 5,
  trades: [
    insiderRow("P-Purchase", "A", 50_000),
    insiderRow("S-Sale", "D", 60_000),
    insiderRow("A-Award", "A", 200_000),
    insiderRow("M-Exempt", "A", 175_000),
    insiderRow("G-Gift", "D", 1_000, null),            // a missing share count used to take the screen down
  ],
};

function routeFetch(url: string) {
  if (url.includes("/buy-check/")) return buyCheckReply;
  if (url.includes("/gap-stats/")) return GAP_STATS;
  if (url.includes("/analyzer/")) return analyzerReply;
  if (url.includes("/trends/")) return TRENDS;
  if (url.includes("/seasonality")) return SEASONALITY;
  if (url.includes("/fundamentals")) return FUNDAMENTALS_EMPTY;
  if (url.includes("/news")) return { articles: [] };
  if (url.includes("/chart/")) return CHART;
  if (url.includes("/instrument/") && url.includes("/indicators"))
    return INDICATORS;
  if (url.includes("/agent/topics")) return AGENT_TOPICS;
  if (url.includes("/agent/")) return AGENT_RESPONSE;
  if (url.includes("/insider-trades")) return INSIDER;
  if (url.includes("/watchlist/server")) return ["AAPL"];
  return {};
}

describe("InstrumentScreen", () => {
  beforeEach(() => {
    buyCheckReply = BUY_CHECK_BUY;
    analyzerReply = ANALYZER;
    const routerModule = require("expo-router");
    routerModule.__setSearchParams({ symbol: "NVDA" });
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn((url: string) =>
      Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve(routeFetch(String(url))),
      }),
    );
  });

  it("renders the section tabs", () => {
    const { getByText } = renderWithProviders(<InstrumentScreen />);
    for (const label of [
      "Overview",
      "Indicators",
      "Pattern",
      "Seasonality",
      "Earnings",
      "Insider",
      "Fundamentals",
      "News",
    ]) {
      expect(getByText(label)).toBeTruthy();
    }
  });

  it("Insider counts only open-market buys and sales, and labels the rest", async () => {
    // A grant and an option exercise were drawn as red SELLs and added to "Sells":
    // this read Buys $50,000 against Sells $436,000.
    const { findByText, getByText, getAllByText } = renderWithProviders(<InstrumentScreen />);
    fireEvent.press(getByText("Insider"));
    expect(await findByText("Last 90 Days")).toBeTruthy();
    expect(getAllByText("$50000.00").length).toBeGreaterThanOrEqual(1);      // Buys
    expect(getAllByText("$60000.00").length).toBeGreaterThanOrEqual(1);      // Sells: the one sale
    // the totals, not a row's own value: 60,000 sold less 50,000 bought (each row's own figures are 50,000 or 60,000 or more)
    expect(getByText(/^-?\$10000\.00$/)).toBeTruthy();
    expect(getAllByText("BUY")).toHaveLength(1);
    expect(getAllByText("SELL")).toHaveLength(1);
    expect(getAllByText("ACQUIRED")).toHaveLength(2);                        // the grant and the exercise
    expect(getAllByText("DISPOSED")).toHaveLength(1);                        // the gift
    expect(getByText(/^-- sh @ \$50\.00$/)).toBeTruthy();                    // the row with no share count
  });

  it("Overview shows grade, price, and strengths/weaknesses", async () => {
    const { findByText, getByText } = renderWithProviders(<InstrumentScreen />);
    // Grade letter
    expect(await findByText("A")).toBeTruthy();
    // Price
    expect(await findByText("$201.68")).toBeTruthy();
    // Verdict (lowercased in stub, shown as "strong buy")
    expect(getByText(/strong buy/i)).toBeTruthy();
    // Strength bullets
    expect(await findByText(/EMAs stacked/i)).toBeTruthy();
    expect(await findByText(/Overbought RSI/i)).toBeTruthy();
  });

  it("Overview shows Buy now? with the plan and the track record, in New York time", async () => {
    const { findByText, getByText } = renderWithProviders(<InstrumentScreen />);
    expect(await findByText("Buy now?")).toBeTruthy();
    expect(await findByText("BUY")).toBeTruthy();
    expect(getByText("V reversal setup now, tape not Choppy, stop $95.00")).toBeTruthy();
    expect(getByText("Entry (live)")).toBeTruthy();
    expect(getByText("$99.00")).toBeTruthy();
    expect(getByText("$95.00")).toBeTruthy();
    expect(getByText("Target (2R)")).toBeTruthy();
    expect(getByText("$107.00")).toBeTruthy();
    expect(getByText(/right at the close 57% of 47/)).toBeTruthy();
    expect(getByText(/Checked 10:47 ET, chart bars to 10:30 ET, live price \$99\.00/)).toBeTruthy();
  });

  it("Buy now? on a V shows its exit at the close, since a V's plan has no target", async () => {
    buyCheckReply = { ...BUY_CHECK_BUY, plan: { entry: 99, stop: 95, target: null } };
    const { findByText, getByText, queryByText } = renderWithProviders(<InstrumentScreen />);
    expect(await findByText("Buy now?")).toBeTruthy();
    expect(await findByText("Exit")).toBeTruthy();
    expect(getByText("by the close")).toBeTruthy();
    expect(getByText("$95.00")).toBeTruthy();
    expect(queryByText("Target (2R)")).toBeNull();
    expect(queryByText("--")).toBeNull();
  });

  it("Overview shows the Gaps card with today's gap and each window", async () => {
    const { findByText, getByText } = renderWithProviders(<InstrumentScreen />);
    expect(await findByText("Gaps")).toBeTruthy();
    expect(await findByText(/Today opened -0\.76%/)).toBeTruthy();
    expect(getByText("Last 20: opened higher 8 (40%), lower 12 (60%)")).toBeTruthy();
    expect(getByText(/Gap ups avg \+4\.63%: kept going 2 \(25%\)/)).toBeTruthy();
  });

  it("Buy now? shows the reason when the symbol is not a ticker", async () => {
    buyCheckReply = { ok: false, symbol: "NVDA", verdict: "wait", reasons: ["Not a stock ticker"] };
    const { findByText, queryByText } = renderWithProviders(<InstrumentScreen />);
    expect(await findByText("Not a stock ticker")).toBeTruthy();
    expect(queryByText("Entry (live)")).toBeNull();
  });

  it("Buy now? still shows when the daily analyzer fails", async () => {
    analyzerReply = { error: "analyzer down" };
    buyCheckReply = { ...BUY_CHECK_BUY, verdict: "wait", plan: null, live_price: null,
                      reasons: ["No setup on today's chart right now", "Daily analysis unavailable"] };
    const { findByText, queryByText } = renderWithProviders(<InstrumentScreen />);
    expect(await findByText("analyzer down")).toBeTruthy();
    expect(await findByText("WAIT")).toBeTruthy();
    expect(await findByText("No setup on today's chart right now")).toBeTruthy();
    expect(queryByText("Stop")).toBeNull();
  });

  it("switching to Seasonality renders the year-by-month table", async () => {
    const { findByText, getByText } = renderWithProviders(<InstrumentScreen />);
    await findByText("A");
    fireEvent.press(getByText("Seasonality"));
    expect(await findByText(/Probability %/i)).toBeTruthy();
    expect(await findByText(/Avg return %/i)).toBeTruthy();
    expect(await findByText("2024")).toBeTruthy();
    expect(await findByText("2023")).toBeTruthy();
    expect(await findByText("Jul")).toBeTruthy();
    expect(await findByText("Jan")).toBeTruthy();
  });

  it("Fundamentals tab shows FMP gating banner when has_fundamentals is false", async () => {
    const { findByText, getByText } = renderWithProviders(<InstrumentScreen />);
    await findByText("A");
    fireEvent.press(getByText("Fundamentals"));
    expect(await findByText(/FMP Starter plan required/i)).toBeTruthy();
  });

  it("News tab shows empty state when no articles", async () => {
    const { findByText, getByText } = renderWithProviders(<InstrumentScreen />);
    await findByText("A");
    fireEvent.press(getByText("News"));
    expect(await findByText(/No news mentioning NVDA/i)).toBeTruthy();
  });

  it("Indicators tab shows RSI, mood, and MACD values", async () => {
    const { findByText, getByText } = renderWithProviders(<InstrumentScreen />);
    await findByText("A");
    fireEvent.press(getByText("Indicators"));
    expect(await findByText(/Market Mood Meter/i)).toBeTruthy();
    expect(await findByText(/RSI \(14\)/i)).toBeTruthy();
    expect(await findByText(/68\.4/)).toBeTruthy(); // RSI value
    expect(await findByText(/greed/)).toBeTruthy(); // mood label
  });

  it("Overview shows AI Agent topic buttons that open a sheet", async () => {
    const { findByText, getByText, queryByText } = renderWithProviders(
      <InstrumentScreen />,
    );
    await findByText("A");
    // Topic button
    const topicBtn = await findByText("What's happening?");
    expect(topicBtn).toBeTruthy();
    // Modal not open yet
    expect(queryByText(/AI wave/)).toBeNull();
    fireEvent.press(topicBtn);
    // Modal content appears
    expect(await findByText(/AI wave/)).toBeTruthy();
    // Close the sheet
    fireEvent.press(getByText("Done"));
  });
});
