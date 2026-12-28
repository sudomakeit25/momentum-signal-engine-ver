// Checks the web's Next Green Day page without a browser. The chart library is stood in for: what it is given is checked, not what it draws.
// So are React's useState and useRef: what was typed and pressed can be set, and what is set can be seen.
//   node next_green.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_next_green.py from the server's own code)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, noting, entries, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const lib = load(src("lib", "next-green.ts"));
const UPS = ["green", "up5", "up10"];

const kit = noting(["ResponsiveContainer", "LineChart", "CartesianGrid", "XAxis", "YAxis", "ReferenceLine", "Tooltip", "Line", "ReferenceDot"]);
const page = { result: null, asked: [], set: [], held: {}, again: [], refetched: 0, scrolled: [], averages: [] };
/** Each file's own states, by their order in it: "page 0" is what is typed, "page 1" the stock shown. */
const states = (file) => {
  const at = { react: { ...React, useState: (first) => { const name = `${file} ${at.count++}`; return [page.held[name] ?? first, (v) => page.set.push([name, v])]; },
    useRef: () => ({ current: { scrollIntoView: (how) => page.scrolled.push(how) } }) }, count: 0 };
  return at;
};
const own = { page: states("page"), record: states("record") };
const chart = load(src("components", "market", "next-green-chart.tsx"), { recharts: kit.library, "react/jsx-runtime": kit.runtime });
const record = load(src("components", "market", "next-green-record.tsx"), { react: own.record.react, "react/jsx-runtime": kit.runtime });
const Page = load(src("app", "next-green", "page.tsx"), {
  react: own.page.react, "react/jsx-runtime": kit.runtime,
  "@/hooks/use-next-green": { useNextGreen: (s) => { page.asked.push(s); return { refetch: () => { page.refetched += 1; }, ...page.result }; } },
  "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: (what) => page.again.push(what) }) },
  "@/components/market/average-line": { AverageLine: ({ symbol }) => { page.averages.push(symbol); return null; } },
  "@/components/market/next-green-chart": chart, "@/components/market/next-green-record": record,
}).default;
const draw = (result, held = {}) => {
  Object.assign(page, { result, held, asked: [], set: [], again: [], refetched: 0, scrolled: [], averages: [] });
  own.page.count = own.record.count = 0;
  return kit.draw(React.createElement(Page));
};
const show = (name, extra = {}, held) => draw({ data: { ...answers[name], ...extra } }, held);
const withStock = (extra, held) => show("CLSK", { stock: { ...answers.CLSK.stock, ...extra } }, held);
const one = (name) => { const all = kit.texts(name); assert.strictEqual(all.length, 1, `${all.length} parts named ${name}`); return all[0]; };
/** The one thing drawn with these words that can be pressed. */
const button = (words) => { const all = kit.made.filter((p) => p.onClick && plain(require_text(p.children)) === words); assert.strictEqual(all.length, 1, `${all.length} buttons "${words}"`); return all[0]; };
const require_text = (children) => (Array.isArray(children) ? children.map(require_text).join("") : children === null || children === undefined || typeof children === "boolean" ? "" : typeof children === "object" ? require_text(children.props && children.props.children) : String(children));
const { stock, sessions } = answers.CLSK;
/** That stock with these chances for one kind of day. */
const given = (kind, chances, usual) => ({ ...stock, own: { ...stock.own, [kind]: usual }, chances: { ...stock.chances, [kind]: chances } });
const by = (...p) => [...p, ...Array(40 - p.length).fill(p.at(-1))];
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("a date, how likely it is by then, and the first day alone", () => {
  const tile = (kind, chances, usual) => { const t = lib.tile(kind, given(kind, chances, usual), sessions); return [t.title, t.date, ...t.lines]; };
  assert.deepStrictEqual(tile("green", { next: 0.5479, by: by(0.5479, 0.75, 0.86), likely: 1, sure: 3 }, 0.4541), ["Next green day", "Mon, Dec 28", "55%, usually 45%.", "80% by Wed, Dec 30."]);
  assert.deepStrictEqual(tile("green", { next: 0.4541, by: by(0.4541, 0.702, 0.84), likely: 2, sure: 3 }, 0.4541),
    ["Next green day", "by Tue, Dec 29", "70% that it has come by then.", "Mon, Dec 28 alone: 45%, its usual share.", "80% by Wed, Dec 30."]);
  assert.deepStrictEqual(tile("up5", { next: 0.61, by: by(0.61, 0.85), likely: 1, sure: 2 }, 0.2), ["Next +5% day", "Mon, Dec 28", "61%, usually 20%.", "80% by Tue, Dec 29."]);
  assert.deepStrictEqual(tile("up10", { next: 0.004, by: by(0.004, 0.31), likely: null, sure: null }, 0.0149),
    ["Next +10% day", "not by Feb 24", "31% that it comes by Feb 24, 40 sessions ahead.", "Mon, Dec 28 alone: under 1%, usually 1%."]);
  assert.deepStrictEqual(tile("up10", { next: 0.06, by: by(0.06, 0.2, 0.52), likely: 3, sure: null }, 0.0649).slice(1), ["by Wed, Dec 30", "52% that it has come by then.", "Mon, Dec 28 alone: 6%, its usual share."]);
  assert.deepStrictEqual(tile("green", { next: 0.83, by: by(0.83), likely: 1, sure: 1 }, 0.46).slice(1), ["Mon, Dec 28", "83%, usually 46%."]);      // the same day for both is said once
});
check("the page's three tiles are those of the answer", () => {
  show("CLSK");
  assert.deepStrictEqual(kit.texts("tile"), UPS.map((kind) => { const t = lib.tile(kind, stock, sessions); return [t.title, t.date, ...t.lines].join(" "); }));
  assert.ok(kit.texts("tile")[0].startsWith("Next green day ") && kit.texts("tile")[1].startsWith("Next +5% day ") && kit.texts("tile")[2].startsWith("Next +10% day "));
  assert.deepStrictEqual(kit.unseen(), []);
});
check("chances in whole percents, none of them certain", () => {
  assert.deepStrictEqual([0, 0.00999, 0.01, 0.4549, 0.455, 0.99, 0.9901, 1].map(lib.chance), ["under 1%", "under 1%", "1%", "45%", "46%", "99%", "over 99%", "over 99%"]);
  assert.deepStrictEqual([null, undefined, NaN, Infinity, "0.5"].map(lib.chance), Array(5).fill("n/a"));
  assert.deepStrictEqual([lib.dayName("2026-12-28"), lib.dayName("2027-01-04")], ["Mon, Dec 28", "Mon, Jan 4"]);
});
check("the box on its 20-day average is that of the stock shown", () => {
  const boxes = (...drawn) => { draw(...drawn); return page.averages; };
  assert.deepStrictEqual([boxes({ data: answers.CLSK }), boxes({ data: answers.AAPL })], [["CLSK"], ["AAPL"]]);
  assert.deepStrictEqual(boxes({ data: answers.CLSK, isPlaceholderData: true }, { "page 1": "NVDA" }), ["CLSK"]);        // still loading the other one
  assert.deepStrictEqual([boxes({ data: answers.ZZZZ }), boxes({ data: answers.none }), boxes({ isLoading: true })], [[], [], []]);
  show("CLSK");
  assert.ok(one("method").includes(" The start of a long slide cannot be told either. 26 measures were tried on 14 coin stocks: averages, RSI, MACD, bitcoin and others. None held. "
    + "A close under the 20-day average comes early in a slide, but is mostly a false alarm, so no chance here uses it. "));
});
check("what the stock is, its results, and the way down", () => {
  withStock({ close: 5.29, moves_pct: 5.12, results: "2027-02-04", jump: "2027-02-05", own: { ...stock.own, down5: 0.1932, down10: 0.04 },
    chances: { ...stock.chances, down5: { ...stock.chances.down5, next: 0.1231 }, down10: { ...stock.chances.down10, next: 0.0466 } } });
  const said = one("stock");
  assert.ok(said.startsWith("CLSK closed at $5.29 on Thu, Dec 24. Its days move about 5.1% at the moment, up or down. Results on Feb 4: Fri, Feb 5 is counted as a wilder day. "), said);
  assert.ok(said.endsWith(" The other way on Mon, Dec 28: a fall of 5% or more 12%, usually 19%; of 10% or more 5%."), said);
  const note = (extra) => { withStock(extra); return lib.resultsNote({ ...stock, ...extra }, sessions); };
  assert.strictEqual(note({ results: null, jump: null }), "Its next results day is not known here, so no day is counted as a wilder one for it.");
  assert.ok(one("stock").includes(" up or down. Its next results day is not known here, "), one("stock"));
  assert.strictEqual(note({ results: "2027-03-10", jump: null }), null);                                       // further ahead than the sessions here
  assert.ok(!/results/i.test(one("stock")));
  assert.strictEqual(note({ results: "2026-12-24", jump: sessions[0], gap_pct: null }), "Results on Dec 24: Mon, Dec 28 is counted as a wilder day.");
  assert.strictEqual(note({ results: "2026-12-24", jump: sessions[0], gap_pct: 0 }), "Results on Dec 24.");      // that price takes the place of the wilder day
  assert.strictEqual(note({ results: "2026-12-29", jump: sessions[1], gap_pct: 1.5 }), "Results on Dec 29: Tue, Dec 29 is counted as a wilder day.");
});
check("what the first day's chances start from", () => {
  const basis = (name, extra) => lib.basis({ ...answers[name], ...extra }, answers[name].stock);
  assert.strictEqual(basis("CLSK"), "The evening before, nothing tells whether the next day closes green: the chance is how often CLSK did so before. "
    + "From 4:00 in the morning, New York time, its price before the open is taken in, and that tells more.");
  const early = answers.before_open.stock, price = (early.close * (1 + early.gap_pct / 100)).toFixed(2), gap = `${early.gap_pct > 0 ? "+" : ""}${early.gap_pct.toFixed(1)}%`;
  assert.ok(Math.abs(early.gap_pct) >= 0.05 && price !== early.close.toFixed(2));
  assert.strictEqual(basis("before_open"), `Before the open CLSK trades at about $${price}, ${gap} from that close (prices are 15 minutes old). The chances of Mon, Dec 28 start from there.`);
  assert.strictEqual(lib.basis(answers.before_open, { ...early, gap_pct: 0 }), `Before the open CLSK trades at about $${early.close.toFixed(2)}, 0.0% from that close (prices are 15 minutes old). The chances of Mon, Dec 28 start from there.`);
  assert.strictEqual(basis("not_traded"), "The chances of Mon, Dec 28 still start from that close. No price of HUT before the open is taken in: there is none yet (they come 15 minutes late), "
    + "or it is too far from that close to be believed, as after a split.");
  assert.strictEqual(basis("failed"), "The chances of Mon, Dec 28 still start from that close: the prices before the open could not be read just now.");
  assert.strictEqual(basis("open"), `The chances of Mon, Dec 28 are those of 9:15, when CLSK traded ${gap} from that close.`);
  assert.strictEqual(basis("over"), basis("open"));
  assert.strictEqual(basis("open_none"), "The chances of Mon, Dec 28 start from that close: there are none of 9:15 for HUT.");
  for (const name of ["CLSK", "before_open", "not_traded", "failed", "open", "open_none"]) { show(name); assert.ok(one("stock").includes(basis(name)), name); }
});
check("where the first session stands", () => {
  const stage = (name) => { show(name); return kit.texts("stage"); };
  assert.deepStrictEqual([stage("CLSK"), stage("before_open")], [[], []]);
  assert.deepStrictEqual(stage("open"), ["That session is open now. What stands here is from before it. The next chances come after the close, from about 16:25, New York time."]);
  assert.deepStrictEqual(stage("over"), ["That session is over. The next chances come once its prices are in, from about 16:25, New York time."]);
});
check("a server that first starts during a session has figures, and no forecast to show for them", () => {
  const { started_late: got } = answers;
  show("started_late");
  assert.deepStrictEqual([got.stage, got.gap_from, got.stock.days, kit.texts("days")], ["open", null, [], []]);
  assert.strictEqual(one("live"), "Live No forecast has been saved yet.");
  assert.ok(one("stage").includes("What stands here is from before it.") && one("stock").includes("The chances of Tue, Dec 29 start from that close: there are none of 9:15 for CLSK."));
});
check("a stock whose prices came in late has no forecast this once, and says so", () => {
  const { late } = answers;
  show("late");
  assert.deepStrictEqual([late.stock.tracked, late.stock.saved, late.stocks.length], [true, false, 21]);
  assert.ok(one("stock").endsWith(" The prices of Mon, Dec 28 came in late for IREN, so its forecast for Tue, Dec 29 was not saved."), one("stock"));
  assert.ok(kit.texts("day")[0].startsWith("Dec 28 ") && kit.texts("day")[0].endsWith(" not marked yet"), kit.texts("day")[0]);
  button("IREN alone");                                  // it has a record all the same
  show("CLSK");
  assert.ok(!one("stock").includes("came in late") && !one("stock").includes("Only the"));
});
check("the chart: twenty sessions, or all when a date lies further ahead", () => {
  const near = { ...stock.chances, up10: { ...stock.chances.up10, likely: 20 } }, far = { ...near, up10: { ...near.up10, likely: 21 } }, none = { ...near, up10: { ...near.up10, likely: null } };
  assert.deepStrictEqual([near, far, none].map((chances) => lib.chartDays({ ...stock, chances }, sessions).length), [20, 40, 20]);
  withStock({ chances: near });
  const days = kit.given.LineChart[0].data;
  assert.deepStrictEqual(days, sessions.slice(0, 20).map((day, i) => ({ day, ...Object.fromEntries(UPS.map((k) => [k, near[k].by[i] * 100])) })));
  assert.deepStrictEqual(kit.given.Line.map((l) => [l.dataKey, l.name, l.stroke, l.isAnimationActive]), UPS.map((k) => [k, lib.NAME[k], lib.COLOR[k], false]));
  assert.deepStrictEqual(kit.given.ReferenceLine.map((l) => l.y), [50]);
  const [across] = kit.given.XAxis, [up] = kit.given.YAxis, [tip] = kit.given.Tooltip;
  assert.deepStrictEqual([across.dataKey, across.interval, across.tickFormatter("2026-12-28"), up.domain, up.tickFormatter(25)], ["day", "preserveStartEnd", "Dec 28", [0, 100], "25%"]);
  assert.deepStrictEqual([tip.labelFormatter("2026-12-28"), tip.formatter(20.79), tip.formatter(0.4)], ["by Mon, Dec 28", "21%", "under 1%"]);
  assert.strictEqual(one("legend"), "Green +5% +10%");
});
check("a dot where each becomes more likely than not, and none without a date", () => {
  const dots = () => (kit.given.ReferenceDot || []).map((d) => [d.x, d.y, d.fill]);
  const chances = { ...stock.chances, green: { ...stock.chances.green, likely: 1 }, up5: { ...stock.chances.up5, likely: 4 }, up10: { ...stock.chances.up10, likely: null } };
  withStock({ chances });
  assert.deepStrictEqual(dots(), [[sessions[0], chances.green.by[0] * 100, lib.COLOR.green], [sessions[3], chances.up5.by[3] * 100, lib.COLOR.up5]]);
  const rows = kit.texts("come-by");
  assert.strictEqual(rows.length, 20);
  assert.strictEqual(rows[3], [lib.dayName(sessions[3]), ...UPS.map((k) => lib.chance(chances[k].by[3]))].join(" "));
});
check("session by session: what was said, what came, ten until all are asked for", () => {
  const days = stock.days, row = (d) => [lib.dayName(d.day).slice(5), lib.three(d.said), lib.three(d.am), d.came === null ? "not marked yet" : `${d.came > 0 ? "+" : ""}${d.came.toFixed(1)}%`].join(" ");
  assert.strictEqual(days.length, 13);
  show("CLSK");
  assert.deepStrictEqual(kit.texts("day"), days.slice(0, 10).map(row));
  assert.ok(kit.texts("day")[0].startsWith("Dec 28 ") && kit.texts("day")[0].endsWith("% none not marked yet") && !kit.texts("day")[1].includes("none"));
  button("The last 13").onClick();
  assert.deepStrictEqual(page.set, [["page 2", true]]);
  show("CLSK", {}, { "page 2": true });
  assert.deepStrictEqual(kit.texts("day"), days.map(row));
  button("The last 10 only").onClick();
  assert.deepStrictEqual(page.set, [["page 2", false]]);
  withStock({ days: days.slice(0, 10) });
  assert.strictEqual(kit.texts("day").length, 10);
  assert.ok(!kit.made.some((p) => p.onClick && /The last/.test(require_text(p.children))));
  assert.deepStrictEqual([lib.three([0.455, 0.2, 0.004]), lib.three(null)], ["46 / 20 / 0%", "none"]);
  assert.deepStrictEqual([null, 0, -6.4386].map((came) => lib.whatCame({ ...days[1], came })), ["did not trade", "0.0%", "-6.4%"]);
  assert.strictEqual(lib.whatCame({ ...days[1], came: null, marked: false }), "not marked yet");
});
check("up is green and down is red", () => {
  const came = (x) => {
    withStock({ days: [{ ...stock.days[1], came: x }] });
    const [line] = kit.made.filter((p) => p["data-part"] === "day");
    return line.children.at(-1).props.className.split(" ").filter((c) => c !== "py-1" && c !== "text-right");
  };
  assert.deepStrictEqual([came(1.2), came(-1.2), came(0), came(null)], [["text-emerald-400"], ["text-red-400"], ["text-zinc-500"], ["text-zinc-500"]]);
});
check("the record before the first session is over, and with none at all", () => {
  show("first");
  assert.strictEqual(one("live"), `Live Every forecast is saved before its session and never changed. The first one is of ${lib.dayName(answers.first.record.since)} and is marked after that day's close.`);
  assert.strictEqual(answers.first.record.since, answers.first.sessions[0]);
  show("CLSK", { record: null });
  assert.strictEqual(one("live"), "Live No forecast has been saved yet.");
  show("CLSK", { record: { ...answers.CLSK.record, since: null } });
  assert.strictEqual(one("live"), "Live No forecast has been saved yet.");
});
/** The rows of a table of scores, as they should read. */
const scores = (of, sessions) => ["evening", "morning", "date", "sure"].flatMap((kind) => UPS.filter((k) => of[kind] && of[kind][k]).map((k) => {
  const s = of[kind][k], one = (x) => `${x.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;
  return [lib.NAME[k], one(s.said * 100), one(s.came * 100), s.n.toLocaleString("en-US"), Math.min(s.n, sessions) < 20 ? "too few" : `${s.better > 0 ? "+" : ""}${one(s.better)}`.replace("-0.0%", "0.0%")].join(" ");
}));
check("the record beside what the method would have said before", () => {
  const { record: live, tested } = answers.CLSK;
  show("CLSK");
  const rows = kit.texts("score");                       // first: reading a part draws the components in it once more
  assert.strictEqual(live.sessions, 12);
  assert.ok(one("live").startsWith(`Live Saved before each session since ${lib.dayName(live.since)} and marked after its close: 12 sessions so far. `
    + "Too few to judge by: the stocks often move together, so one day counts for little more than one case. Day Said Came Forecasts Better by Said the evening before Green "), one("live"));
  assert.ok(one("live").includes(" Said at 9:15, from the price before the open Green ") && one("live").includes(" The date by which it was more likely than not Green ")
    && one("live").includes(" The date by which it was 80% likely Green "));
  assert.ok(one("tested").startsWith("Tested on the two years before What the same method would have said before 499 sessions, Dec 30, 2024 to Dec 24, 2026, without knowing the days of results. "
    + "It was settled with a part of these years in view, so the live figures count for more. Day "), one("tested"));
  assert.deepStrictEqual(rows, [...scores(live.all, 12), ...scores(tested.all, 499)]);
  assert.ok(scores(live.all).length >= 10 && scores(tested.all).length === 12);
  assert.deepStrictEqual([rows.filter((r) => r.endsWith("too few")).length, scores(live.all).length], [scores(live.all).length, rows.length - 12]);       // all the live ones, none of the tested
  assert.ok(!rows.some((r) => r.includes("n/a") || r.includes("-0.0%")));
});
check("how many sessions are too few", () => {
  const said = (sessions) => { show("CLSK", { record: { ...answers.CLSK.record, sessions } }); return one("live"); };
  assert.ok(said(1).includes(": 1 session so far. Too few") && said(59).includes("59 sessions so far. Too few"));
  assert.ok(said(60).includes("60 sessions so far. Day") && !said(60).includes("Too few") && said(1200).includes("1,200 sessions so far. Day"));
});
check("a gain is shown from twenty sessions and twenty forecasts on", () => {
  const score = (n) => ({ n, said: 0.801, came: 0, better: -827.8, bins: [] });
  const rows = (sessions) => {
    show("CLSK", { tested: null, record: { ...answers.CLSK.record, sessions, all: { evening: { green: score(19), up5: score(20), up10: score(418) } } } });
    return kit.texts("score");
  };
  assert.deepStrictEqual(rows(20), ["Green 80.1% 0.0% 19 too few", "+5% 80.1% 0.0% 20 -827.8%", "+10% 80.1% 0.0% 418 -827.8%"]);
  assert.deepStrictEqual(rows(19), ["Green 80.1% 0.0% 19 too few", "+5% 80.1% 0.0% 20 too few", "+10% 80.1% 0.0% 418 too few"]);
});
check("one stock alone", () => {
  show("CLSK");
  button("CLSK alone").onClick();
  button("All 22 stocks").onClick();
  assert.deepStrictEqual(page.set, [["record 0", true], ["record 0", false]]);
  show("CLSK", {}, { "record 0": true });
  assert.deepStrictEqual(kit.texts("score"), [...scores(answers.CLSK.record.stock, 12), ...scores(answers.CLSK.tested.stock, 499)]);
  assert.deepStrictEqual(kit.texts("sureness"), []);
  // a stock without a record of its own: no such choice, and the figures of all, whatever was chosen before
  for (const chosen of [{}, { "record 0": true }]) {
    show("AAPL", {}, chosen);
    assert.ok(!kit.made.some((p) => p.onClick && /alone|All 22/.test(require_text(p.children))));
    assert.deepStrictEqual(kit.texts("score"), [...scores(answers.AAPL.record.all, 12), ...scores(answers.AAPL.tested.all, 499)]);
  }
  assert.ok(one("stock").endsWith("Only the 22 stocks in the table below have their forecasts saved and marked."));
  assert.deepStrictEqual([kit.texts("days"), kit.texts("tile").length], [[], 3]);
  show("CLSK", { tested: null });
  assert.deepStrictEqual([kit.texts("tested"), kit.texts("score")], [[], scores(answers.CLSK.record.all, 12)]);
});
check("how often a day closed green, by the chance given", () => {
  const bin = (from, n, came) => ({ from, n, said: from + 0.05, came });
  const score = (...bins) => ({ n: 1, said: 0.5, came: 0.5, better: 0, bins });
  assert.deepStrictEqual(lib.bySureness(score(bin(0.3, 1880, 0.344), bin(0, 12, 0)), score(bin(0.3, 4, 0.25), bin(0.9, 1, 1))), [
    { said: "0 to 10%", tested: "0% of 12", live: "" }, { said: "30 to 40%", tested: "34% of 1,880", live: "25% of 4" }, { said: "90 to 100%", tested: "", live: "100% of 1" }]);
  assert.deepStrictEqual([lib.bySureness(undefined, undefined), lib.bySureness(score(), undefined)], [[], []]);
  show("CLSK");
  const rows = lib.bySureness(answers.CLSK.tested.all.morning.green, answers.CLSK.record.all.morning.green);
  assert.deepStrictEqual(kit.texts("sureness"), rows.map((r) => [r.said, r.tested, r.live].filter(Boolean).join(" ")));
  const came = rows.map((r) => parseInt(r.tested, 10)).filter(Number.isFinite);
  assert.ok(came.length >= 8 && came.every((x, i) => i === 0 || x >= came[i - 1]) && came.at(-1) > 5 * came[0], `${came}`);               // the higher the chance, the more often it came
});
check("all stocks, the likeliest on top", () => {
  const order = (html) => kit.texts("row").map((r) => r.split(" ")[0]);
  const rows = answers.CLSK.stocks, sorted = (kind) => rows.map((r, i) => [r, i]).sort(([a, i], [b, j]) => b.next[kind] - a.next[kind] || i - j).map(([r]) => r.symbol);
  assert.deepStrictEqual(order(show("CLSK")), sorted("up5"));
  UPS.forEach((kind) => assert.deepStrictEqual(order(show("CLSK", {}, { "page 3": kind })), sorted(kind), kind));
  assert.notDeepStrictEqual(sorted("up5"), sorted("green"));
  assert.deepStrictEqual(rows, JSON.parse(fs.readFileSync(process.argv[3], "utf8")).CLSK.stocks);       // the answer itself stays as it was sent
  show("CLSK");
  [["Green", "green"], ["+5%", "up5"], ["+10%", "up10"]].forEach(([words, kind], i) => { button(words).onClick(); assert.deepStrictEqual(page.set[i], ["page 3", kind]); });
  const r = rows.find((x) => x.symbol === "CLSK"), cell = (k) => `${lib.chance(r.next[k])} ${lib.likelyBy(r.likely[k], sessions).replace("\u00a0", " ")}`;
  assert.strictEqual(kit.texts("row").find((t) => t.startsWith("CLSK ")), `CLSK $${r.close.toFixed(2)} ${UPS.map(cell).join(" ")} ${lib.chance(r.next.down5)}`);
  assert.deepStrictEqual([1, 2, null].map((x) => lib.likelyBy(x, sessions)), ["that day", "by Dec\u00a029", "no date"]);
  assert.ok(one("stocks").includes("The chance for Mon, Dec 28 alone, and the day by which it is more likely than not. A ticker shows that stock above. Stock Close Green +5% +10% -5% "));
});
check("before the open the table has each stock's price against the close", () => {
  show("before_open");
  assert.ok(one("stocks").includes(" Stock Close Before the open Green +5% +10% -5% "));
  const row = (s) => kit.texts("row").find((t) => t.startsWith(`${s} `)).split(" ")[2], gap = answers.before_open.stock.gap_pct;
  assert.deepStrictEqual([row("CLSK"), row("HUT")], [`${gap > 0 ? "+" : ""}${gap.toFixed(1)}%`, "none"]);
  show("open");
  assert.ok(one("stocks").includes(" Before the open ") && row("CLSK") === `${gap > 0 ? "+" : ""}${gap.toFixed(1)}%`);
  show("before_open", { stocks: answers.before_open.stocks.map((r) => ({ ...r, gap_pct: 0 })) });
  assert.strictEqual(row("CLSK"), "0.0%");
  for (const name of ["CLSK", "failed", "open_none"]) { show(name); assert.strictEqual(one("stocks").includes("Before the open"), name === "open_none", name); }
});
check("another stock by its ticker, or by the box", () => {
  show("CLSK");
  button("NVDA").onClick();
  assert.deepStrictEqual([page.set, page.scrolled, page.refetched, page.asked], [[["page 0", "NVDA"], ["page 1", "NVDA"]], [{ behavior: "smooth", block: "start" }], 0, ["CLSK"]]);
  const send = (typed, shown = "CLSK") => { show("CLSK", {}, { "page 0": typed, "page 1": shown }); let kept = 0; kit.made.find((p) => p.onSubmit).onSubmit({ preventDefault: () => { kept += 1; } }); return [kept, page.set, page.refetched, page.asked]; };
  assert.deepStrictEqual(send(" nvda "), [1, [["page 0", "NVDA"], ["page 1", "NVDA"]], 0, ["CLSK"]]);
  assert.deepStrictEqual(send("clsk"), [1, [["page 0", "CLSK"]], 1, ["CLSK"]]);                  // the stock already shown is asked for again, and so is its box
  assert.deepStrictEqual(page.again, [{ queryKey: ["average-line", "CLSK"] }]);
  send("nvda");
  assert.deepStrictEqual(page.again, []);
  assert.deepStrictEqual(send("NVDA", "NVDA"), [1, [["page 0", "NVDA"]], 1, ["NVDA"]]);
  assert.deepStrictEqual(send("  "), [1, [], 0, ["CLSK"]]);                                        // an empty box asks for nothing
  const box = kit.made.find((p) => p.type === "text");
  box.onChange({ target: { value: "nv" } });
  assert.deepStrictEqual([page.set, box.maxLength], [[["page 0", "nv"]], 7]);
});
check("loading, nothing yet, no such stock, and a request that failed", () => {
  const html = draw({ isLoading: true });
  assert.ok(/animate-pulse/.test(html) && kit.texts("nothing").length === 0);
  show("none");
  assert.strictEqual(one("nothing"), "Nothing has been worked out yet: the first forecasts are made after the next close. The page asks again within a minute. Try again");
  button("Try again").onClick();
  assert.deepStrictEqual(page.again, [{ queryKey: ["next-green"] }]);
  draw({ isError: true });
  assert.strictEqual(one("nothing"), "The forecasts could not be loaded. The page asks again within a minute. Try again");
  show("ZZZZ");
  assert.strictEqual(one("note"), "No daily prices for ZZZZ up to the last close.");
  assert.deepStrictEqual([kit.texts("tile"), kit.texts("chart"), kit.texts("row").length], [[], [], 22]);
  draw({ isError: true, data: answers.CLSK });
  assert.strictEqual(one("old"), "The last request failed. These are the figures from before it.");
  assert.strictEqual(kit.texts("tile").length, 3);
  const other = draw({ data: answers.CLSK, isPlaceholderData: true }, { "page 1": "NVDA" });
  assert.ok(plain(other).includes("Loading NVDA...") && other.includes("opacity-60"));
  const done = show("CLSK");
  assert.ok(!plain(done).includes("Loading") && !done.includes("opacity-60") && kit.texts("old").length === 0 && kit.texts("note").length === 0);
});
check("it promises nothing and sends nobody to buy", () => {
  const all = ["CLSK", "AAPL", "before_open", "not_traded", "failed", "open", "over", "first", "late", "started_late"].map((name) => plain(show(name))).join(" ");
  assert.ok(all.includes("Chances, not promises, and no advice to buy or sell."));
  const rest = all.replaceAll("no advice to buy or sell", "").toLowerCase();
  for (const word of ["buy", "sell", "bullish", "bearish", "should close green", "recommend", "guarantee", "undefined", "nan", "null", "\u2013", "\u2014"]) assert.ok(!new RegExp(`(^|[^a-z])${word}([^a-z]|$)`).test(rest), word);
});
check("where the hook asks, how often, and where the page is in the menus", () => {
  const { useNextGreen } = load(src("hooks", "use-next-green.ts"), { "@tanstack/react-query": { useQuery: (o) => o }, "@/lib/api": { apiFetch: (a) => a } });
  const q = useNextGreen("CLSK");
  assert.deepStrictEqual([q.queryKey, q.queryFn(), useNextGreen("A&B").queryFn()], [["next-green", "CLSK"], "/next-green?symbol=CLSK", "/next-green?symbol=A%26B"]);
  const every = (data, status = "success") => q.refetchInterval({ state: { data, status } }) / 60000;
  assert.deepStrictEqual([every({ ok: true, gap_from: null }), every({ ok: true, gap_from: "9:15" }), every({ ok: true, gap_from: "now" }), every({ ok: true, gap_from: "failed" }),
    every({ ok: false }), every(undefined, "pending"), every({ ok: true, gap_from: null }, "error")], [10, 10, 1, 1, 1, 1, 1]);
  assert.deepStrictEqual([q.staleTime, q.placeholderData(answers.CLSK) === answers.CLSK], [60000, true]);
  assert.deepStrictEqual([entries("components/layout/sidebar.tsx", "/next-green").length, entries("components/layout/command-palette.tsx", "/next-green").length], [1, 1]);
  assert.ok(entries("components/layout/sidebar.tsx", "/next-green")[0].includes('label: "Next Green Day"'));
});
console.log(`${n} checks passed`);
