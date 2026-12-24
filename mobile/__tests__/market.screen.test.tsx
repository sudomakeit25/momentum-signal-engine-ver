import React from "react";
import { ScrollView } from "react-native";
import { act, fireEvent, waitFor } from "@testing-library/react-native";
import { renderWithProviders } from "./_helpers";
import MarketScreen from "../app/(tabs)/market";
import ScannerScreen from "../app/(tabs)/index";

const BREADTH = {
  total: 100,
  bullish: 62,
  bearish: 28,
  neutral: 10,
  above_ema21: 72,
  bullish_pct: 62.0,
  above_ema21_pct: 72.0,
};

const REGIME = {
  regime: "trending_up",
  description: "SPY in a strong uptrend with healthy breadth.",
  recommendation: { bias: "long", position_size: "full", stop_width: "normal" },
  spy_price: 589.12,
  spy_change_20d: 3.4,
};

const SECTORS = [
  {
    sector: "Semiconductors",
    symbols: 12,
    dp_accumulating: 4,
    dp_distributing: 1,
    of_bullish: 5,
    of_bearish: 1,
    of_unusual_count: 9,
    momentum_count: 6,
    avg_momentum_score: 72.5,
    flow_direction: "inflow",
    flow_strength: 0.68,
  },
];

const SIGNALS = [
  {
    symbol: "NVDA",
    action: "BUY",
    setup_type: "momentum_breakout",
    entry: 200.5,
    target: 215,
    stop_loss: 195,
    confidence: 0.82,
    reason: "",
    rr_ratio: 2.9,
  },
];

const SQUEEZE = [
  {
    symbol: "WDAY",
    price: 148.88,
    days_to_cover: 6.16,
    shares_short: 12_000_000,
    si_change_pct: 2.9,
    price_change_5d: 19.58,
    recent_short_vol_pct: 66,
    settlement_date: "2026-05-15",
    squeeze_score: 84.6,
  },
];

const OVERNIGHT = {
  ok: true,
  sessions: 20,
  sort: "opened_higher",
  rows: [
    { symbol: "GE", sessions: 100, opened_higher: 63, opened_higher_pct: 63, up_night_down_day: 30,
      avg_up_night: 0.78, avg_down_night: -0.87, overnight_avg: 0.19, day_avg: -0.14,
      overnight_total: 18.6, day_total: -14.3, night_minus_day: 32.9, last_close: 346.19,
      from: "2026-07-23", to: "2026-12-11" },
  ],
  baseline: { symbol: "SPY", sessions: 100, opened_higher: 56, opened_higher_pct: 56, up_night_down_day: 25,
    avg_up_night: 0.48, avg_down_night: -0.46, overnight_avg: 0.07, day_avg: -0.11,
    overnight_total: 6.9, day_total: -11.5, night_minus_day: 18.4, last_close: 705.29,
    from: "2026-07-23", to: "2026-12-11" },
};

const BIG = {
  ok: true,
  sessions: 20,
  sort: "big_days",
  rows: [
    { symbol: "NBIS", sessions: 20, opened_higher: 10, opened_higher_pct: 50, up_night_down_day: 7,
      overnight_avg: 0.1, day_avg: -1.2, overnight_total: 1.3, day_total: -35.3, night_minus_day: 36.6,
      last_close: 84.29, big_up: 6, big_down: 9, big_days: 15, big_swing_days: 19, biggest_up: 20.3,
      biggest_down: -16.1, from: "2026-11-13", to: "2026-12-11" },
  ],
};

const PICKS = {
  ok: true,
  picks: [{ symbol: "GE", up: 63, sessions: 100, up_pct: 63, recent_up: 13, recent_sessions: 20, edge: 6.2,
            beyond_chance: false, avg_night: 0.16, avg_after_costs: 0.12, last_close: 338.4, earnings_known: false }],
  left_out: [{ symbol: "KO", why: "goes ex-dividend $0.53 at the next open" }],
  notes: ["Earnings dates could not be checked"],
  record: { nights: 4, up: 3, avg: 0.21, avg_after_costs: 0.17 },
  cost_bp: 2,
  night_cost: 0.04,
  big: [{ symbol: "NET", avg_night: 0.43, typical_night: 0.13, few_nights: true, beyond_chance: false,
          recent_avg_night: 1.05, recent_sessions: 20, up: 53, sessions: 100, avg_up_night: 2.25,
          avg_down_night: -1.63, last_close: 311.54 }],
  spy_avg_night: 0.08,
  record_big: { nights: 2, up: 1, avg: 0.4 },
  note: "Buy near the close, sell at the open.",
};

