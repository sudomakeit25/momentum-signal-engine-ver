// Checks the strip of prices at the top of every page, without a browser.
//   node price_strip.check.cjs <frontend dir> <rows.json>    (written by tests/test_web_price_strip.py with the server's own answer)
const fs = require("fs");
const assert = require("assert");
process.env.NEXT_PUBLIC_API_URL = "https://api.test";
const { fromFrontend, load, plain, src } = require("./load.cjs")(process.argv[2]);
const rows = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const { renderToStaticMarkup } = fromFrontend("react-dom/server");

let query, data, answer;
const asked = [];
global.fetch = (url) => { asked.push(url); return Promise.resolve(answer); };      // no request leaves
const { TickerBar } = load(src("components", "layout", "ticker-bar.tsx"), {
  "@tanstack/react-query": { useQuery: (given) => { query = given; return { data }; } },
  "./global-search": { GlobalSearch: () => null },
});
const draw = (shown) => { data = shown; return renderToStaticMarkup(React.createElement(TickerBar)); };
let n = 0;
const check = async (name, fn) => { try { await fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

(async () => {
  await check("it asks for its own prices once a minute, and for nothing else", async () => {
    assert.strictEqual(plain(draw(undefined)), "");
    answer = { ok: true, status: 200, json: () => Promise.resolve(rows) };
    assert.deepStrictEqual(await query.queryFn(), rows);
    assert.deepStrictEqual(asked, ["https://api.test/market/strip"]);
    assert.strictEqual(query.refetchInterval, 60000);
  });
  await check("all ten are drawn in the server's order, with the price and the change", () => {
    assert.strictEqual(plain(draw(rows)), "SPY $690.13 +0.5% QQQ $612.00 -1.3% AAPL $250.00 +0.0% MSFT $480.50 +0.1% NVDA $188.22 -0.0% "
      + "TSLA $455.00 +12.0% AMZN $232.10 +0.3% META $660.00 -0.4% BTC/USD $88123.46 +2.1% ETH/USD $2950.00 -3.0%");
  });
  await check("a rise is green and a fall is red", () => {
    const colors = [...draw(rows).matchAll(/text-(emerald|red)-400/g)].map((m) => m[1]);
    assert.deepStrictEqual(colors, rows.map((r) => (r.change_pct >= 0 ? "emerald" : "red")));
    assert.ok(colors.includes("red") && colors.includes("emerald"));
  });
  await check("a server without prices is a failed request: the strip keeps those it has", async () => {
    answer = { ok: false, status: 503, statusText: "", headers: new Map(), json: () => Promise.resolve({ detail: "No prices just now" }), text: () => Promise.resolve("") };
    await assert.rejects(query.queryFn());
  });
  console.log(`${n} checks passed`);
})().catch((e) => { console.error(e); process.exit(1); });
