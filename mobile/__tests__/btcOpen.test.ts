import { btcHeadline, btcPollMs, btcRecordLine, btcStockLine } from "../src/lib/btcOpen";

const clsk = { symbol: "CLSK", ratio: 1.1, typical_miss: 1.2, last_close: 5.11, gap_pct: 0.48, open: 5.13, low: 5.07, high: 5.2,
               record: { days: 60, median_miss: 1.55, inside_pct: 80, moved_days: 39, same_direction_pct: 95 } };

describe("bitcoin points to the open", () => {
  it("says where bitcoin is and what it points to", () => {
    expect(btcHeadline({ phase: "before_open", btc: { at_close: 44655.9, now: 44850.88, move_pct: 0.44 } })).toBe(
      "Bitcoin +0.44% since the last close");
    expect(btcHeadline({ phase: "before_open", btc: { at_close: null, now: null, move_pct: null } })).toBe(
      "Bitcoin's price could not be read right now");
    expect(btcHeadline({ phase: "before_open", closes_final: false, btc: { at_close: 1, now: 1, move_pct: -0.2 } })).toBe(
      "Bitcoin -0.20% since the last close (closing prices not final yet)");
    expect(btcStockLine(clsk)).toBe("$5.13 (+0.5%), range $5.07 to $5.20");
    expect(btcRecordLine(clsk)).toBe("1.10x bitcoin · right way 95% of 39 · in range 80% · miss 1.6 pts");
  });
  it("during the session, what it said against the open", () => {
    const s = { ...clsk, open: undefined, gap_pct: undefined, today: { date: "2026-12-21", btc_pct: -1.48, said_gap_pct: -1.63,
                actual_gap_pct: -0.8, miss: 0.83 } };
    expect(btcHeadline({ phase: "session" })).toBe("Session open: what bitcoin said at 9:30 against the actual open");
    expect(btcStockLine(s)).toBe("bitcoin -1.48% overnight: said -1.6%, opened -0.8%");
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
  it("copes with missing pieces", () => {
    expect(btcStockLine({ symbol: "X", ratio: 1, typical_miss: 1, record: { days: 0 } })).toBe("no estimate right now");
    expect(btcRecordLine({ symbol: "X", ratio: 0.66, typical_miss: 1, record: { days: 0 } })).toBe("0.66x bitcoin");
  });
});
