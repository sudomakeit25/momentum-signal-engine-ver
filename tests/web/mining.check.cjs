// Checks the web's Mining Earnings page without a browser. The chart library is stood in for: what it is given is checked, not what it draws.
// So is React's useState in the page: what is typed can be set, and which box sets what can be seen.
//   node mining.check.cjs <frontend dir> <answer.json>    (written by tests/test_web_mining.py)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, entries, src } = require("./load.cjs")(process.argv[2]);
const answer = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const { renderToStaticMarkup } = fromFrontend("react-dom/server");
const lib = load(src("lib", "mining.ts"));

const drawn = [];
const page = { result: null, typed: [], states: 0, set: [], made: [], askedAgain: [] };
const jsx = fromFrontend("react/jsx-runtime");
const noted = (make) => (type, props, key) => { page.made.push({ type, props }); return make(type, props, key); };
const Page = load(src("app", "mining", "page.tsx"), {
  react: { ...React, useState: (first) => { const i = page.states++; return [page.typed[i] ?? first, (v) => page.set.push([i, v])]; } },
  "react/jsx-runtime": { ...jsx, jsx: noted(jsx.jsx), jsxs: noted(jsx.jsxs) },
  "@/hooks/use-mining-earnings": { useMiningEarnings: () => page.result },
  "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: (what) => page.askedAgain.push(what) }) },
  "@/components/market/hash-price-chart": { HashPriceChart: ({ series }) => { drawn.push(series); return null; } },
}).default;
const draw = (result, typed = []) => {
  Object.assign(page, { result, typed, states: 0, set: [], made: [], askedAgain: [] });
  return renderToStaticMarkup(React.createElement(Page));
};
const whole = (extra, typed) => draw({ data: { ...answer, ...extra } }, typed);
const made = (type) => page.made.filter((m) => m.type === type).map((m) => m.props);
const hook = load(src("hooks", "use-mining-earnings.ts"), { "@tanstack/react-query": { useQuery: (o) => o }, "@/lib/api": { apiFetch: (a) => a } }).useMiningEarnings();
const tiles = (html) => [...html.matchAll(/data-part="tile">(.*?)<\/div>/gs)].map((m) => plain(m[1]));
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("the tiles say what the server sent", () => {
  const h = answer.hash_price;
  assert.deepStrictEqual(tiles(whole()), [
    `One PH/s earns a day $${h.usd.toFixed(2)} ${h.month_pct.toFixed(1)}% from $${h.month_ago.toFixed(2)} on Nov 26`,
    `Against the last 40 days ${h.days_lower_pct}% of days were lower Lowest $${h.low.toFixed(2)} on Dec 26, highest $${h.high.toFixed(2)} on Nov 17`,
    "Next difficulty change, estimated -6.6% About Dec 27, 7 AM New York time, 127 blocks away. The same work would then earn 7.0% more.",
    "Bitcoin $50,000 Each block pays 3.125 new coins; fees are 0.8% of what miners get"]);
});
check("a year is called one, and less than a year by its days", () => {
  const days = (n) => Array.from({ length: n }, (_, i) => [new Date(Date.UTC(2025, 11, 27) + i * 86400000).toISOString().slice(0, 10), 40]);
  const said = (n) => { const html = whole({ series: days(n) }); return [tiles(html)[1].split(` ${answer.hash_price.days_lower_pct}%`)[0], /What one PH\/s earned a day over ([^,]*),/.exec(plain(html))[1]]; };
  assert.deepStrictEqual([365, 350, 349, 6, 1].map((n) => said(n)[1]), ["the last year", "the last year", "the last 349 days", "the last 6 days", "the last day"]);
  assert.deepStrictEqual([said(365)[0], said(6)[0]], ["Against the last year", "Against the last 6 days"]);
});
check("a rise in difficulty, the last block, and an estimate early in the period", () => {
  const next = (extra) => tiles(whole({ difficulty: { ...answer.difficulty, ...extra } }))[2];
  assert.ok(next({ earnings_pct: -5.2, blocks_left: 1 }).endsWith("New York time, 1 block away. The same work would then earn 5.2% less."));
  assert.ok(next({ earnings_pct: 0 }).endsWith("would then earn as much as now."));
  assert.ok(next({ early: true }).endsWith(" 7.0% more. It is early in the period: an estimate this soon is often off by 4 points."));
});
check("it says it is not a signal", () => {
  assert.ok(plain(whole()).includes("It is not a signal: over 688 sessions since April 2024 neither these earnings nor the difficulty changes said where CLSK"));
});
check("the chart gets the whole series, and the table each month's first day", () => {
  drawn.length = 0;
  const html = whole();
  assert.deepStrictEqual(drawn, [answer.series.map(([day, usd]) => ({ day, usd }))]);
  assert.ok(plain(html).includes("in dollars Each point is the last reading of a day, by UTC time."));
  assert.ok(plain(html).endsWith("Difficulty, fees and prices from mempool.space."));
  assert.deepStrictEqual([...html.matchAll(/<tr data-part="month">(.*?)<\/tr>/gs)].map((m) => plain(m[1])),
    [`Dec 1 $${Object.fromEntries(answer.series)["2026-12-01"].toFixed(2)}`]);
});
check("the chart library is given the days, their dollars and a scale around them", () => {
  const given = {};
  const part = (name) => [name, ({ children, ...props }) => { given[name] = props; return React.createElement(React.Fragment, null, children); }];
  const names = ["CartesianGrid", "Line", "LineChart", "ReferenceDot", "ResponsiveContainer", "Tooltip", "XAxis", "YAxis"];
  const { HashPriceChart } = load(src("components", "market", "hash-price-chart.tsx"), { recharts: Object.fromEntries(names.map(part)) });
  const series = lib.points(answer.series);
  renderToStaticMarkup(React.createElement(HashPriceChart, { series }));
  assert.deepStrictEqual([given.LineChart.data, given.Line.dataKey, given.XAxis.dataKey, given.YAxis.domain], [series, "usd", "day", ["auto", "auto"]]);
  assert.ok(Object.prototype.hasOwnProperty.call(series[0], given.Line.dataKey) && Object.prototype.hasOwnProperty.call(series[0], given.XAxis.dataKey));
  assert.deepStrictEqual([given.XAxis.ticks, given.XAxis.ticks.map(given.XAxis.tickFormatter)], [["2026-12-01"], ["Dec"]]);
  assert.strictEqual(given.YAxis.tickFormatter(18.52), "$19");
  assert.deepStrictEqual([given.Tooltip.labelFormatter("2026-12-05"), given.Tooltip.formatter(23.094)], ["Dec 5", ["$23.09", "a PH/s earns a day"]]);
  const last = series[series.length - 1];
  assert.deepStrictEqual([given.ReferenceDot.x, given.ReferenceDot.y], [last.day, last.usd]);
  renderToStaticMarkup(React.createElement(HashPriceChart, { series: [] }));
});
check("the difficulty changes, newest first", () => {
  assert.deepStrictEqual([...whole().matchAll(/<tr[^>]*data-part="change">(.*?)<\/tr>/gs)].map((m) => plain(m[1])), ["Dec 12 -10.00%", "Nov 28 +20.00%"]);
});
check("the fleet starts from the company's report and shows no power cost before a price is given", () => {
  const html = plain(whole());
  const coins = (answer.hash_price.coins * 36000).toFixed(1);
  assert.ok(html.includes(` 36 EH/s earns ${coins} bitcoin a day, `) && html.includes("Power eats all of it at $0.0") && !html.includes("Power costs"));
  assert.ok(html.includes("CleanSpark's average fleet and its machines' best efficiency in September 2026"));
  assert.deepStrictEqual(made("input").map((p) => [p.value, p.type, p.inputMode, p["aria-invalid"]]),
    [["36", "text", "decimal", false], ["16.07", "text", "decimal", false], ["", "text", "decimal", false]]);
});
check("what is typed into the three boxes is what the fleet's day is worked out from", () => {
  const { usd, coins } = answer.hash_price;
  const html = plain(whole({}, ["1,250.5", "20", "0,05"]));
  const power = 1250500 * 480 * 0.05;
  const dollars = (v) => `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
  assert.ok(html.includes(` 1250.5 EH/s earns ${(1250500 * coins).toFixed(1)} bitcoin a day, ${dollars(1250500 * usd)}. Power eats all of it at $${(usd / 480).toFixed(3)} per kWh. ` +
    `Power costs ${dollars(power)} a day, which leaves ${dollars(1250500 * usd - power)} before every other cost.`), html);
  made("input").forEach((p, i) => p.onChange({ target: { value: `typed ${i}` } }));
  assert.deepStrictEqual(page.set, [[0, "typed 0"], [1, "typed 1"], [2, "typed 2"]]);
});
check("a box that cannot be read says so and is not used", () => {
  const html = plain(whole({}, ["abc", "1.250,5", "50"]));
  assert.ok(html.includes("Fleet, EH/s Not a number that can be read Efficiency, joules per TH Not a number that can be read Power price, $ per kWh At most 10 Enter the fleet's size."), html);
  assert.deepStrictEqual(made("input").map((p) => p["aria-invalid"]), [true, true, true]);
  const some = plain(whole({}, ["1", "", "0.05"]));
  const dear = plain(whole({}, ["36", "16.07", "12"]));                       // over the box's own limit: nor is it used
  assert.ok(dear.includes("At most 10") && dear.includes("Power eats") && !dear.includes("Power costs"));
  const slow = plain(whole({}, ["36", "1200", "0.05"]));
  assert.ok(slow.includes("At most 1,000") && !slow.includes("Power eats") && !slow.includes("Power costs"));
  assert.ok(some.includes("1 EH/s earns") && !some.includes("Power eats") && !some.includes("Power costs") && !some.includes("At most") && !some.includes("Not a number"));
});
check("a fleet's day", () => {
  const d = lib.fleetDay(20, 0.0005, 38.3, 16, 0.05);
  assert.ok(Math.abs(d.revenue - 766000) < 1e-6 && Math.abs(d.coins - 19.15) < 1e-9);
  assert.ok(Math.abs(d.power - 38300 * 384 * 0.05) < 1e-6 && Math.abs(d.margin - (766000 - 735360)) < 1e-6);
  assert.ok(Math.abs(d.breakEven - 20 / 384) < 1e-12);
  assert.strictEqual(lib.fleetDay(20, 0.0005, 38.3, 16, d.breakEven).margin.toFixed(4), "0.0000");
  assert.ok(lib.fleetDay(20, 0.0005, 1, 16, 0.06).margin < 0);
  assert.deepStrictEqual([lib.fleetDay(20, 0.0005, 1, null, 0.05).breakEven, lib.fleetDay(20, 0.0005, 1, 16, null).margin], [null, null]);
});
check("what is typed", () => {
  const read = (text) => lib.typed(text, 10000);
  assert.deepStrictEqual(["38.3", " 5 ", ".5", "5.", "38,3", "16,07", "0,05", "0,050", ",5", "38,", "1,250", "1,250.5", "10,000"].map(read),
    [38.3, 5, 0.5, 5, 38.3, 16.07, 0.05, 0.05, 0.5, 38, 1250, 1250.5, 10000]);
  assert.deepStrictEqual(["", " ", "0", "0.0", "-1", "abc", "1e3", "0x10", "1.250,5", "12,34,567", "1,2,3", "5 5", ".", "10,001", "1".repeat(400)].map(read), Array(15).fill(null));
  assert.deepStrictEqual(["", " ", "0", "0.", "0,0", ".", "38.3", "38,"].map((t) => lib.refused(t, 10000)), Array(8).fill(null));    // empty, or a number begun
  assert.deepStrictEqual(["-1", "abc", "10001", "1".repeat(400)].map((t) => lib.refused(t, 10000)),
    ["Not a number that can be read", "Not a number that can be read", "At most 10,000", "At most 10,000"]);
  assert.deepStrictEqual(lib.MOST, { eh: 10000, joules: 1000, perKwh: 10 });
});
check("numbers and days as text", () => {
  assert.deepStrictEqual([lib.usd(-1234.5, 0), lib.usd(0.0593, 3), lib.pct(-0.04), lib.pct(7), lib.pct(-6.56)], ["-$1,235", "$0.059", "0.0%", "+7.0%", "-6.6%"]);
  assert.deepStrictEqual([lib.dayName("2026-12-05"), lib.dayName("soon"), lib.newYork(NaN)], ["Dec 5", "", ""]);
  assert.strictEqual(lib.newYork(Date.parse("2026-12-27T03:30:00Z") / 1000), "Dec 26");
  assert.deepStrictEqual([7, -5.24, 0.04, -0.04].map(lib.earns), ["7.0% more", "5.2% less", "as much as now", "as much as now"]);
});
check("an old reading says so, and one that failed is not shown as numbers", () => {
  assert.ok(plain(whole({ stale: true })).includes("There is no newer reading yet. These figures are from Dec 26, 7 AM, New York time."));
  assert.ok(!whole().includes('data-part="stale"'));
  for (const result of [{ isError: true }, { data: { ok: false, note: "x" } }, { data: { ok: true } }, { data: {} }]) {
    const html = draw(result);
    assert.ok(plain(html).includes("could not be read just now") && tiles(html).length === 0);
    made("button")[0].onClick();
    assert.deepStrictEqual(page.askedAgain, [{ queryKey: hook.queryKey }]);
  }
  const waiting = draw({ isLoading: true });
  assert.ok(tiles(waiting).length === 0 && !plain(waiting).includes("could not be read"));
});
check("a refresh that failed keeps the figures the page has, and says so", () => {
  const html = draw({ data: answer, isError: true });
  assert.ok(tiles(html).length === 4 && plain(html).includes("There is no newer reading yet. These figures are from Dec 26, 7 AM, New York time."));
  assert.ok(html.includes('data-part="fleet"') && !plain(html).includes("could not be read just now"));
});
check("no figure from a month ago, and a spoiled series", () => {
  assert.ok(plain(whole({ hash_price: { ...answer.hash_price, month_ago: null, month_pct: null, month_on: null } })).includes("No figure from a month ago"));
  drawn.length = 0;
  whole({ series: [["2026-12-01", 5], null, ["x"], ["2026-12-02", null]] });
  assert.deepStrictEqual(drawn, [[{ day: "2026-12-01", usd: 5 }]]);
  whole({ series: null, difficulty: { ...answer.difficulty, changes: null }, fleet: undefined });
});
check("the hook, the menu and the search", () => {
  const again = [undefined, { ok: false }, { ok: true, stale: true }, { ok: true }, { ok: true, stale: false }].map((data) => hook.refetchInterval({ state: { data } }));
  assert.deepStrictEqual([hook.queryFn(), hook.queryKey, again, hook.staleTime], ["/mining-earnings", ["mining-earnings"], [60000, 60000, 60000, 600000, 600000], 300000]);
  assert.strictEqual(hook.refetchInterval({ state: { data: { ok: true }, status: "error" } }), 60000);
  assert.deepStrictEqual(entries("components/layout/sidebar.tsx", "/mining"), ['{ href: "/mining", label: "Mining Earnings", icon: Pickaxe },']);
  assert.deepStrictEqual(entries("components/layout/command-palette.tsx", "/mining"), ['{ href: "/mining", label: "Mining Earnings" },']);
});
console.log(`${n} checks passed`);
