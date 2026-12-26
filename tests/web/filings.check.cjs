// Checks the web's Filings and Halts page without a browser.
//   node filings.check.cjs <frontend dir> <answer.json>
// answer.json is what the server's own code answers (tests/test_web_filings.py writes it).
// Not covered: how the page is laid out, and a click in a browser (the boxes' handlers are called with what a click gives).
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, parts, entries, src } = require("./load.cjs")(process.argv[2]);
const answer = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const { renderToStaticMarkup } = fromFrontend("react-dom/server");

const lib = load(src("lib", "filings.ts"));
const page = { result: null, invalidated: [] };
const around = {
  "@/hooks/use-filings": { useFilings: () => page.result },
  "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: (what) => page.invalidated.push(what) }) },
};
const Page = load(src("app", "filings", "page.tsx"), around).default;
// The same page with its two choices, the stock and the box, set by the check: [stock, only alerts].
const choice = { is: ["", false], asked: 0, set: [] };
const Chosen = load(src("app", "filings", "page.tsx"), { ...around, react: { ...React, useState: () => {
  const which = choice.asked++ % 2;
  return [choice.is[which], (value) => choice.set.push([which, value])];
} } }).default;
const drawChosen = (data, stock, alertsOnly) => {
  page.result = { data, isLoading: false, isError: false };
  Object.assign(choice, { is: [stock, alertsOnly], asked: 0, set: [] });
  return renderToStaticMarkup(React.createElement(Chosen));
};
/** Every element of a drawn tree that `want` picks. */
function find(node, want) {
  if (Array.isArray(node)) return node.flatMap((n) => find(n, want));
  if (!node || typeof node !== "object" || !node.props) return [];
  return [...(want(node) ? [node] : []), ...find(node.props.children, want)];
}
const draw = (result) => { page.result = result; return renderToStaticMarkup(React.createElement(Page)); };
const whole = (data) => draw({ data, isLoading: false, isError: false });
const copy = (extra) => ({ ...JSON.parse(JSON.stringify(answer)), ...extra });

let n = 0;
function check(name, fn) {
  try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; }
  n += 1;
}

check("the server's answer: every filing with its stock, time, form, words and link", () => {
  const html = whole(answer);
  assert.deepStrictEqual(parts(html, "filing").map(plain), [
    "CLSK Nov 24, 17:10 S-3ASR filed to be able to sell shares or other securities (a shelf registration), in force at once Read it",
    "CLSK Nov 24, 17:00 10-K annual report Read it",
    "CLSK Nov 24, 16:10 8-K reported results Read it"]);
  const links = [...html.matchAll(/<a href="(https:[^"]*)"([^>]*)>/g)];
  assert.deepStrictEqual(links.map((m) => m[1]), answer.filings.map((f) => f.url));
  for (const m of links) assert.ok(m[2].includes('rel="noopener noreferrer"') && m[2].includes('target="_blank"'));
  assert.ok(plain(html).includes("3 shown"));
});

check("the halts: the stocks followed first, then what is halted now", () => {
  const rows = parts(whole(answer), "halt").map(plain);
  assert.deepStrictEqual(rows, [
    "CLSK Trading again Dec 24, 10:32 a volatility pause after a fast price move, usually five minutes resumed Dec 24, 10:37",
    "ZZZZ Halted Dec 24, 16:50 the exchange asked the company for more information no time to resume set",
    "YYYY Trading again Dec 24, 11:00 a volatility pause after a fast price move, usually five minutes resumed Dec 24, 11:05"]);
});

check("a halt of another year says which: Nasdaq's list has some that are years old", () => {
  const h = (symbol, halted_at, resumes_at = null) => ({ ...answer.halts.rows[1], symbol, halted_at, resumes_at, why: "asked" });
  const rows = [h("SVA", "2019-02-22T16:02:01-05:00"), h("MAGH", "2025-12-04T19:50:00-05:00"), h("MGN", "2026-12-14T19:50:00-05:00", "2027-01-12T09:30:00-05:00")];
  const drawn = (now) => parts(whole(copy({ now, halts: { ok: true, read_at: "x", rows } })), "halt").map((r) => plain(r).replace("Halted ", "").replace(" asked", ""));
  assert.deepStrictEqual(drawn("2026-12-26T18:06-05:00"), ["MGN Dec 14, 19:50 resumes Jan 12, 2027, 09:30", "MAGH Dec 4, 2025, 19:50 no time to resume set", "SVA Feb 22, 2019, 16:02 no time to resume set"]);
  assert.deepStrictEqual(drawn("2027-01-02T09:00-05:00")[0], "MGN Dec 14, 2026, 19:50 resumes Jan 12, 09:30");
  assert.deepStrictEqual(drawn(undefined)[2], "SVA Feb 22, 16:02 no time to resume set");      // a server that does not say what day it is
});