const MARKET = {
  ok: true, retry: false, building: false, through: "2026-12-11", built_at: "2026-12-14T08:00-05:00",
  summary: { liquid: 1929, passed: 499, t2: 27, chance_t2: 44, t3: 1, chance_t3: 2.6 },
  rows: [{ symbol: "RCL", name: "Royal Caribbean Group", adr: false, price: 316.0, dollar_volume_m: 603, sessions: 100,
           up: 56, avg_night: 0.43, typical_night: 0.3, first_half: 0.49, second_half: 0.38, recent_sessions: 20,
           recent_avg_night: 0.3, net100: 46.5, net20: 5.1, t: 2.57, avg_up_night: 1.2, avg_down_night: -0.9,
           few_nights: false, fading: false },
         { symbol: "GFI", name: "Gold Fields Ltd ADR", adr: true, price: 36.25, dollar_volume_m: 134, sessions: 100,
           up: 56, avg_night: 0.51, typical_night: 0.49, first_half: 0.57, second_half: 0.45, recent_sessions: 20,
           recent_avg_night: 0.9, net100: 51.5, net20: 17.3, t: 1.44, avg_up_night: 1.9, avg_down_night: -1.4,
           few_nights: false, fading: false }],
};

const REVERSALS = {
  patterns: [
    { symbol: "KORU", pattern_type: "breakdown", action: "SELL", trigger_price: 5.75, extreme_price: 5.91, move_pct: -3.4,
      recovery_pct: 5.1, volume_confirmed: true, detected_at: "2026-12-15T16:50:00Z", entry_price: 5.74,
      stop_price: 5.91, target_price: 5.4 },
    { symbol: "AAOZ", pattern_type: "v_reversal", action: "BUY", trigger_price: 46.8, extreme_price: 45.05, move_pct: -6.0,
      recovery_pct: 3.9, volume_confirmed: true, detected_at: "2026-12-15T16:50:00Z", entry_price: 46.8,
      stop_price: 45.05, target_price: 50.3 },
  ],
};

const BTC_ROW = { symbol: "CLSK", driver: "BTC/USD", driver_name: "bitcoin", ratio: 1.1, typical_miss: 1.2, last_close: 5.11,
                  gap_pct: 0.48, open: 5.13, low: 5.07, high: 5.2,
                  record: { days: 60, median_miss: 1.55, inside_pct: 80, moved_days: 39, same_direction_pct: 95 } };
const BTC_OPEN = {
  ok: true, phase: "before_open", btc: { at_close: 44655.9, now: 44850.88, move_pct: 0.44 },
  coins: { "BTC/USD": { name: "bitcoin", at_close: 44655.9, now: 44850.88, move_pct: 0.44 },
           "ETH/USD": { name: "ether", at_close: 2900, now: 2958, move_pct: 2 } },
  // nine rows: the ninth (an ether stock) shows only after "Show all 9"
  stocks: [BTC_ROW, ...["MSTR", "COIN", "MARA", "RIOT", "HUT", "IREN", "CIFR"].map((symbol) => ({ ...BTC_ROW, symbol })),
           { ...BTC_ROW, symbol: "SBET", driver: "ETH/USD", driver_name: "ether", ratio: 0.98 }],
};

// space stocks added to the answer by the test that wants them
let spaceRows: object[] = [];
let reversals: { patterns: object[] } = REVERSALS;

function routeFetch(url: string) {
  if (url.includes("/btc-open")) {
    return spaceRows.length
      ? { ...BTC_OPEN, stocks: [...BTC_OPEN.stocks, ...spaceRows],
          markets: { QQQ: { symbol: "QQQ", name: "the Nasdaq 100", at_close: 600, now: 597, move_pct: -0.5, as_of: null } } }
      : BTC_OPEN;
  }
  if (url.includes("/scanner/intraday-patterns")) return reversals;
  if (url.includes("/whole-market")) return MARKET;
  if (url.includes("/overnight-picks")) return PICKS;
  if (url.includes("/overnight-screen") && url.includes("sort=big_")) return BIG;
  if (url.includes("/overnight-screen")) return OVERNIGHT;
  if (url.includes("/breadth")) return BREADTH;
  if (url.includes("/market/regime")) return REGIME;
  if (url.includes("/sectors/flow")) return SECTORS;
  // Must be checked before the generic "/signals" branch below.
  if (url.includes("/signals/short-squeeze")) return SQUEEZE;
  if (url.includes("/signals")) return SIGNALS;
  return [];
}

