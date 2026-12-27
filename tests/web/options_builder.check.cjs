// Checks the web's Options Builder without a browser, drawn from the server's own answers. React's useState in the page is stood in
// for by one that keeps what is set, so that the page can be used as a person does: type into a box, press a button, look again.
//   node options_builder.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_options_builder.py)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, noting, plain, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");

const notes = noting(["Area", "AreaChart", "CartesianGrid", "Line", "LineChart", "ReferenceLine", "ResponsiveContainer", "Tooltip", "XAxis", "YAxis"]);
const { given, made, texts, box, unseen } = notes;
const shown = { recharts: notes.library, "react/jsx-runtime": notes.runtime };
const chart = load(src("components", "market", "payoff-chart.tsx"), shown);
const lines = load(src("components", "market", "outcome-lines.tsx"), { ...shown, "@/components/market/payoff-chart": chart });
const market = (name) => load(src("components", "market", `${name}.tsx`), { ...shown, "@/components/market/payoff-chart": chart, "@/components/market/outcome-lines": lines });
const calls = [];
const hooks = load(src("hooks", "use-trading.ts"), { "@tanstack/react-query": { useQuery: (o) => o }, "@/lib/api": { apiFetch: (...a) => calls.push(a) } });
const page = { result: {}, kept: [], next: 0, asked: [], html: "" };
const useState = (first) => {
  const i = page.next++;
  if (i === page.kept.length) page.kept.push(first);
  return [page.kept[i], (v) => { page.kept[i] = v; }];
};
const Page = load(src("app", "options-builder", "page.tsx"), {
  react: { ...React, useState },
  "react/jsx-runtime": notes.runtime,
  "@/components/market/payoff-chart": chart,
  "@/components/market/condor-or-strangle": market("condor-or-strangle"),
  "@/components/market/defend-condor": market("defend-condor"),
  "@/hooks/use-trading": { ...hooks, useOptionsStrategies: () => ({ data: answers.strategies }), useOptionsStrategy: (...a) => { page.asked.push(a); return page.result; } },
}).default;
const look = () => { page.next = 0; page.asked = []; page.html = notes.draw(React.createElement(Page)); return page.html; };
const buttons = () => made.filter((p) => p.onClick && p.variant);
const press = (name) => {
  const [button, ...more] = buttons().filter((b) => b.children === name);
  assert.ok(button && more.length === 0 && !button.disabled, `${name} cannot be pressed`);
  button.onClick();
  return look();
};
const type = (label, value) => { box(label).onChange({ target: { value } }); return look(); };
const answer = (result) => { page.result = result; return look(); };
const MODES = ["Build a strategy", "Defend an iron condor"], ABOVE = ["Stock Price", "Days to expiration", "Volatility, % a year"];
const CONDOR = ["Bought put", "Sold put", "Sold call", "Bought call", "Premium, a share"];
const typed = (labels) => labels.map((label) => box(label).value);
/** The page after a visit from the start: the numbers above typed as far as given, and the strategy with this key chosen. */
const draw = (result = {}, [price, days, volatility, key] = []) => {
  Object.assign(page, { result: {}, kept: [] });
  look();
  if (key) { type(ABOVE[0], "100"); press(answers.strategies.find((s) => s.key === key).name); }
  [price, days, volatility].forEach((v, i) => v !== undefined && type(ABOVE[i], v));
  return answer(result);
};
/** The same for a condor that was sold. */
const defend = (above = [], condor = []) => {
  draw();
  press(MODES[1]);
  above.forEach((v, i) => type(ABOVE[i], v));
  condor.forEach((v, i) => type(CONDOR[i], v));
  return page.html;
};
const TYPED = ["680.84", "45", "24", "iron_condor"], QQQ = ["580", "645", "715", "785", "17.27"];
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
check("nothing on the page is hidden, or in a color that cannot be read on the dark ground", () => {
  const drawings = [() => draw(), () => draw({ data: answers.iron_condor }, TYPED), () => draw({ data: answers.long_call }, TYPED), () => draw({}, ["0", "45", "40", "straddle"]), () => defend(["708", "20", "24"], QQQ)];
  assert.deepStrictEqual(drawings.map((f) => { f(); return [unseen(), made.length >= 30]; }), Array(5).fill([[], true]));
});
check("the drawing: profit above the zero line, loss below it, joined where it breaks even", () => {
  const { pnl_data, breakevens } = answers.iron_condor;
  draw({ data: answers.iron_condor }, TYPED);
  const { data } = given.AreaChart[0];
  assert.deepStrictEqual(data.map(({ price, pnl }) => ({ price, pnl })), pnl_data);
  assert.deepStrictEqual(given.Area.map((a) => [a.dataKey, a.stroke, a.fill, a.baseValue, a.type]), [["profit", "#34d399", "#34d399", 0, "linear"], ["loss", "#f87171", "#f87171", 0, "linear"]]);
  const [frame] = given.ResponsiveContainer;                                     // the first; the one before had the height of a box that had none: nothing was to be seen
  assert.ok(frame.width === "100%" && frame.height >= 200 && frame.height <= 400);
  assert.deepStrictEqual(data.filter((d) => (d.profit ?? 0) < 0 || (d.loss ?? 0) > 0 || (d.profit ?? d.loss) !== d.pnl), []);
  assert.deepStrictEqual(data.filter((d) => d.profit !== null && d.loss !== null).map((d) => d.price.toFixed(2)), breakevens.map((b) => b.toFixed(2)));
  assert.deepStrictEqual(given.ReferenceLine.slice(0, 2).map((l) => [l.x, l.y, l.label?.value]), [[undefined, 0, undefined], [680.84, undefined, "price now"]]);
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
  const names = answers.strategies.map((s) => s.name), chosen = () => buttons().filter((b) => b.variant === "default").map((b) => b.children);
  draw();
  assert.deepStrictEqual(buttons().map((b) => [b.children, !!b.disabled]), [...MODES.map((name) => [name, false]), ...names.map((name) => [name, true])]);
  type(ABOVE[0], "100");
  assert.ok(names.length === 9 && buttons().every((b) => !b.disabled) && page.asked[0][0] === "");
  for (const { name, key } of answers.strategies) {
    press(name);
    assert.deepStrictEqual([page.asked, chosen()], [[[key, 100, 45, 40]], [MODES[0], name]]);
  }
});
check("two ways to use the page, each with its own numbers; defending starts with none, and asks the server for nothing", () => {
  const modes = () => buttons().filter((b) => MODES.includes(b.children)).map((b) => [b.variant, b["aria-pressed"]]);
  draw({ data: answers.iron_condor }, TYPED);
  assert.deepStrictEqual([modes(), page.asked], [[["default", true], ["outline", false]], [["iron_condor", 680.84, 45, 24]]]);
  page.result = {};
  const text = plain(press(MODES[1]));
  assert.deepStrictEqual([modes(), page.asked.map((a) => a[0]), typed([...ABOVE, ...CONDOR])], [[["outline", false], ["default", true]], [""], Array(8).fill("")]);
  assert.deepStrictEqual(ABOVE.map((label) => box(label).placeholder), ["e.g. 150", "e.g. 45", "e.g. 40"]);      // no number that could be taken for one that counts
  assert.ok(!/Enter a stock price and select|Long Call/.test(text), text);
  ["708", "20", "25"].forEach((v, i) => type(ABOVE[i], v));
  press(MODES[0]);
  assert.deepStrictEqual([typed(ABOVE), page.asked], [["680.84", "45", "24"], [["iron_condor", 680.84, 45, 24]]]);
  press(MODES[1]);
  assert.deepStrictEqual(typed(ABOVE), ["708", "20", "25"]);
  assert.ok(plain(draw()).includes("Enter a stock price and select a strategy to see P&L analysis."));
});
check("a condor that was sold: nothing is worked out before all of it is typed, and what is missing is asked for", () => {
  const CONDOR_FIRST = "Type its four strikes and the premium you received for it.", ALSO = "Above, type the stock's price now, the days that are left and the volatility.";
  const asks = () => { const text = plain(page.html); return [text.includes(CONDOR_FIRST), text.includes(ALSO), texts("way").length]; };
  defend([], QQQ);
  assert.deepStrictEqual(asks(), [false, true, 0]);
  type(ABOVE[0], "708"); type(ABOVE[1], "20");
  assert.deepStrictEqual(asks(), [false, true, 0]);
  type(ABOVE[2], "24");
  assert.deepStrictEqual(asks(), [false, false, 4]);
  type(CONDOR[1], "");
  assert.deepStrictEqual(asks(), [true, false, 0]);
  const text = plain(defend(["708", "20", "24"], QQQ));
  assert.ok(text.includes("The stock is 1.0% below the sold call ($715), the nearer of the two.") && text.includes("Now you pay $1,291 Result $436"), text);
  assert.ok(!/Max Profit|Compared with a strangle|Enter a stock price/.test(text), text);
});
check("what is typed is kept: a broker's price, a new strike, a later day; and a price of the stock counts to the cent", () => {
  const BACK = "To buy back both calls, a share", figures = (i) => texts("way")[i].split(" share ").pop();
  defend(["708", "20", "24"], QQQ);
  type(BACK, "12"); type("To buy back both puts, a share", "0.8"); type("New sold strike", "680"); type("The 680/615 puts together bring, a share", "4.5"); type("Days to the new expiration", "60");
  assert.deepStrictEqual(typed([BACK, "New sold strike", "Days to the new expiration", ...ABOVE, ...CONDOR]), ["12", "680", "60", "708", "20", "24", ...QQQ]);
  assert.ok(texts("way")[3].endsWith("Now you pay $1,280 Result $447"), texts("way")[3]);
  assert.ok(figures(1).startsWith("Now you receive $370 Most you can make $2,097 Most you can lose -$4,903 Breaks even at $659.03, $735.97"), figures(1));
  type(ABOVE[0], "707.6");
  assert.deepStrictEqual([box(BACK).value, box(BACK).placeholder], ["", "11.98"]);
  type(ABOVE[0], "708");
  assert.deepStrictEqual([box(BACK).value, box(BACK).placeholder], ["12", "12.15"]);
});
check("an example for all of it, and a button that takes all of it away", () => {
  defend(["100"]);
  press("Show an example");
  assert.deepStrictEqual([typed([...ABOVE, ...CONDOR]), texts("way").length], [["708", "20", "24", ...QQQ], 4]);
  press("Clear");
  assert.deepStrictEqual([typed([...ABOVE, ...CONDOR]), texts("way").length, buttons().map((b) => b.children)], [Array(8).fill(""), 0, [...MODES, "Show an example"]]);
});
check("the condor that is shown can be taken along to defend it, with its day; its premium stays an estimate, for just these strikes", () => {
  for (const [data, strikes, premium] of [[answers.iron_condor, QQQ.slice(0, 4), "17.27"], [answers.cheap_condor, ["4.5", "5", "5.5", "6"], "0.37"]]) {
    draw({ data }, ["100", "10", "50", "iron_condor"]);                            // the day that the answer is for counts, not one typed since
    press("Defend this condor");
    const above = [data.stock_price, data.days, data.volatility].map(String);
    assert.deepStrictEqual([typed([...ABOVE, ...CONDOR]), box(CONDOR[4]).placeholder, texts("way").length], [[...above, ...strikes, ""], premium, 4]);
    assert.ok(texts("way")[0].includes(`Now nothing Most you can make $${Math.round(data.max_profit).toLocaleString("en-US")} `), texts("way")[0]);
    assert.ok(plain(page.html).includes("The premium in grey is this page's estimate"), "whose premium it is");
    type(CONDOR[4], "0.3");
    assert.ok(!plain(page.html).includes("The premium in grey"), "a typed premium is nobody else's");
    assert.ok(texts("way")[0].includes("Now nothing Most you can make $30 "), texts("way")[0]);
    type(CONDOR[4], "");
    assert.deepStrictEqual([box(CONDOR[4]).placeholder, texts("way").length], [premium, 4]);
    type(CONDOR[0], "0.5");
    assert.deepStrictEqual([box(CONDOR[4]).placeholder, texts("way").length], [undefined, 0]);
  }
  draw({ data: answers.long_call }, TYPED);
  assert.ok(!buttons().some((b) => b.children === "Defend this condor"));
});
check("the strangle stands beside a condor and no other strategy; that it is a fund is kept while the numbers change, and can be taken back", () => {
  const tick = (checked) => { made.find((p) => p.type === "checkbox").onChange({ target: { checked } }); look(); }, tied = () => texts("figure")[1];
  assert.ok(plain(draw({ data: answers.iron_condor }, TYPED)).includes("Compared with a strangle") && texts("figure").includes("Premium you receive $1,727 $1,901"));
  assert.strictEqual(tied(), "Money it ties up $5,273 $10,201");
  tick(true);
  assert.strictEqual(tied(), "Money it ties up, as an index fund $5,273 $6,808");
  answer({ isLoading: true });
  assert.deepStrictEqual(texts("figure"), []);
  answer({ data: answers.iron_condor });
  assert.strictEqual(tied(), "Money it ties up, as an index fund $5,273 $6,808");
  tick(false);
  assert.strictEqual(tied(), "Money it ties up $5,273 $10,201");
  assert.ok(!plain(draw({ data: answers.long_call }, TYPED)).includes("strangle") && given.LineChart === undefined);
});
check("price, days and volatility are asked for, each by its own box, with 45 days and 40% to begin with", () => {
  draw();
  assert.deepStrictEqual([page.asked, typed(ABOVE)], [[["", 0, 45, 40]], ["", "45", "40"]]);
  draw({}, ["5.26", "30", "95", "iron_condor"]);
  assert.deepStrictEqual([page.asked, typed(ABOVE)], [[["iron_condor", 5.26, 30, 95]], ["5.26", "30", "95"]]);
});
const alerts = (html) => [...html.matchAll(/role="alert"[^>]*>(.*?)<\/p>/gs)].map((m) => plain(m[1]));
check("an answer that did not come is said, with a button that asks again; not while it is on its way, and not over one that is there", () => {
  const failed = (r) => plain(draw(r, TYPED)).includes("The server could not work this out. Try Again");
  assert.deepStrictEqual([{ isError: true }, { isLoading: true }, { data: answers.long_call }, { data: answers.long_call, isError: true }].map(failed), [true, false, false, false]);
  const { days, ...old } = answers.long_call;                                    // from a server that is not up to date yet
  assert.deepStrictEqual([days, failed({ data: old }), /Max Profit|estimates/.test(plain(draw({ data: old }, TYPED)))], [45, true, false]);
  let again = 0;
  draw({ isError: true, refetch: () => { again += 1; } }, TYPED);
  made.filter((p) => p.onRetry).forEach((p) => p.onRetry());
  assert.strictEqual(again, 1);
});
check("numbers the server refuses are named at once, and just those", () => {
  const said = ["Use a stock price from $0.01 to $10,000,000, from 1 to 1,100 whole days, and a volatility from 1 to 500."];
  assert.ok(answers.taken.some((t) => t[3]) && answers.taken.some((t) => !t[3]));
  for (const [price, days, volatility, taken] of answers.taken)
    assert.deepStrictEqual([hooks.optionsInputsFit(price, days, volatility), alerts(draw({}, [String(price), String(days), String(volatility), "long_call"]))], [taken, taken ? [] : said], [price, days, volatility].join());
  assert.deepStrictEqual([["", "45", "40"], ["100", "", "40"], ["100", "45", ""], ["-5", "45", "40"]].map((typed) => alerts(draw({}, [...typed, "long_call"]))), [said, said, said, said]);
  assert.deepStrictEqual(alerts(draw()), []);
  for (const [above, seen] of [[["0", "45", "40"], [said, 0]], [["708", "0", "24"], [said, 0]], [["708", "20", "501"], [said, 0]], [["708", "20", "24"], [[], 4]], [["", "45", "40"], [[], 0]]])
    assert.deepStrictEqual([alerts(defend(above, QQQ)), texts("way").length], seen, above.join());              // an empty box is asked for instead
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