check("when the halts were read, and nothing of it when they were not", () => {
  assert.ok(plain(whole(answer)).includes("Trading halts Read Dec 26, 09:00. CLSK"));
  for (const halts of [{ ok: false, read_at: "2026-12-26T09:00:00-05:00", rows: [] }, { ok: true, read_at: "x", rows: [] }]) {
    assert.ok(!whole(copy({ halts })).includes('data-part="halts-read"'));
  }
});

check("halts that could not be read are not called none", () => {
  const html = plain(whole(copy({ halts: { ok: false, read_at: null, rows: [] } })));
  assert.ok(html.includes("The halts could not be read just now. This does not mean nothing is halted."));
  assert.ok(!html.includes("No halts listed"));
  assert.ok(plain(whole(copy({ halts: { ok: true, read_at: "x", rows: [] } }))).includes("No halts listed."));
});

check("a list that came incomplete says so, and is never called empty", () => {
  const halts = (more) => { const html = whole(copy({ halts: { ok: true, read_at: "x", total: 0, rows: [], whole: true, unread: [], ...more } }));
    return [parts(html, "halt").length, plain(html).includes("No halts listed."), plain(html).includes("The list came with fewer halts than it says it has, so one may be missing here."),
      (/Listed too, with a time that could not be read: ([^.]*)\./.exec(plain(html)) ?? [])[1]]; };
  assert.deepStrictEqual(halts({}), [0, true, false, undefined]);
  assert.deepStrictEqual(halts({ whole: false }), [0, false, true, undefined]);
  assert.deepStrictEqual(halts({ unread: ["CLSK", "ZZZ"] }), [0, false, false, "CLSK, ZZZ"]);
  assert.deepStrictEqual(halts({ whole: false, rows: answer.halts.rows, unread: Array.from({ length: 31 }, (_, i) => `Z${i}`) }),
    [3, false, true, `${Array.from({ length: 30 }, (_, i) => `Z${i}`).join(", ")} and more`]);
  assert.deepStrictEqual(halts({ whole: undefined, unread: "x" }), [0, true, false, undefined]);
  assert.deepStrictEqual([answer.halts.whole, answer.halts.unread], [true, []]);
});

check("a day with many halts shows thirty and says how many more", () => {
  const rows = Array.from({ length: 41 }, (_, i) => ({ ...answer.halts.rows[1], symbol: `Z${i}` }));
  const html = whole(copy({ halts: { ok: true, read_at: "x", rows } }));
  assert.strictEqual(parts(html, "halt").length, 30);
  assert.ok(plain(html).includes("and 11 more"));
});

check("a day when every stock is halted says how many the feed lists, not how many were sent", () => {
  const rows = Array.from({ length: 200 }, (_, i) => ({ ...answer.halts.rows[1], symbol: `Z${i}` }));
  assert.ok(plain(whole(copy({ halts: { ok: true, read_at: "x", total: 9002, rows } }))).includes("and 8972 more"));
  assert.ok(!/and \d+ more/.test(plain(whole(answer))));
});

check("what goes to Telegram, what is left out, and how far back", () => {
  const html = plain(whole(answer));
  assert.strictEqual(answer.days, 90);
  for (const line of ["told the SEC over the last 90 days", "While Auto-Alerts is on (on the Notifications page), Telegram gets every filing on CLSK.",
    "What comes while Auto-Alerts is off is not told later.", "every 6-K",
    "(Forms 3, 4, 5 and 144) and funds' holdings (13G) are left out", "The server sleeps from 16:45 to 4:00 and at weekends."]) assert.ok(html.includes(line), line);
  const month = copy({ days: 30, filings: [], read_at: { CLSK: "2026-12-26T09:00-05:00" } });
  assert.ok(plain(whole(month)).includes("over the last 30 days") && plain(whole(month)).includes("None of these in the last 30 days."));
});

