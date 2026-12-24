import { insiderKind, insiderTotals, otherLabel } from "../src/lib/insider";

const NOW = new Date("2026-12-24T12:00:00Z");
const row = (transaction_type: string, acquired_disposed: string, value: number, filing_date = "2026-12-01") =>
  ({ transaction_type, acquired_disposed, value, filing_date });

describe("insiderKind", () => {
  it.each([
    ["P-Purchase", "A", "buy"],
    ["S-Sale", "D", "sell"],
    ["A-Award", "A", "other"],          // a stock grant is acquired, not bought
    ["M-Exempt", "A", "other"],         // an option exercise
    ["G-Gift", "D", "other"],
    ["F-InKind", "D", "other"],         // shares withheld for tax
    ["D-Sale to Issuer", "D", "other"], // a coded row is judged by its code, not by a word in its name
    ["C-Conversion (purchase right)", "A", "other"],
    ["Purchase", "", "buy"],
    ["Open-market purchase", "A", "buy"],      // words with a dash in them are not a code
    ["Sale (10b5-1 plan)", "D", "sell"],
    ["s-sale", "D", "sell"],                    // lower case
    ["S - Sale", "D", "sell"],                  // spaces around the dash
    ["Sale", "", "sell"],
    ["", "A", "other"],
    ["", "D", "other"],
  ])("%s / %s is %s", (type, letter, want) => {
    expect(insiderKind({ transaction_type: type, acquired_disposed: letter })).toBe(want);
  });

  it("copes with missing fields", () => {
    expect(insiderKind({})).toBe("other");
    expect(insiderKind({ transaction_type: null, acquired_disposed: null })).toBe("other");
  });
});

describe("otherLabel", () => {
  it("says which way the shares went", () => {
    expect(otherLabel({ acquired_disposed: "A" })).toBe("ACQUIRED");
    expect(otherLabel({ acquired_disposed: "d" })).toBe("DISPOSED");
    expect(otherLabel({})).toBe("OTHER");
  });
});

describe("insiderTotals", () => {
  it("counts only open-market buys and sales (the reviewed case)", () => {
    // one purchase and one sale of 50,000, a grant and an option exercise of 375,000:
    // the screen showed Buys 50,000, Sells 425,000, Net -375,000
    const trades = [row("P-Purchase", "A", 50_000), row("S-Sale", "D", 50_000), row("A-Award", "A", 200_000), row("M-Exempt", "A", 175_000)];
    expect(insiderTotals(trades, NOW)).toEqual({ buys: 50_000, sells: 50_000, net: 0 });
  });

  it("leaves out filings older than the window", () => {
    const trades = [row("P-Purchase", "A", 10, "2026-12-20"), row("P-Purchase", "A", 99, "2026-08-01")];
    expect(insiderTotals(trades, NOW).buys).toBe(10);
  });

  it("copes with missing values and dates, and with no trades", () => {
    const odd = [
      { transaction_type: "S-Sale", acquired_disposed: "D", value: null, filing_date: "2026-12-01" },
      { transaction_type: "S-Sale", acquired_disposed: "D", value: 5, filing_date: "junk" },
    ];
    expect(insiderTotals(odd, NOW)).toEqual({ buys: 0, sells: 0, net: 0 });
    expect(insiderTotals([], NOW)).toEqual({ buys: 0, sells: 0, net: 0 });
  });
});
