import { api, API_BASE } from "../src/lib/api";

describe("API client", () => {
  beforeEach(() => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn();
  });

  const mockFetch = () => (global as unknown as { fetch: jest.Mock }).fetch;

  it("reads API_BASE from expo-constants extra", () => {
    expect(API_BASE).toBe("https://example-backend.test");
  });

  it("scan() hits /scan with the right query param", async () => {
    mockFetch().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([]),
    });
    await api.scan(25);
    const url = mockFetch().mock.calls[0][0] as string;
    expect(url).toBe("https://example-backend.test/scan?top=25");
  });

  it("analyzer() hits /analyzer/:symbol", async () => {
    mockFetch().mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({
          symbol: "NVDA",
          price: 201,
          change_pct: 1,
          trend: "bullish",
          verdict: "buy",
          grade: "B",
          composite_score: 72,
          scores: { trend: 80, momentum: 70, quality: 65, risk: 75 },
        }),
    });
    const r = await api.analyzer("NVDA");
    expect(mockFetch().mock.calls[0][0]).toBe(
      "https://example-backend.test/analyzer/NVDA",
    );
    expect(r.symbol).toBe("NVDA");
    expect(r.grade).toBe("B");
  });

  it("throws on non-2xx", async () => {
    mockFetch().mockResolvedValue({ ok: false, status: 500, json: () => ({}) });
    await expect(api.trends("FAIL")).rejects.toThrow(/500/);
  });

  it("seasonality error payload is passed through", async () => {
    mockFetch().mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({ symbol: "X", error: "insufficient history" }),
    });
    const r = await api.seasonality("X");
    expect(r.error).toBe("insufficient history");
    expect(r.months).toBeUndefined();
  });
});


describe("request errors and limits", () => {
  const { api, REQUEST_TIMEOUT_MS } = require("../src/lib/api");

  it("gives the server's reason for a refusal", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn().mockResolvedValue({
      ok: false, status: 404, json: () => Promise.resolve({ detail: "Trade not found." }),
    });
    await expect(api.closeTrade("t9", 10)).rejects.toThrow("Trade not found. (API error 404)");
  });

  it("falls back to the status when there is no reason", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn().mockResolvedValue({
      ok: false, status: 500, json: () => Promise.reject(new Error("not json")),
    });
    await expect(api.scan(5)).rejects.toThrow("API error 500: /scan");
  });

  it("reads the first message of a validation refusal", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn().mockResolvedValue({
      ok: false, status: 422, json: () => Promise.resolve({ detail: [{ msg: "Input should be greater than 0" }] }),
    });
    await expect(api.scan(5)).rejects.toThrow("Input should be greater than 0 (API error 422)");
  });

  it("names the field a validation refusal is about", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn().mockResolvedValue({
      ok: false, status: 422,
      json: () => Promise.resolve({ detail: [{ loc: ["query", "shares"], msg: "Input should be greater than 0" }] }),
    });
    await expect(api.scan(5)).rejects.toThrow("shares: Input should be greater than 0 (API error 422)");
  });

  it("says a change that was cut off may still have gone through", async () => {
    jest.useFakeTimers();
    try {
      (global as unknown as { fetch: jest.Mock }).fetch = jest.fn((_url: string, init: { signal?: AbortSignal }) =>
        new Promise((_resolve, reject) => {
          init.signal?.addEventListener("abort", () => reject(new Error("aborted")));
        }));
      const settled = expect(api.closeTrade("t1", 10)).rejects.toThrow(/may still have gone through/);
      jest.advanceTimersByTime(REQUEST_TIMEOUT_MS + 1);
      await settled;
    } finally {
      jest.useRealTimers();
    }
  });

  it("gives up on a server that never answers", async () => {
    jest.useFakeTimers();
    try {
      const fetchMock = jest.fn((_url: string, init: { signal?: AbortSignal }) =>
        new Promise((_resolve, reject) => {
          init.signal?.addEventListener("abort", () => reject(new Error("aborted")));
        }));
      (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
      const pending = api.scan(5);
      const settled = expect(pending).rejects.toThrow(/did not answer in 60 seconds/);
      // the request itself carries the signal, and it is not aborted before the limit
      const signal = fetchMock.mock.calls[0][1].signal as AbortSignal;
      expect(signal).toBeDefined();
      jest.advanceTimersByTime(REQUEST_TIMEOUT_MS - 1);
      expect(signal.aborted).toBe(false);
      jest.advanceTimersByTime(2);
      expect(signal.aborted).toBe(true);
      await settled;
    } finally {
      jest.useRealTimers();
    }
  });

  it("sends a symbol with a slash as one path segment", async () => {
    const fetchMock = jest.fn().mockResolvedValue({ ok: true, status: 200, json: () => Promise.resolve({}) });
    (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
    await api.analyzer("BTC/USD");
    await api.chart("BTC/USD", 30);
    const urls = fetchMock.mock.calls.map((c) => String(c[0]));
    expect(urls[0]).toContain("/analyzer/BTC%2FUSD");
    expect(urls[1]).toContain("/chart/BTC%2FUSD");
  });
});


describe("seasonality", () => {
  it("asks for the 20 years the sample buttons need (it asked for the default 10)", async () => {
    const { api } = require("../src/lib/api");
    const fetchMock = jest.fn().mockResolvedValue({ ok: true, status: 200, json: () => Promise.resolve({}) });
    (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
    await api.seasonality("NVDA");
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain("/instrument/NVDA/seasonality");
    expect(url).toContain("years=20");
  });
});