check("the stock chosen and the box decide what is listed", () => {
  const more = copy({ followed: ["CLSK", "MARA"] });
  more.filings.push({ ...more.filings[0], id: "a", symbol: "MARA", form: "8-K", alerted: false }, { ...more.filings[0], id: "b", symbol: "MARA", form: "424B5", alerted: true });
  const listed = (stock, box) => parts(drawChosen(more, stock, box), "filing").map((r) => plain(r).split(" ")).map((w) => `${w[0]} ${w[4]}`);
  assert.deepStrictEqual(listed("", false), ["CLSK S-3ASR", "CLSK 10-K", "CLSK 8-K", "MARA 8-K", "MARA 424B5"]);
  assert.deepStrictEqual(listed("", true), ["CLSK S-3ASR", "CLSK 10-K", "CLSK 8-K", "MARA 424B5"]);
  assert.deepStrictEqual(listed("MARA", false), ["MARA 8-K", "MARA 424B5"]);
  assert.deepStrictEqual(listed("MARA", true), ["MARA 424B5"]);

  Object.assign(choice, { is: ["MARA", true], asked: 0, set: [] });
  const tree = Chosen();
  const [box] = find(tree, (e) => e.type === "input" && e.props.type === "checkbox");
  const [stocks] = find(tree, (e) => e.type === "select");
  assert.deepStrictEqual([box.props.checked, stocks.props.value], [true, "MARA"]);
  assert.deepStrictEqual(find(stocks, (e) => e.type === "option").map((o) => o.props.value), ["", "CLSK", "MARA"]);
  box.props.onChange({ target: { checked: false } });
  stocks.props.onChange({ target: { value: "CLSK" } });
  assert.deepStrictEqual(choice.set, [[1, false], [0, "CLSK"]]);
});

check("when the lists were read", () => {
  const read_at = { CLSK: "2026-12-26T09:55-05:00", MARA: "2026-12-26T09:41-05:00", HUT: "2026-12-26T09:50-05:00" };
  assert.strictEqual(lib.readWhen({ read_at }, ""), "Read between Dec 26, 09:41 and Dec 26, 09:55.");
  assert.strictEqual(lib.readWhen({ read_at }, "HUT"), "Read Dec 26, 09:50.");
  assert.strictEqual(lib.readWhen({ read_at: { CLSK: read_at.CLSK } }, ""), "Read Dec 26, 09:55.");
  for (const none of [{}, { read_at: null }, { read_at: "x" }, { read_at: { CLSK: 5 } }, { read_at: {} }]) {
    assert.strictEqual(lib.readWhen(none, ""), "");
    assert.strictEqual(lib.readWhen(none, "CLSK"), "");
  }
  assert.ok(plain(whole(answer)).includes("3 shown. Read Dec 26, 08:55."));
});

check("a stock that was not read is not said to have filed nothing", () => {
  const some = copy({ followed: ["CLSK", "MARA", "HUT", "IREN"], waiting: ["IREN"], unread: { HUT: "HTTP 500" },
    read_at: { CLSK: "2026-12-26T08:55-05:00", MARA: "2026-12-26T08:40-05:00" } });
  const said = (stock) => { const html = plain(drawChosen(some, stock, false)); return ["No filings read yet.", "None of these in the last 90 days."].filter((s) => html.includes(s)); };
  assert.deepStrictEqual([said("HUT"), said("IREN")], [["No filings read yet."], ["No filings read yet."]]);
  assert.deepStrictEqual([said("MARA"), said("CLSK"), said("")], [["None of these in the last 90 days."], [], []]);
  assert.ok(plain(drawChosen(some, "MARA", false)).includes("0 shown. Read Dec 26, 08:40."));       // its own time, not the others'
});

check("what is missing is said", () => {
  const html = plain(whole(copy({ waiting: ["MARA", "RIOT"], unread: { HUT: "HTTP 500", IREN: "HTTP 503" }, read_at: { IREN: "2026-12-26T08:30-05:00" },
    not_covered: ["SPY"], alerts_on: false })));
  for (const line of ["Not read yet since the server started: MARA, RIOT.", "Could not be read just now: HUT.",
    "Could not be read again, so newer filings may be missing: IREN (read Dec 26, 08:30).",
    "On the watchlist, but their filings are not read: SPY.", "switched off on the server"]) assert.ok(html.includes(line), line);
  const none = whole(answer);
  assert.ok(!none.includes('data-part="gap"') && !none.includes('data-part="off"'));
});

