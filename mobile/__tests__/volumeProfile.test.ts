import { pocRow, rowHolding, type ProfileRow } from "../src/lib/volumeProfile";

const rows = (edges: number[], volumes: number[]): ProfileRow[] =>
  volumes.map((volume, i) => ({
    price_low: edges[i], price_high: edges[i + 1], price_mid: (edges[i] + edges[i + 1]) / 2, volume,
  }));

const PROFILE = rows([10, 11, 12, 13, 14], [100, 900, 300, 200]);
// a stock that closed at 25 for the whole window: every row is 25 to 25, the volume in the last
const FLAT = rows([25, 25, 25, 25], [0, 0, 5000]);
// under a dollar, rounded to cents: rows share their edges
const PENNY = rows([0.48, 0.48, 0.49, 0.49, 0.5], [10, 20, 90, 30]);

describe("rowHolding", () => {
  it.each([
    [10, 0], [10.99, 0], [11, 1], [12.5, 2], [13, 3], [13.99, 3],
    [14, 3],                       // the top edge belongs to the top row
  ])("%s is in row %s", (price, row) => {
    expect(rowHolding(PROFILE, price)).toBe(row);
  });

  it.each([9.99, 14.01, null, undefined, NaN, Infinity])("%s is in no row", (price) => {
    expect(rowHolding(PROFILE, price as number | null | undefined)).toBeNull();
  });

  it("finds the one row with the volume for a stock that closed at one price", () => {
    expect(rowHolding(FLAT, 25)).toBe(2);
  });

  it("an empty profile holds nothing", () => {
    expect(rowHolding([], 12)).toBeNull();
  });
});

describe("pocRow", () => {
  it("is the row the server names, whatever the price says", () => {
    expect(pocRow(PROFILE, 11.5, 1)).toBe(1);
    expect(pocRow(PENNY, 0.49, 2)).toBe(2);      // by price it would be row 1: both read 0.49
    expect(pocRow(PROFILE, 11.5, 0)).toBe(0);    // row 0 is a row, not "no index"
  });

  it("is none when the server says there is none", () => {
    expect(pocRow(PROFILE, 0, null)).toBeNull();
    expect(pocRow(PROFILE, 11.5, null)).toBeNull();     // even when the price sits in a row
  });

  it("falls back to the price for a server that sends no index", () => {
    expect(pocRow(PROFILE, 11.5)).toBe(1);
    expect(pocRow(PROFILE, 11.5, undefined)).toBe(1);
    expect(pocRow(FLAT, 25)).toBe(2);            // no row used to be marked
    expect(pocRow(PROFILE, undefined)).toBeNull();
  });

  it.each([-1, 4, 99, 1.5, NaN])("ignores an index that is not a row (%s)", (index) => {
    expect(pocRow(PROFILE, 11.5, index)).toBeNull();
  });
});
