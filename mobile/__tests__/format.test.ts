import { nyStamp, parseDecimal } from "../src/lib/format";

describe("parseDecimal", () => {
  it.each([
    ["152.30", 152.3],
    ["152,30", 152.3],      // a comma locale's decimal pad: parseFloat read this as 152
    ["0", 0],
    [".5", 0.5],
    ["10.", 10],
    [" 7 ", 7],
    ["1,234.5", 1234.5],
    ["-3,5", -3.5],
  ])("reads %s", (text, want) => {
    expect(parseDecimal(text)).toBe(want);
  });

  it.each(["", "  ", "abc", "12abc", "1.2.3", "1,2,3", "$5", "5%", ".", ",", "-"])("refuses %p", (text) => {
    expect(Number.isNaN(parseDecimal(text))).toBe(true);
  });

  it("refuses nothing at all", () => {
    expect(Number.isNaN(parseDecimal(null))).toBe(true);
    expect(Number.isNaN(parseDecimal(undefined))).toBe(true);
  });
});

describe("nyStamp", () => {
  it("shows the server's UTC stamp in New York time", () => {
    expect(nyStamp("2026-12-23T18:37:14.969845+00:00")).toBe("Dec 23, 1:37 PM ET");
  });

  it("does not depend on how the zone is written", () => {
    expect(nyStamp("2026-12-23T13:37:14-05:00")).toBe("Dec 23, 1:37 PM ET");
    expect(nyStamp("2026-12-23T18:37:14Z")).toBe("Dec 23, 1:37 PM ET");
  });

  it("is summer time in summer", () => {
    expect(nyStamp("2026-07-01T18:37:00+00:00")).toBe("Jul 1, 2:37 PM ET");
  });

  it("falls back to UTC, said as such, on an engine without the zone", () => {
    const spy = jest.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("Invalid time zone specified: America/New_York");
    });
    try {
      expect(nyStamp("2026-12-23T18:37:14.969845+00:00")).toBe("2026-12-23 18:37 UTC");
    } finally {
      spy.mockRestore();
    }
  });

  it.each([null, undefined, "", "junk"])("is empty for %p", (bad) => {
    expect(nyStamp(bad as string | null | undefined)).toBe("");
  });
});
