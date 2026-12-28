// Checks the opening trap on the web's Scorecard page without a browser.
//   node opening_trap.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_opening_trap.py from the server's own code)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, noting, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");

const kit = noting([]);
const link = { __esModule: true, default: ({ children, href }) => React.createElement("a", { href }, children) };
const asked = { options: null, result: null };
const hook = load(src("hooks", "use-opening-trap.ts"), {
  "@tanstack/react-query": { useQuery: (options) => { asked.options = options; return asked.result; } },
  "@/lib/api": { apiFetch: (path) => path },
});
const { OpeningTrapSection } = load(src("components", "scorecard", "opening-trap-section.tsx"), {
  "react/jsx-runtime": kit.runtime, "next/link": link, "@/hooks/use-opening-trap": hook,
});
const draw = (result) => { asked.result = { isLoading: false, ...result }; return kit.draw(React.createElement(OpeningTrapSection)); };
const show = (name, extra = {}) => draw({ data: { ...answers[name], ...extra } });
const one = (name) => { const all = kit.texts(name); assert.strictEqual(all.length, 1, `${all.length} parts named ${name}`); return all[0]; };
const two = (v) => v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const signed = (v) => `${v > 0 ? "+" : ""}${two(v)}%`;
/** A line of the results as it should stand there. */
const line = (name, s) => (s ? [name, s.n, `${s.won_pct}%`, signed(s.avg_pct), s.give_pct === null ? "too few" : `${s.give_pct.toFixed(2)}%`, `${s.goal} / ${s.stop} / ${s.time}`].join(" ") : `${name} no trade yet`);
const named = (word) => kit.made.filter((p) => String(p.className || "").split(" ").includes(word));
/** What of it could not be seen. A phone may leave out the ways out, and nothing else. */
const unseen = () => { const fine = named("hidden").every((p) => p["data-part"] === "ways" && named("sm:table-cell").includes(p)); return kit.unseen().filter((c) => !(fine && c === "hidden")); };
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("it asks the server for it, and again a minute after a failure", () => {
  show("one");
  const { queryFn, queryKey, refetchInterval } = asked.options;
  assert.deepStrictEqual([queryFn(), queryKey], ["/scorecard/opening-trap", ["opening-trap"]]);
  const again = (status, data) => refetchInterval({ state: { status, data } });
  assert.deepStrictEqual([again("error"), again("success", answers.unread), again("error", answers.before)], [60000, 60000, 60000]);
  assert.deepStrictEqual([again("success", answers.before), again("success", answers.due), again("success", answers.lost), again("pending")], [false, 60000, 60000, false]);
});
check("before the first session", () => {
  const text = plain(show("before"));
  assert.ok(text.startsWith("Opening trap, on paper "));
  assert.strictEqual(one("verdict"), "Live: 0 of 60 sessions. After 60 they are judged once, and pass if their average is above zero by more than its give or take, and above 0.2% to cover costs.");
  assert.deepStrictEqual(kit.texts("title"), ["Live, from Dec 28, 2026", "Long test: Jan 4, 2021 to Sep 30, 2026", "Short test: Oct 1 to Dec 24, 2026"]);
  assert.deepStrictEqual(kit.texts("stats"), ["All 14 stocks no trade yet", "CLSK no trade yet",
    "All 14 stocks 7,966 35% +0.01% 0.06% 1,267 / 4,419 / 2,280", "CLSK 711 34% +0.02% 0.14% 117 / 387 / 207", "All 14 stocks 433 48% +0.44% 0.30% 86 / 193 / 154", "CLSK 25 60% +1.13% 0.89% 9 / 8 / 8"]);
  assert.deepStrictEqual([kit.texts("trade"), text.includes("Latest trades")], [[], false]);
  assert.deepStrictEqual(unseen(), []);
});
check("that it does not work, before anything of the live record, in the server's figures", () => {
  assert.strictEqual(Object.keys(answers).length, 12);
  for (const name of Object.keys(answers)) {
    const text = plain(show(name));
    assert.strictEqual(one("finding"), "It does not work. From Jan 4, 2021 to Sep 30, 2026 it made +0.01% a trade, give or take 0.06%, over 7,966 trades, and that is before costs. The +0.44% of the 60 sessions after that (Oct 1 to Dec 24, 2026), the reason it is here, was most likely luck.");
    assert.ok(text.indexOf(one("rule")) < text.indexOf(one("finding")) && text.indexOf(one("finding")) < text.indexOf(one("verdict")), name);
  }
  const { long, tested } = answers.one;
  show("one", { long: { ...long, from: "2020-12-31", to: "2021-03-02", all: { ...long.all, n: 1234567, avg_pct: -0.2, give_pct: 0.3 } }, tested: { ...tested, from: "2021-03-03", to: "2021-05-28", sessions: 61, all: { ...tested.all, avg_pct: 0.51 } } });
  assert.strictEqual(one("finding"), "It does not work. From Dec 31, 2020 to Mar 2, 2021 it made -0.20% a trade, give or take 0.30%, over 1,234,567 trades, and that is before costs. The +0.51% of the 61 sessions after that (Mar 3 to May 28, 2021), the reason it is here, was most likely luck.");
});
check("a server from before the long test: the page stands, without it", () => {
  const { long, ...old } = answers.holds;
  assert.ok(long.sessions === 1442);
  const text = plain(draw({ data: old }));
  assert.deepStrictEqual([kit.texts("finding"), kit.texts("title").map((t) => t.split(/[,:]/)[0]), kit.texts("stats").length], [[], ["Live", "Short test"], 4]);
  assert.ok(one("verdict").endsWith("and above 0.2% to cover costs.") && !/undefined|NaN|n\/a|\bnull\b/.test(text), text);
  assert.deepStrictEqual(unseen(), []);
});
check("what it is, for whom, and that nothing is sent", () => {
  show("before");
  const rule = one("rule"), paper = one("paper");
  assert.ok(rule.startsWith("The idea: right after the open the price makes a false move, traps those who follow it, and turns back. A stock falls in its first 15 minutes, drops below that low,"), rule);
  for (const words of ["falls in its first 15 minutes", "closes back above it", "buys there", "high of those 15 minutes", "lowest price reached", "until 10:50", "11:00 New York time", "sells short", "a quarter of the stock's usual day"]) assert.ok(rule.includes(words), words);
  assert.ok(paper.startsWith("Followed on paper for 14 coin stocks (BTBT, BTDR, CIFR, CLSK, COIN, CORZ, GLXY, HOOD, HUT, IREN, MARA, MSTR, RIOT and WULF): no alert is sent and nothing is traded."), paper);
  assert.ok(paper.endsWith(" No session from Dec 28 on was in a test. Each one is worked out soon after 11:30 New York time, for about a year."), paper);
  assert.strictEqual(one("note"), "Averages are per trade, before costs. One smaller than its give or take can be chance alone, and so can those of the short test, since the setup was picked for them. In the long test each stock counts from its listing on. When one bar reaches both the stop and the goal, the stop counts. Past results do not predict future ones.");
});
check("after a session: the server's figures and trades", () => {
  const d = answers.one;
  assert.ok(d.sessions === 1 && d.trades.length === d.all.n && d.all.n > 1);
  show("one");
  assert.deepStrictEqual(kit.texts("title")[0], "Live: Dec 28, 2026");
  assert.deepStrictEqual(kit.texts("stats").slice(0, 2), [line("All 14 stocks", d.all), line("CLSK", d.clsk)]);
  assert.ok(kit.texts("stats")[0].includes("too few") && one("verdict").startsWith("Live: 1 of 60 sessions."));
  assert.deepStrictEqual(unseen(), []);
});
check("each trade: when, which way, in, stop, goal, out and why, result", () => {
  const { trades } = answers.four;
  assert.ok(trades.length === 20 && new Set(trades.map((t) => t.how)).size === 3 && new Set(trades.map((t) => t.up)).size === 2, "every kind is there");
  const html = show("four");
  const price = (v) => `$${two(v)}`, why = { goal: "goal", stop: "stop", time: "time up" };
  assert.deepStrictEqual(kit.texts("trade").map((t) => t.replace(/ (?=,)/g, "")), trades.map((t) =>
    [`Dec ${Number(t.day.slice(-2))}`, t.symbol, t.up ? "bought" : "sold short", signed(t.pct), `${price(t.price)} at ${t.in}`, `${price(t.exit)} at ${t.out}, ${why[t.how]}`, price(t.stop), price(t.goal)].join(" ")));
  for (const t of trades) assert.ok(html.includes(`href="/chart/${t.symbol}"`));
  assert.ok(trades[0].day === "2026-12-31" && trades.at(-1).day < trades[0].day, "the latest first");
});
const colored = () => kit.made.filter((p) => /text-(emerald|red)-400/.test(p.className || "")).map((p) => p.className.match(/text-(emerald|red)-400/)[1]);
const bare = { all: null, clsk: null, long: undefined, trades: [] };
check("the days it covers, with each year once", () => {
  const days = (since, latest) => { show("one", { since, latest }); return kit.texts("title")[0]; };
  assert.deepStrictEqual([["2026-12-28", "2026-12-28"], ["2026-12-28", "2026-12-31"], ["2026-12-28", "2027-01-04"], ["2027-01-04", "2027-02-25"]].map((two) => days(...two)),
    ["Live: Dec 28, 2026", "Live: Dec 28 to Dec 31, 2026", "Live: Dec 28, 2026 to Jan 4, 2027", "Live: Jan 4 to Feb 25, 2027"]);
});
check("a session that is over and not there is named", () => {
  assert.deepStrictEqual(["before", "one", "four"].map((name) => { show(name); return kit.texts("waiting"); }), [[], [], []]);
  assert.deepStrictEqual(answers.due.waiting, ["2026-12-28"]);
  show("due");
  const again = " A morning whose prices cannot be read is tried again every half hour.";
  assert.strictEqual(one("waiting"), `Still to be worked out: the session of Dec 28.${again}`);
  assert.deepStrictEqual(unseen(), []);
  show("one", { waiting: ["2026-12-29", "2026-12-30", "2026-12-31"] });
  assert.strictEqual(one("waiting"), `Still to be worked out: 3 sessions, Dec 29 to Dec 31.${again}`);
  show("unread");
  assert.deepStrictEqual(kit.texts("waiting"), []);
});
check("while the calendar cannot be read, no day is named", () => {
  assert.strictEqual(answers.lost.waiting, null);
  show("lost");
  assert.strictEqual(one("waiting"), "The exchange's calendar cannot be read right now, so a session may be missing here. It is tried again every few minutes.");
  assert.ok(one("verdict").startsWith("Live: 0 of 60 sessions."));
  assert.deepStrictEqual(unseen(), []);
});
check("a price under a dollar has four decimals", () => {
  const trade = { ...answers.four.trades[0], symbol: "BTBT", up: false, price: 0.5425, stop: 0.5448, goal: 0.5211, exit: 0.5448, in: "9:50", out: "10:00", how: "stop", pct: -0.424 };
  show("four", { trades: [{ ...trade, day: "2026-12-31" }, { ...trade, day: "2026-12-30", price: 1, stop: 1.02, goal: 0.9999, exit: 0.9999, how: "goal", pct: 0.01 }] });
  assert.deepStrictEqual(kit.texts("trade").map((t) => t.replace(/ (?=,)/g, "")), ["Dec 31 BTBT sold short -0.42% $0.5425 at 9:50 $0.5448 at 10:00, stop $0.5448 $0.5211", "Dec 30 BTBT sold short +0.01% $1.00 at 9:50 $0.9999 at 10:00, goal $1.02 $0.9999"]);
});
check("a gain is green, a loss red, nothing neither", () => {
  const trade = answers.four.trades[0];
  assert.deepStrictEqual([1.5, -1.5, 0].map((pct) => { show("four", { ...bare, trades: [{ ...trade, pct }] }); return colored(); }), [["emerald"], ["red"], []]);
});
check("an average has a color only where chance would hardly make it", () => {
  for (const who of ["all", "clsk"]) {
    const of = (avg_pct, give_pct) => { show("four", { ...bare, [who]: { ...answers.four.all, avg_pct, give_pct } }); return colored(); };
    assert.deepStrictEqual([of(0.44, 0.3), of(-0.44, 0.3), of(0.3, 0.3), of(-0.2, 0.3), of(5, null), of(-5, null)], [["emerald"], ["red"], [], [], [], []], who);
  }
});
check("what the setup was picked for has no color, the long test has one by the same rule as the live record", () => {
  assert.ok(answers.before.tested.all.avg_pct > answers.before.tested.all.give_pct);
  show("before");
  assert.deepStrictEqual(colored(), []);
  const sure = { ...answers.before.long.all, avg_pct: 0.3, give_pct: 0.06 };
  show("before", { long: { ...answers.before.long, all: sure, clsk: { ...sure, avg_pct: -0.3 } } });
  assert.deepStrictEqual(colored(), ["emerald", "red"]);
});
check("on a phone the results leave out the ways out, and nothing else of the card", () => {
  show("four");
  assert.deepStrictEqual([unseen(), named("hidden").length], [[], 7]);
  assert.deepStrictEqual(kit.texts("ways"), ["Goal / stop / time up", ...["all", "clsk"].flatMap((who) => [answers.four, answers.four.long, answers.four.tested].map((of, k) => [k, of[who]])).sort((a, b) => a[0] - b[0]).map(([, s]) => `${s.goal.toLocaleString("en-US")} / ${s.stop.toLocaleString("en-US")} / ${s.time.toLocaleString("en-US")}`)]);
});
check("every line of the results is six columns wide, with trades and without", () => {
  for (const name of Object.keys(answers)) {
    const rows = show(name).match(/<table.*?<\/table>/s)[0].match(/<tr.*?<\/tr>/gs).map((row) => row.match(/<t[dh]\b[^>]*>/g).reduce((sum, cell) => sum + Number(cell.match(/colspan="(\d+)"/i)?.[1] ?? 1), 0));
    assert.ok(rows.length === (name === "unread" ? 7 : 10) && rows.every((columns) => columns === 6), `${name}: ${rows}`);
  }
});
check("after sixty sessions with hardly a trade: no figures that are not there", () => {
  assert.deepStrictEqual([answers.none.judged, answers.few.judged], [{ holds: false, avg_pct: null, give_pct: null }, { holds: false, avg_pct: 5, give_pct: null }]);
  for (const name of ["none", "few"]) {
    const text = plain(show(name));
    assert.strictEqual(one("verdict"), "Judged on the first 60 live sessions: they do not pass, with too few trades to judge by.");
    assert.ok(!/undefined|NaN|n\/a|\bnull\b/.test(text), text);
  }
});
check("after sixty sessions: whether they pass, and that luck does that too", () => {
  const had = "It had to be above zero by more than that, and above 0.2% to cover costs.", luck = " In the long test 2% of all stretches of 60 sessions pass too, by luck, so this alone does not show that it works.";
  show("holds");
  assert.strictEqual(one("verdict"), `Judged on the first 60 live sessions: they pass. Their average was +0.60%, give or take 0.08%. ${had}${luck}`);
  assert.strictEqual(kit.texts("stats")[0], line("All 14 stocks", answers.holds.all));
  show("fails");
  assert.strictEqual(one("verdict"), `Judged on the first 60 live sessions: they do not pass. Their average was +0.05%, give or take 0.50%. ${had}`);
  assert.ok(answers.later.sessions === 100 && answers.later.all.avg_pct < 0);
  show("later");
  assert.strictEqual(one("verdict"), `Judged on the first 60 live sessions: they pass. Their average was +0.60%, give or take 0.08%. ${had}${luck}`, "judged once");
  assert.strictEqual(kit.texts("stats")[0], line("All 14 stocks", answers.later.all));
});
check("a session without a trade counts as one", () => {
  show("quiet");
  assert.ok(one("verdict").startsWith("Live: 1 of 60 sessions.") && kit.texts("title")[0] === "Live: Dec 28, 2026" && kit.texts("stats")[0] === "All 14 stocks no trade yet");
});
check("a record that cannot be read is not shown as an empty one", () => {
  const text = plain(show("unread"));
  assert.strictEqual(one("verdict"), "The live record cannot be read right now. It is asked for again every minute.");
  assert.deepStrictEqual([kit.texts("title"), kit.texts("stats").length], [["Long test: Jan 4, 2021 to Sep 30, 2026", "Short test: Oct 1 to Dec 24, 2026"], 4]);
  assert.ok(!text.includes("0 of 60") && !text.includes("no trade yet"));
});
check("while it loads, and when nothing came", () => {
  const heading = "Opening trap, on paper";
  assert.strictEqual(plain(draw({ isLoading: true })), heading);
  assert.strictEqual(plain(draw({ data: undefined })), `${heading} Could not load the opening trap. It is asked for again every minute.`);
});
check("on the Scorecard page it stands above the long list of alerts, whatever became of the Scorecard itself", () => {
  const page = { result: null };
  const mark = (name) => () => React.createElement("p", null, name);
  const Page = load(src("app", "scorecard", "page.tsx"), {
    "next/link": link, "@/hooks/use-spike-watch": { useScorecard: () => ({ isLoading: false, isError: false, ...page.result }) },
    "@/components/scorecard/map-record-section": { MapRecordSection: mark("THE MAP") }, "@/components/scorecard/opening-trap-section": { OpeningTrapSection: mark("THE TRAP") },
  }).default;
  const order = (result) => { page.result = result; const text = plain(kit.draw(React.createElement(Page))); return ["Alert type", "THE TRAP", "Recent alerts", "THE MAP"].map((w) => [w, text.split(w).length - 1, text.indexOf(w)]).filter(([, times]) => times).sort((a, b) => a[2] - b[2]).map(([w, times]) => `${w} ${times}`); };
  const horizons = { m15: "15 min", h1: "1 hour", eod: "Close", d1: "Next day", d5: "5 days" }, none = { n: 0 };
  const alert = { id: "a", ts: "2026-12-24T15:00:00Z", date: "2026-12-24", symbol: "CLSK", kind: "breakout", direction: "up", price: 5, stop: null, target: null, outcome: {}, final: false };
  const data = { days: 30, total_alerts: 1, first_date: "2026-12-24", horizons, recent: [alert], summary: [{ kind: "breakout", direction: "up", alerts: 1, m15: none, h1: none, eod: none, d1: none, d5: none, first_touch: null }] };
  assert.deepStrictEqual(order({ data }), ["Alert type 1", "THE TRAP 1", "Recent alerts 1", "THE MAP 1"]);
  const alone = ["THE TRAP 1", "THE MAP 1"];
  assert.deepStrictEqual([order({ isLoading: true }), order({ isError: true }), order({ data: { ...data, total_alerts: 0, recent: [], summary: [] } })], [alone, alone, alone]);
});
console.log(`${n} checks passed`);