describe("MarketScreen", () => {
  beforeEach(() => {
    spaceRows = [];
    reversals = REVERSALS;
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn((url: string) =>
      Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve(routeFetch(String(url))),
      }),
    );
  });

  it("renders regime, breadth, sector flow, and top signals", async () => {
    const { findByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/trending up/i)).toBeTruthy(); // regime
    expect(await findByText(/62\/100/)).toBeTruthy(); // breadth ratio
    expect(await findByText(/Semiconductors/i)).toBeTruthy(); // sector
    expect(await findByText("NVDA")).toBeTruthy(); // signal symbol
    expect(await findByText(/momentum breakout/i)).toBeTruthy();
  });

  it("renders the short squeeze card", async () => {
    const { findByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/SHORT SQUEEZE/i)).toBeTruthy();
    expect(await findByText("WDAY")).toBeTruthy();
    expect(await findByText(/6\.2d to cover/i)).toBeTruthy();
    expect(await findByText("85")).toBeTruthy(); // rounded squeeze score
  });

  it("renders tonight's picks", async () => {
    const { findByText, getByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/TONIGHT'S PICKS/)).toBeTruthy();
    expect(await findByText("$338.40")).toBeTruthy();
    expect(getByText(/up 63\/100 nights \(\+6 on SPY\), within chance · last 20: 13 · avg night \+0\.16%/)).toBeTruthy();
    expect(getByText(/Left out: KO \(goes ex-dividend \$0\.53 at the next open\)/)).toBeTruthy();
    expect(getByText(/Picks so far: up 3 of 4 nights, avg \+0\.21% \(\+0\.17% after costs\)\. After costs: 2bp on each buy and sell, 0\.04% a night\./)).toBeTruthy();
    expect(getByText(/avg night \+0\.16% \(\+0\.12% after costs\)/)).toBeTruthy();
    expect(getByText(/earnings date unknown/)).toBeTruthy();
    expect(getByText("Earnings dates could not be checked.")).toBeTruthy();
    expect(getByText(/Biggest average nights, bigger moves both ways \(SPY \+0\.08%\)/)).toBeTruthy();
    expect(getByText(/avg night \+0\.43%, typical \+0\.13% \(mostly a few big nights\), within chance · up nights \+2\.25% \/ down -1\.63% · last 20 avg \+1\.05%/)).toBeTruthy();
    expect(getByText("These picks so far: up 1 of 2 nights, avg +0.40%")).toBeTruthy();
  });

  it("renders the 5% movers card", async () => {
    const { findByText, getByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText("5% MOVERS · LAST MONTH")).toBeTruthy();
    expect(await findByText("NBIS")).toBeTruthy();
    expect(getByText("15 5% days (6 up, 9 down)")).toBeTruthy();
    expect(getByText("biggest +20.3% / -16.1% · swung 5%+ on 19")).toBeTruthy();
  });

  it("tags each reversal BUY or SELL, so a SELL's target below the price reads right", async () => {
    const { findByText, getByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/^Breakdown · SELL · move -3\.4% · bounced 5\.1% of drop · stop \$5\.91 · target \$5\.40$/)).toBeTruthy();
    expect(getByText(/^V-reversal · BUY · move -6\.0% · \+3\.9% off low · stop \$45\.05 · target \$50\.30$/)).toBeTruthy();
  });

  it("says how many cards could not be loaded when the server is down", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn(() =>
      Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({}) }));
    const { findByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/^10 of 10 cards could not be loaded\. Pull down to try again\.$/, {}, { timeout: 4000 })).toBeTruthy();
  });

  it("says nothing of the kind when everything loaded", async () => {
    const { findByText, queryByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/UP OVERNIGHT · LAST 100 NIGHTS/)).toBeTruthy();
    expect(queryByText(/cards could not be loaded/)).toBeNull();
  });

  it("says a batch from the last session is not live, and when it was seen", async () => {
    // The stored batch has no expiry: on a Saturday the card listed Friday's patterns with nothing to say so.
    const { findByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/^Not live: from the last session \(Dec 15, 11:50 AM ET\)$/)).toBeTruthy();
  });

  it("shows the time of a batch that is live", async () => {
    const now = new Date().toISOString();
    reversals = { patterns: REVERSALS.patterns.map((p) => ({ ...p, detected_at: now })) };
    const { findByText, queryByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/^as of .* ET · prices 15 min behind$/)).toBeTruthy();
    expect(queryByText(/Not live/)).toBeNull();
  });

  it("renders the crypto open card, eight rows and then all", async () => {
    const { findByText, getByText, getAllByText, queryByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText("Bitcoin +0.44%, ether +2.00% since the last close")).toBeTruthy();
    expect(getAllByText("$5.13 (+0.5%), range $5.07 to $5.20")).toHaveLength(8);
    expect(getAllByText("1.10x bitcoin · right way 95% of 39 · in range 80% · miss 1.6 pts")).toHaveLength(8);
    expect(queryByText("SBET")).toBeNull();
    fireEvent.press(getByText("Show all 9"));
    expect(getByText("SBET")).toBeTruthy();
    expect(getByText("0.98x ether · right way 95% of 39 · in range 80% · miss 1.6 pts")).toBeTruthy();
    fireEvent.press(getByText("Show fewer"));
    expect(queryByText("SBET")).toBeNull();
  });

  it("shows no space card for a server from before the space stocks, and one with them", async () => {
    const first = renderWithProviders(<MarketScreen />);
    expect(await first.findByText("CRYPTO POINTS TO THE OPEN")).toBeTruthy();
    expect(first.queryByText("SPACE STOCKS: ESTIMATED OPEN")).toBeNull();
    first.unmount();
    const rklb = { ...BTC_ROW, symbol: "RKLB", group: "space", driver: "QQQ", driver_name: "the Nasdaq 100", ratio: 1.2 };
    spaceRows = [rklb, { ...rklb, symbol: "ASTS" }];
    const { findByText, getByText, getAllByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText("SPACE STOCKS: ESTIMATED OPEN")).toBeTruthy();
    expect(getByText("The Nasdaq 100 -0.50% since the last close")).toBeTruthy();
    expect(getAllByText("1.20x the Nasdaq 100 · right way 95% of 39 · in range 80% · miss 1.6 pts")).toHaveLength(2);
    // the crypto card keeps its own eight rows: the space stocks are not mixed in
    expect(getAllByText("1.10x bitcoin · right way 95% of 39 · in range 80% · miss 1.6 pts")).toHaveLength(8);
    expect(getByText("Show all 9")).toBeTruthy();
  });

  it("renders the whole-market card and switches its ranking", async () => {
    const { findByText, getByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText("WHOLE MARKET · WEEKLY")).toBeTruthy();
    expect(await findByText("1,929 stocks scanned, 499 pass · nights through Fri, Dec 11")).toBeTruthy();
    expect(getByText("27 beat SPY by 2+ standard errors where luck alone gives about 44: no more than luck, a list to watch.")).toBeTruthy();
    expect(getByText("RCL")).toBeTruthy();
    expect(getByText("typical +0.30%, avg +0.43% · halves +0.49% / +0.38% · up 56/100")).toBeTruthy();
    expect(getByText("after costs: +46.5% over 100 nights, +5.1% over the last 20 · 2.6 SE vs SPY")).toBeTruthy();
    expect(getByText("ADR")).toBeTruthy();
    fireEvent.press(getByText("Clearest vs SPY"));
    await waitFor(() => {
      const now = (global as unknown as { fetch: jest.Mock }).fetch.mock.calls.map((c) => String(c[0]));
      expect(now.some((u) => u.includes("/whole-market") && u.includes("sort=t"))).toBe(true);
    });
  });

  it("renders the overnight card and switches its ranking", async () => {
    const { findByText, getByText, getAllByText } = renderWithProviders(<MarketScreen />);
    expect(await findByText(/UP OVERNIGHT · LAST 100 NIGHTS/)).toBeTruthy();
    // Tonight's picks and the ranking are two cards with their own requests:
    // wait for both. (findAllByText answers as soon as the first row is
    // there, so this failed about one run in fourteen on a busy machine.)
    await waitFor(() => expect(getAllByText("GE")).toHaveLength(2));
    expect(getByText("up 63% (63/100)")).toBeTruthy();
    expect(getByText(/avg up night \+0\.78%, avg down night -0\.87% · overnight \+18\.6% vs day -14\.3% · up\s+then down 30x/)).toBeTruthy();
    expect(getByText("Yardstick: SPY went up 56% (56/100) of nights.")).toBeTruthy();
    fireEvent.press(getByText("Up night, down day"));
    const calls = (global as unknown as { fetch: jest.Mock }).fetch.mock.calls.map((c) => String(c[0]));
    await waitFor(() => {
      const now = (global as unknown as { fetch: jest.Mock }).fetch.mock.calls.map((c) => String(c[0]));
      expect(now.some((u) => u.includes("sort=up_night_down_day"))).toBe(true);
    });
    expect(calls.some((u) => u.includes("/overnight-screen") && u.includes("sort=opened_higher"))).toBe(true);
  });
});

