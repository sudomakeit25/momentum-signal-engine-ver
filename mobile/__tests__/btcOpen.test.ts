import { btcHeadline, btcPollMs, btcRecordLine, btcStockLine, groupStocks, marketHeadline } from "../src/lib/btcOpen";

const clsk = { symbol: "CLSK", driver: "BTC/USD", driver_name: "bitcoin", ratio: 1.1, typical_miss: 1.2, last_close: 5.11,
               gap_pct: 0.48, open: 5.13, low: 5.07, high: 5.2,
               record: { days: 60, median_miss: 1.55, inside_pct: 80, moved_days: 39, same_direction_pct: 95 } };
const sbet = { ...clsk, symbol: "SBET", driver: "ETH/USD", driver_name: "ether", ratio: 0.98 };
const coins = {
  "BTC/USD": { name: "bitcoin", at_close: 44655.9, now: 44850.88, move_pct: 0.44 },
  "ETH/USD": { name: "ether", at_close: 2900, now: 2958, move_pct: 2 },
};

describe("crypto points to the open", () => {
  it("says where each coin is and what it points to", () => {
    expect(btcHeadline({ phase: "before_open", coins })).toBe("Bitcoin +0.44%, ether +2.00% since the last close");
    expect(btcHeadline({ phase: "before_open", coins: { ...coins, "BTC/USD": { ...coins["BTC/USD"], move_pct: null } } })).toBe(
      "Ether +2.00% since the last close (bitcoin price unavailable)");
    expect(btcHeadline({ phase: "before_open", closes_final: false,
                         coins: { ...coins, "ETH/USD": { ...coins["ETH/USD"], move_pct: null } } })).toBe(
      "Bitcoin +0.44% since the last close (ether price unavailable, closing prices not final yet)");
    // a cent is 2% of a $0.54 stock
    expect(btcStockLine({ ...clsk, last_close: 0.5446, open: 0.5529, gap_pct: 1.52, low: 0.542, high: 0.5638 })).toBe(
      "$0.5529 (+1.5%), range $0.5420 to $0.5638");
    expect(btcHeadline({ phase: "before_open", coins: { "BTC/USD": { ...coins["BTC/USD"], move_pct: null } } })).toBe(
      "Coin prices could not be read right now");
    expect(btcHeadline({ phase: "before_open", closes_final: false, coins })).toBe(
      "Bitcoin +0.44%, ether +2.00% since the last close (closing prices not final yet)");
    expect(btcStockLine(clsk)).toBe("$5.13 (+0.5%), range $5.07 to $5.20");
    expect(btcRecordLine(clsk)).toBe("1.10x bitcoin · right way 95% of 39 · in range 80% · miss 1.6 pts");
    expect(btcRecordLine(sbet)).toBe("0.98x ether · right way 95% of 39 · in range 80% · miss 1.6 pts");
  });
  it("reads a server from before ether (bitcoin only)", () => {
    expect(btcHeadline({ phase: "before_open", btc: { at_close: 44655.9, now: 44850.88, move_pct: 0.44 } })).toBe(
      "Bitcoin +0.44% since the last close");
    expect(btcHeadline({ phase: "before_open" })).toBe("Coin prices could not be read right now");
    const old = { symbol: "CLSK", ratio: 1.1, typical_miss: 1.2, record: { days: 0 },
                  today: { date: "2026-12-21", btc_pct: -1.48, said_gap_pct: -1.63, actual_gap_pct: -0.8, miss: 0.83 } };
    expect(btcStockLine(old)).toBe("bitcoin -1.48% overnight: said -1.6%, opened -0.8%");
    expect(btcRecordLine(old)).toBe("1.10x bitcoin");
  });
  it("during the session, what its own coin said against the open", () => {
    const today = { date: "2026-12-21", coin_pct: 2.1, btc_pct: 2.1, said_gap_pct: 2.06, actual_gap_pct: 2.5, miss: 0.44 };
    expect(btcHeadline({ phase: "session" })).toBe("Session open: what the estimate said at 9:30 against the actual open");
    expect(btcStockLine({ ...sbet, today })).toBe("ether +2.10% overnight: said +2.1%, opened +2.5%");
    expect(btcStockLine({ ...clsk, today: { ...today, coin_pct: -1.48, btc_pct: -1.48 } })).toBe(
      "bitcoin -1.48% overnight: said +2.1%, opened +2.5%");
  });
  it("keeps asking through the session until the open is in, then every 5 minutes", () => {
    const today = { date: "2026-12-21", btc_pct: 1, said_gap_pct: 1.1, actual_gap_pct: 1, miss: -0.1 };
    expect(btcPollMs(undefined)).toBe(60_000);
    expect(btcPollMs({ phase: "before_open", stocks: [clsk] })).toBe(60_000);
    expect(btcPollMs({ retry: true, stocks: [] })).toBe(60_000);
    // 9:31: session, the open not in the data yet (the review found polling stopped here for the day)
    expect(btcPollMs({ phase: "session", stocks: [clsk, { ...clsk, symbol: "MARA" }] })).toBe(60_000);
    expect(btcPollMs({ phase: "session", stocks: [{ ...clsk, today }, clsk] })).toBe(60_000);
    expect(btcPollMs({ phase: "session", stocks: [{ ...clsk, today }, { ...clsk, symbol: "MARA", today }] })).toBe(300_000);
    expect(btcPollMs({ phase: "session", stocks: [] })).toBe(60_000);
  });
  it("adds the chip stocks' move and says when an estimate is the stock's own price", () => {
    const chip = { symbol: "SMH", name: "chip stocks", at_close: 443.97, now: 428.8, move_pct: -3.42, as_of: "2026-12-22T04:15-05:00" };
    expect(btcHeadline({ phase: "before_open", coins, chip })).toBe(
      "Bitcoin +0.44%, ether +2.00%, chip stocks -3.42% since the last close");
    // not traded since the close yet: left out, not "unavailable"
    expect(btcHeadline({ phase: "before_open", coins, chip: { ...chip, move_pct: null } })).toBe(
      "Bitcoin +0.44%, ether +2.00% since the last close");
    expect(btcHeadline({ phase: "before_open", coins, chip: null })).toBe("Bitcoin +0.44%, ether +2.00% since the last close");
    // "ratio" is the coin alone; with the chips the two fitted weights are shown
    expect(btcRecordLine({ ...clsk, ratio: 1.1, coin_weight: 0.57, chip_ratio: 0.92 })).toBe(
      "0.57x bitcoin + 0.92x chips · right way 95% of 39 · in range 80% · miss 1.6 pts");
    expect(btcRecordLine({ ...clsk, ratio: 1.31, coin_weight: 1.29, chip_ratio: 0.04 })).toBe(
      "1.31x bitcoin · right way 95% of 39 · in range 80% · miss 1.6 pts");
    expect(btcRecordLine({ ...clsk, ratio: 1.0, coin_weight: 1.05, chip_ratio: -0.2 })).toBe(
      "1.05x bitcoin + -0.20x chips · right way 95% of 39 · in range 80% · miss 1.6 pts");
    expect(btcRecordLine({ ...clsk, ratio: 0.57, chip_ratio: 0.92 })).toBe(
      "0.57x bitcoin + 0.92x chips · right way 95% of 39 · in range 80% · miss 1.6 pts");
    expect(btcStockLine({ ...clsk, method: "own", open: 4.86, gap_pct: -4.9, low: 4.78, high: 4.94 })).toBe(
      "$4.86 (-4.9%) at its last trade, range $4.78 to $4.94");
    expect(btcStockLine({ ...clsk, method: "model" })).toBe("$5.13 (+0.5%), range $5.07 to $5.20");
    const today = { date: "2026-12-22", coin_pct: 1.06, chip_pct: -4.5, btc_pct: 1.06, said_gap_pct: -3.5, actual_gap_pct: -2.7, miss: 0.8 };
    expect(btcStockLine({ ...clsk, today })).toBe("bitcoin +1.06%, chips -4.50% overnight: said -3.5%, opened -2.7%");
  });
  it("splits the stocks into the crypto card and the space card", () => {
    const rklb = { ...clsk, symbol: "RKLB", group: "space" as const, driver: "QQQ", driver_name: "the Nasdaq 100", ratio: 1.2 };
    const tagged = { ...clsk, group: "crypto" as const };
    expect(groupStocks([clsk, rklb, tagged, sbet], "crypto").map((s) => s.symbol)).toEqual(["CLSK", "CLSK", "SBET"]);
    expect(groupStocks([clsk, rklb, tagged, sbet], "space").map((s) => s.symbol)).toEqual(["RKLB"]);
    expect(groupStocks([], "space")).toEqual([]);
    // a server from before the space stocks sends no group: everything is the crypto card's
    expect(groupStocks([clsk, sbet], "space")).toEqual([]);
    expect(btcRecordLine(rklb)).toBe("1.20x the Nasdaq 100 · right way 95% of 39 · in range 80% · miss 1.6 pts");
    const qqq = { symbol: "QQQ", name: "the Nasdaq 100", at_close: 600, now: 597, move_pct: -0.5, as_of: "2026-12-21T20:30-05:00" };
    expect(marketHeadline({ phase: "before_open", markets: { QQQ: qqq } })).toBe("The Nasdaq 100 -0.50% since the last close");
    expect(marketHeadline({ phase: "before_open", closes_final: false, markets: { QQQ: qqq } })).toBe(
      "The Nasdaq 100 -0.50% since the last close (closing prices not final yet)");
    expect(marketHeadline({ phase: "before_open", markets: { QQQ: { ...qqq, move_pct: null } } })).toBe(
      "The Nasdaq 100 has not traded since the close yet");
    expect(marketHeadline({ phase: "before_open" })).toBe("The Nasdaq 100 has not traded since the close yet");
    expect(marketHeadline({ phase: "session", markets: {} })).toBe(
      "Session open: what the estimate said at 9:30 against the actual open");
    const today = { date: "2026-12-21", coin_pct: -0.5, btc_pct: -0.5, said_gap_pct: -0.6, actual_gap_pct: -1.3, miss: -0.7 };
    expect(btcStockLine({ ...rklb, today })).toBe("the Nasdaq 100 -0.50% overnight: said -0.6%, opened -1.3%");
  });
  it("copes with missing pieces", () => {
    expect(btcStockLine({ symbol: "X", ratio: 1, typical_miss: 1, record: { days: 0 } })).toBe("no estimate right now");
    expect(btcRecordLine({ symbol: "X", ratio: 0.66, typical_miss: 1, record: { days: 0 } })).toBe("0.66x bitcoin");
  });
});