check("no filings yet, loading, a failure, and nothing", () => {
  assert.ok(plain(whole(copy({ filings: [], read_at: {} }))).includes("No filings read yet."));
  assert.strictEqual(parts(draw({ isLoading: true }), "filing").length, 0);
  assert.ok(plain(draw({ isError: true })).includes("Failed to load data. The page asks again every minute."));
  assert.ok(plain(draw({ data: undefined })).includes("No filings available."));
});

check("an answer of the wrong shape does not take the page down", () => {
  for (const spoiled of [{}, { filings: null, halts: null }, { filings: "x", halts: { ok: true, rows: 5 }, followed: 3, every_filing: null },
    { filings: [null, 3, { symbol: "A", at: 5, url: "javascript:alert(1)", what: "w", form: "8-K" }], unread: "x", waiting: "y" },
    { days: "x", read_at: 5, halts: { ok: true, total: "x", rows: [] } }, { read_at: [null], unread: null }]) {
    const html = whole(spoiled);
    assert.ok(!html.includes("javascript:"));
  }
});

check("times are the server's New York ones, whatever the reader's zone", () => {
  assert.strictEqual(lib.newYorkTime("2026-11-24T17:10-05:00"), "Nov 24, 17:10");
  assert.strictEqual(lib.newYorkTime("2026-07-04T09:05:30-04:00"), "Jul 4, 09:05");
  for (const bad of [null, undefined, "", "soon", 5, "2026-13-01T10:00-05:00", "2026-00-01T10:00-05:00"]) assert.strictEqual(lib.newYorkTime(bad), "");
});

check("only an address at the SEC becomes a link", () => {
  assert.strictEqual(lib.secLink("https://www.sec.gov/Archives/a.htm"), "https://www.sec.gov/Archives/a.htm");
  for (const bad of ["http://www.sec.gov/a", "https://www.sec.gov.evil.example/a", "javascript:alert(1)", null, 5]) assert.strictEqual(lib.secLink(bad), null);
});

check("choosing a stock, and only those that send an alert", () => {
  const f = [{ symbol: "A", alerted: true }, { symbol: "A", alerted: false }, { symbol: "B", alerted: true }];
  assert.deepStrictEqual(lib.chosen(f, "", false), f);
  assert.deepStrictEqual(lib.chosen(f, "A", false), [f[0], f[1]]);
  assert.deepStrictEqual(lib.chosen(f, "", true), [f[0], f[2]]);
  assert.deepStrictEqual(lib.chosen(f, "B", true), [f[2]]);
  assert.deepStrictEqual(lib.chosen(f, "C", false), []);
});

check("the order of halts does not depend on how they arrive, and the list is not changed", () => {
  const h = (symbol, followed, halted_now, halted_at) => ({ symbol, followed, halted_now, halted_at });
  const want = [h("A", true, true, "2"), h("B", true, false, "3"), h("C", false, true, "2"), h("D", false, true, "1"), h("E", false, false, "9")];
  const back = [...want].reverse();
  assert.deepStrictEqual(lib.byInterest(back), want);
  assert.strictEqual(back[0].symbol, "E");
  assert.deepStrictEqual(lib.byInterest([]), []);
});

check("the hook asks the server's address every minute", () => {
  const hook = load(src("hooks", "use-filings.ts"), {
    "@tanstack/react-query": { useQuery: (options) => options },
    "@/lib/api": { apiFetch: (address) => address },
  }).useFilings();
  assert.strictEqual(hook.queryFn(), "/filings");
  assert.strictEqual(hook.refetchInterval, 60000);
});

check("the switch for V-reversals only says that these alerts still come", () => {
  const said = /Still sent: ([^.]*)\./.exec(fs.readFileSync(src("app", "notifications", "page.tsx"), "utf8").replace(/\s+/g, " "));
  assert.ok(said && said[1].includes("company filings and trading halts"));
});

check("the page is in the menu and in the search", () => {
  assert.deepStrictEqual(entries("components/layout/sidebar.tsx", "/filings"), ['{ href: "/filings", label: "Filings and Halts", icon: FileText },']);
  assert.deepStrictEqual(entries("components/layout/command-palette.tsx", "/filings"), ['{ href: "/filings", label: "Filings and Halts" },']);
});

console.log(`${n} checks passed`);