// The pull and the count of cards that could not be loaded (from the phone review: neither had a test).
describe("MarketScreen: the pull and the failed-card line", () => {
  const SCAN = [{
    symbol: "ZZZZ", price: 201.68, change_pct: 3.2, volume: 42000000, avg_volume: 40000000,
    relative_strength: 1.12, score: 88, setup_types: ["breakout"], signals: [],
  }];
  const OWN_REQUEST_CARDS = ["/overnight-picks", "/overnight-screen", "/btc-open", "/whole-market"];
  const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));
  type UI = ReturnType<typeof renderWithProviders>;
  // the tab's own scroll view (the Scanner's list has a refresh control too)
  const control = (ui: UI) =>
    ui.UNSAFE_getAllByType(ScrollView)
      .find((s) => s.props.refreshControl && !("data" in s.props))!.props.refreshControl;
  const line = (ui: UI) => {
    const found = ui.queryByText(/could not be loaded/);
    return found ? [found.props.children].flat().join("") : "none";
  };

  let failing: (path: string) => boolean = () => false;
  let hang: (path: string) => boolean = () => false;
  let paths: string[] = [];
  beforeEach(() => {
    failing = () => false;
    hang = () => false;
    paths = [];
    spaceRows = [];
    reversals = REVERSALS;
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn((url: string) => {
      const path = new URL(String(url)).pathname;
      paths.push(path);
      if (hang(path)) return new Promise(() => {});
      if (failing(path)) return Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({}) });
      return Promise.resolve({
        ok: true, status: 200,
        json: () => Promise.resolve(path === "/scan" ? SCAN : routeFetch(String(url))),
      });
    });
  });

  it("a pull repeats this tab's requests and none of the Scanner's, and does not wait for the Scanner", async () => {
    const ui = renderWithProviders(<><ScannerScreen /><MarketScreen /></>);
    await ui.findByText("ZZZZ");
    await ui.findByText(/UP OVERNIGHT · LAST 100 NIGHTS/);
    await act(async () => { await pause(60); });
    const first = paths.filter((p) => p !== "/scan").sort();
    expect(paths).toContain("/scan");
    expect(first.length).toBeGreaterThanOrEqual(14);          // one request or more for each of the tab's 14 keys
    paths.length = 0;
    hang = (p) => p === "/scan";                              // were the Scanner asked, the pull would never settle
    let settled = false;
    await act(async () => {
      control(ui).props.onRefresh().then(() => { settled = true; });
      await pause(300);
    });
    expect([...paths].sort()).toEqual(first);                 // every card again, nothing else
    expect(settled).toBe(true);
    expect(control(ui).props.refreshing).toBe(false);
  });

  it("says when one card could not be loaded", async () => {
    failing = (p) => p === "/breadth";
    const ui = renderWithProviders(<MarketScreen />);
    await ui.findByText(/could not be loaded/, {}, { timeout: 4000 });
    expect(line(ui)).toBe("1 of 10 cards could not be loaded. Pull down to try again.");
  });

  it("counts the IPO card, which reads as no IPOs when its request fails", async () => {
    failing = (p) => p === "/market/ipos";
    const ui = renderWithProviders(<MarketScreen />);
    await ui.findByText(/could not be loaded/, {}, { timeout: 4000 });
    expect(line(ui)).toBe("1 of 10 cards could not be loaded. Pull down to try again.");
  });

  it("drops the line after a good pull, and a later failed pull with the cards still showing says nothing", async () => {
    failing = () => true;
    const ui = renderWithProviders(<MarketScreen />);
    await ui.findByText(/could not be loaded/, {}, { timeout: 4000 });
    expect(line(ui)).toBe("10 of 10 cards could not be loaded. Pull down to try again.");
    failing = () => false;
    await act(async () => { await control(ui).props.onRefresh(); await pause(50); });
    expect(line(ui)).toBe("none");
    failing = () => true;
    await act(async () => { await control(ui).props.onRefresh(); await pause(50); });
    expect(line(ui)).toBe("none");                            // each card still shows what it had
  });

  it("leaves out the cards that make their own request and say so themselves", async () => {
    failing = (p) => OWN_REQUEST_CARDS.includes(p);
    const ui = renderWithProviders(<MarketScreen />);
    await ui.findByText(/TOP SIGNALS|Top signals/i, {}, { timeout: 4000 });
    await act(async () => { await pause(200); });
    expect(line(ui)).toBe("none");
  });
});
