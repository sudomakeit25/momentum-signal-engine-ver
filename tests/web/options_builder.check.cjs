// Checks the web's Options Builder without a browser, drawn from the server's own answers.
// React's useState in the page is stood in for: what is typed can be set, and which box sets what can be seen.
//   node options_builder.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_options_builder.py)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const { renderToStaticMarkup } = fromFrontend("react-dom/server");

const given = {};
const part = (name) => [name, ({ children, ...props }) => { (given[name] = given[name] || []).push(props); return React.createElement(React.Fragment, null, children); }];
const chart = load(src("components", "market", "payoff-chart.tsx"), {
  recharts: Object.fromEntries(["Area", "AreaChart", "CartesianGrid", "ReferenceLine", "ResponsiveContainer", "Tooltip", "XAxis", "YAxis"].map(part)),
});
const calls = [];
const hooks = load(src("hooks", "use-trading.ts"), { "@tanstack/react-query": { useQuery: (o) => o }, "@/lib/api": { apiFetch: (...a) => calls.push(a) } });
const page = { result: {}, typed: [], states: 0, set: [], asked: [], made: [] };
const jsx = fromFrontend("react/jsx-runtime");
const noted = (make) => (type, props, key) => { page.made.push(props); return make(type, props, key); };
const Page = load(src("app", "options-builder", "page.tsx"), {
  react: { ...React, useState: (first) => { const i = page.states++; return [page.typed[i] ?? first, (v) => page.set.push([i, v])]; } },
  "react/jsx-runtime": { ...jsx, jsx: noted(jsx.jsx), jsxs: noted(jsx.jsxs) },
  "@/components/market/payoff-chart": chart,
  "@/hooks/use-trading": { ...hooks, useOptionsStrategies: () => ({ data: answers.strategies }), useOptionsStrategy: (...a) => { page.asked.push(a); return page.result; } },
}).default;
const draw = (result = {}, typed = []) => {
  Object.assign(page, { result, typed, states: 0, set: [], asked: [], made: [] });
  Object.keys(given).forEach((name) => delete given[name]);
  return renderToStaticMarkup(React.createElement(Page));
};
const TYPED = ["680.84", "45", "24", "iron_condor"];
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("a condor: what it takes in, its limits, where it breaks even, and its four options", () => {
  const text = plain(draw({ data: answers.iron_condor }, TYPED));
  assert.ok(text.includes("$1,727 Max Profit -$5,273 Max Loss $1,727 Premium you receive $627.73, $732.27 Breakeven"), text);
  assert.ok(text.includes("PUT BUY $580.00 $0.58 PUT SELL $645.00 $8.79 CALL SELL $715.00 $10.22 CALL BUY $785.00 $1.16"), text);
  assert.ok(text.includes("(bet on low volatility). For one contract (100 shares), at expiration. $1,727"), text);
});
check("shares held beside the options: from which price they count", () => {
  assert.ok(plain(draw({ data: answers.covered_call }, TYPED)).includes("at expiration. Your shares are counted as bought at the stock price above."));
  assert.ok(plain(draw({ data: answers.cheap }, TYPED)).includes("CALL SELL $0.625 "), plain(draw({ data: answers.cheap }, TYPED)));
});
check("a call that is bought: no limit upward, and a premium that is paid", () => {
  const text = plain(draw({ data: answers.long_call }, TYPED));
  assert.ok(text.includes("No limit Max Profit -$2,329 Max Loss $2,329 Premium you pay $703.29 Breakeven"), text);
  assert.ok(plain(draw({ data: { ...answers.long_call, max_loss: null, breakevens: [] } }, TYPED)).includes("No limit Max Loss $2,329 Premium you pay none Breakeven"));
});
check("the drawing: profit above the zero line, loss below it, joined where it breaks even", () => {
  const { pnl_data, breakevens } = answers.iron_condor;
  draw({ data: answers.iron_condor }, TYPED);
  const { data } = given.AreaChart[0];
  assert.deepStrictEqual(data.map(({ price, pnl }) => ({ price, pnl })), pnl_data);
  assert.deepStrictEqual(given.Area.map((a) => [a.dataKey, a.stroke, a.fill, a.baseValue, a.type]), [["profit", "#34d399", "#34d399", 0, "linear"], ["loss", "#f87171", "#f87171", 0, "linear"]]);
  const [frame] = given.ResponsiveContainer;                                     // the one before had the height of a box that had none: nothing was to be seen
  assert.ok(frame.width === "100%" && frame.height >= 200 && frame.height <= 400);
  assert.deepStrictEqual(data.filter((d) => (d.profit ?? 0) < 0 || (d.loss ?? 0) > 0 || (d.profit ?? d.loss) !== d.pnl), []);
  assert.deepStrictEqual(data.filter((d) => d.profit !== null && d.loss !== null).map((d) => d.price.toFixed(2)), breakevens.map((b) => b.toFixed(2)));
  assert.deepStrictEqual(given.ReferenceLine.map((l) => [l.x, l.y, l.label?.value]), [[undefined, 0, undefined], [680.84, undefined, "price now"]]);
});
check("its scale: the strikes in dollars, on an axis that runs from the first price to the last", () => {
  draw({ data: answers.iron_condor }, TYPED);
  const [x] = given.XAxis, [y] = given.YAxis, [tip] = given.Tooltip, prices = answers.iron_condor.pnl_data.map((d) => d.price);
  assert.deepStrictEqual([x.type, x.dataKey, x.domain, x.reversed, y.reversed, y.domain], ["number", "price", [prices[0], prices[prices.length - 1]], undefined, undefined, undefined]);
  assert.deepStrictEqual(x.ticks.map(x.tickFormatter), ["$464", "$580", "$645", "$715", "$785", "$942"]);
  assert.deepStrictEqual([y.tickFormatter(-4000), tip.labelFormatter(645), tip.formatter(-5273, "loss")], ["-$4,000", "Stock at $645", ["-$5,273", "loss"]]);
  draw({ data: { ...answers.long_call, pnl_data: [] } }, TYPED);
  assert.strictEqual(given.AreaChart, undefined);
});
check("it says that the premiums are estimates, only where there are some", () => {
  const html = draw({ data: answers.long_call }, TYPED);
  assert.ok(plain(html).includes("The premiums are estimates for 45 days and a volatility of 24% a year, not quotes. They leave out") && html.includes("Estimated premium"), plain(html));
  assert.ok(plain(draw({ data: { ...answers.long_call, days: 1, volatility: 99.5 } }, TYPED)).includes("estimates for 1 day and a volatility of 99.5% a year"));
  assert.ok(!/estimates|Max Profit/.test(plain(draw())) && plain(draw()).includes("Enter a stock price and select a strategy"));
});
check("a button for each strategy, which asks for that one, and none before a price is there", () => {
  draw({}, ["100"]);
  const buttons = page.made.filter((p) => p.onClick && p.variant);
  buttons.forEach((b) => b.onClick());
  assert.deepStrictEqual([buttons.map((b) => b.children), page.set], [answers.strategies.map((s) => s.name), answers.strategies.map((s) => [3, s.key])]);
  assert.ok(answers.strategies.length === 9 && buttons.every((b) => !b.disabled && b.variant === "outline"));
  draw({}, TYPED);
  assert.deepStrictEqual(page.made.filter((p) => p.variant === "default").map((b) => b.children), ["Iron Condor"]);
  draw();
  assert.ok(page.made.filter((p) => p.onClick && p.variant).every((b) => b.disabled));
});
check("price, days and volatility are asked for, each by its own box, with 45 days and 40% to begin with", () => {
  draw();
  assert.deepStrictEqual(page.asked, [["", 0, 45, 40]]);
  draw({}, ["5.26", "30", "95", "iron_condor"]);
  assert.deepStrictEqual(page.asked, [["iron_condor", 5.26, 30, 95]]);
  const box = (label) => page.made.find((p) => p["aria-label"] === label && p.onChange);
  ["Stock Price", "Days to expiration", "Volatility, % a year"].forEach((label, i) => box(label).onChange({ target: { value: `v${i}` } }));
  assert.deepStrictEqual([page.set, ["Stock Price", "Days to expiration", "Volatility, % a year"].map((label) => box(label).value)], [[[0, "v0"], [1, "v1"], [2, "v2"]], ["5.26", "30", "95"]]);
});
const alerts = (html) => [...html.matchAll(/role="alert"[^>]*>(.*?)<\/p>/gs)].map((m) => plain(m[1]));
check("an answer that did not come is said, with a button that asks again; not while it is on its way, and not over one that is there", () => {
  const failed = (r) => plain(draw(r, TYPED)).includes("The server could not work this out. Try Again");
  assert.deepStrictEqual([{ isError: true }, { isLoading: true }, { data: answers.long_call }, { data: answers.long_call, isError: true }].map(failed), [true, false, false, false]);
  const { days, ...old } = answers.long_call;                                    // from a server that is not up to date yet
  assert.deepStrictEqual([days, failed({ data: old }), /Max Profit|estimates/.test(plain(draw({ data: old }, TYPED)))], [45, true, false]);
  let again = 0;
  draw({ isError: true, refetch: () => { again += 1; } }, TYPED);
  page.made.filter((p) => p.onRetry).forEach((p) => p.onRetry());
  assert.strictEqual(again, 1);
});
check("numbers the server refuses are named at once, and just those", () => {
  const said = ["Use a stock price from $0.01 to $10,000,000, from 1 to 1,100 whole days, and a volatility from 1 to 500."];
  assert.ok(answers.taken.some((t) => t[3]) && answers.taken.some((t) => !t[3]));
  for (const [price, days, volatility, taken] of answers.taken)
    assert.deepStrictEqual([hooks.optionsInputsFit(price, days, volatility), alerts(draw({}, [String(price), String(days), String(volatility), "long_call"]))], [taken, taken ? [] : said], [price, days, volatility].join());
  assert.deepStrictEqual([["", "45", "40"], ["100", "", "40"], ["100", "45", ""], ["-5", "45", "40"]].map((typed) => alerts(draw({}, [...typed, "long_call"]))), [said, said, said, said]);
  assert.deepStrictEqual(alerts(draw()), []);
});
check("the server is asked with all three, and only when it would take them", () => {
  const { useOptionsStrategy } = hooks;
  const q = useOptionsStrategy("straddle", 100, 30, 24);
  q.queryFn();
  assert.deepStrictEqual([calls, q.enabled], [[["/options/strategy/straddle", { stock_price: 100, days: 30, volatility: 24 }]], true]);
  assert.strictEqual(new Set([[100, 30, 24], [101, 30, 24], [100, 31, 24], [100, 30, 25]].map((a) => JSON.stringify(useOptionsStrategy("straddle", ...a).queryKey))).size, 4);
  assert.deepStrictEqual([["", 100, 30, 24], ["straddle", 0, 30, 24], ["straddle", 100, 0, 24], ["straddle", 100, 30, 0], ["straddle", NaN, 30, 24], ["straddle", 100, 30, 501]].map((a) => useOptionsStrategy(...a).enabled), Array(6).fill(false));
});
console.log(`${n} checks passed`);
