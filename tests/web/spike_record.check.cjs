// Checks what the Spike Watch page says of its failed breakouts and breakdowns, without a browser.
//   node spike_record.check.cjs <frontend dir> <cards.json>    (written by tests/test_web_spike_record.py with the server's own answers)
const fs = require("fs");
const assert = require("assert");
process.env.NEXT_PUBLIC_API_URL = "https://api.test";
const { fromFrontend, load, plain, noting, src } = require("./load.cjs")(process.argv[2]);
const { asked, cards } = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const { failedBreaks } = load(src("lib", "spike-record.ts"));

const kit = noting([]);
const queries = [], answers = {};
const nothing = () => null;
let address;
global.fetch = (url) => { address = new URL(url); return new Promise(() => {}); };      // no request leaves: it is noted, and answered from `answers`
const hooks = load(src("hooks", "use-spike-watch.ts"), {
  "@tanstack/react-query": { useQuery: (query) => { query.queryFn(); queries.push({ ...query, address: address.pathname + address.search }); const data = answers[address.pathname]; return { data, isLoading: !data, isError: false }; } },
});
const part = (name) => load(src("app", name, "page.tsx"), {
  "react/jsx-runtime": kit.runtime, "@/hooks/use-spike-watch": hooks,
  "next/link": { __esModule: true, default: ({ children, href }) => React.createElement("a", { href }, children) },
  "@/components/data/data-delay-banner": { DataDelayBanner: nothing }, "@/components/chop-badge": { ChopBadge: nothing },
  "@/components/scorecard/map-record-section": { MapRecordSection: nothing }, "@/components/scorecard/opening-trap-section": { OpeningTrapSection: nothing },
}).default;
const Page = part("spike-watch"), ScorecardPage = part("scorecard");
const event = { symbol: "CLSK", kind: "failed_breakdown", direction: "up", price: 9.1, time: "2026-12-24T15:00:00Z", detail: "back above yesterday's low" };
const watch = { events: [event], stretched: [], sympathy: [], data_ok: true, notes: [], market_open: true, as_of: "" };
const draw = (card, now = watch) => { answers["/scorecard"] = card; answers["/scanner/spike-watch"] = now; queries.length = 0; return plain(kit.draw(React.createElement(Page))); };
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

/** The sentence as it should stand: [share, closes, signal], the averages, and whether it is called a coin flip. */
const said = (signals, averages, flip) => "After a failed breakout the price should fall, after a failed breakdown it should rise. Since Nov 10, "
  + `${signals.map(([share, count, name]) => `${share}% of ${count} failed ${name}`).join(" and ")} had done so by the close of the same day. `
  + `Traded that way they made ${averages.join(" and ")} on average, before costs (0.2% assumed)${flip ? ": no better than a coin flip" : ""}.`;
const live = said([[50, 596, "breakouts"], [46, 639, "breakdowns"]], ["+0.10%", "-0.13%"], true);
const flip = (name) => failedBreaks(cards[name]).endsWith(", before costs (0.2% assumed): no better than a coin flip.");
check("the record as it is: a coin flip, in whatever order and among whatever else it comes", () => {
  for (const name of ["live", "turned", "amid"]) assert.strictEqual(failedBreaks(cards[name]), live, name);
  assert.strictEqual(failedBreaks({ ...cards.live, summary: [...cards.live.summary].reverse() }), live);
});
check("it counts the closes of the last 90 days, not the alerts", () => {
  assert.strictEqual(cards.with_open_and_old.summary.find((r) => r.kind === "failed_breakdown").alerts, 640);
  assert.strictEqual(failedBreaks(cards.with_open_and_old), live);
});
check("since the first day on record", () => assert.strictEqual(failedBreaks(cards.later), live.replace("Nov 10", "Nov 27")));
check("large counts are readable", () => assert.ok(failedBreaks(cards.many).includes("50% of 1,236 failed breakouts and 46% of 639 failed breakdowns had")));
check("a coin flip only when all it names are one, and no word beside better figures", () => {
  assert.deepStrictEqual(["live", "at_the_limits", "few"].filter((name) => !flip(name)), []);
  const without = { good: [[65, 65], ["+0.50%", "+0.50%"]], one: [[65, 50], ["+0.50%", "0.00%"]], other: [[50, 65], ["0.00%", "+0.50%"]], one_often_for_nothing: [[47, 57], ["-0.27%", "+0.17%"]],
    share_over: [[55, 55], ["+0.20%", "+0.20%"]], average_over: [[50, 50], ["+0.21%", "+0.21%"]], often_and_losing: [[65, 65], ["-0.80%", "-0.80%"]] };
  for (const [name, [shares, averages]] of Object.entries(without)) assert.strictEqual(failedBreaks(cards[name]), said([[shares[0], 400, "breakouts"], [shares[1], 400, "breakdowns"]], averages, false), name);
  assert.strictEqual(failedBreaks(cards.one_alone), said([[65, 400, "breakouts"]], ["+0.50%"], false));
});
check("too few closes say nothing", () => {
  assert.strictEqual(failedBreaks(cards.few), said([[40, 100, "breakdowns"]], ["-0.40%"], true));
  assert.deepStrictEqual([cards.too_few, cards.empty, cards.no_closes, undefined].map(failedBreaks), [null, null, null, null]);
});
const toScorecard = () => queries.filter((q) => q.address.startsWith("/scorecard"));
check("the page asks for 90 days as they stand, also while the scan loads", () => {
  for (const now of [watch, null]) { draw(cards.live, now); assert.deepStrictEqual(toScorecard().map((q) => q.address), [asked]); }
});
check("the Scorecard page asks for new results too, and each request has its own answer, kept for five minutes", () => {
  draw(cards.live);
  const [mine] = toScorecard();
  queries.length = 0; answers["/scorecard"] = undefined; kit.draw(React.createElement(ScorecardPage));
  hooks.useScorecard(90);
  assert.deepStrictEqual(queries.map((q) => q.address), ["/scorecard?days=30", "/scorecard?days=90"]);
  const all = [mine, ...queries];
  assert.strictEqual(new Set(all.map((q) => JSON.stringify(q.queryKey))).size, 3);
  for (const { address: _, queryFn, queryKey, ...rest } of all) assert.deepStrictEqual(rest, { staleTime: 300000 });
});
check("the Scorecard page says so when some alerts could not be read, and only then", () => {
  const page = (card) => { answers["/scorecard"] = card; return plain(kit.draw(React.createElement(ScorecardPage))); };
  const sentence = "Some alerts could not be read just now, so they are missing here. Try again in a minute.", none = "No alerts logged yet.";
  assert.ok(page(cards.unread).includes(sentence));
  assert.deepStrictEqual(kit.made.filter((p) => p.role === "alert").map((p) => p.className), ["text-xs text-amber-300/90"]);
  assert.ok(page(cards.none_read).includes(sentence) && !page(cards.none_read).includes(none));
  assert.ok(page(cards.empty).includes(`${none} Logging starts with the first market session after this feature was deployed; results fill in over the following days.`) && !page(cards.empty).includes(sentence));
  for (const card of [cards.live, { ...cards.live, whole: undefined }]) assert.ok(page(card).includes("alerts since 2026-11-10") && !kit.made.some((p) => p.role === "alert"));
});
check("on the page it stands in the part that lists them, above the list, for all to see", () => {
  const text = draw(cards.live);
  const [title, record, listed, next] = ["Reversals (1)", live, "back above yesterday's low", "Sympathy (0)"].map((part) => { assert.strictEqual(text.split(part).length, 2, part); return text.indexOf(part); });
  assert.ok(title < record && record < listed && listed < next);
  assert.deepStrictEqual(kit.texts("record"), [live]);
  const classes = (part) => kit.made.filter((p) => p["data-part"] === part).map((p) => p.className);
  assert.deepStrictEqual([classes("record"), classes("about")], [["text-xs text-amber-300/90"], ["rounded-lg border bg-zinc-900/40 p-3 text-xs text-zinc-500"]]);
});
check("in the evening, and with nothing listed, it is there too", () => {
  for (const now of [{ ...watch, market_open: false }, { ...watch, events: [] }, { ...watch, events: [], market_open: false }]) { draw(cards.live, now); assert.deepStrictEqual(kit.texts("record"), [live]); }
});
check("the note at the end holds for every detector, whatever has arrived", () => {
  const note = "None of the detectors on this page has proved itself yet, and none of them sends alerts. Spikes and reversals that the server finds while the market is open are logged to the Scorecard , which measures what the price did afterwards, so you can see which of them are worth acting on. This is a screen, not advice.";
  for (const [card, now] of [[cards.live, watch], [cards.good, watch], [cards.few, watch], [undefined, watch], [cards.empty, watch], [cards.live, null], [undefined, null]]) {
    const text = draw(card, now);
    assert.deepStrictEqual(kit.texts("about"), [note]);
    assert.ok(text.endsWith(note) && !/unproven/.test(text));
    assert.ok(kit.made.some((p) => p.href === "/scorecard" && p.children === "Scorecard"));
    assert.strictEqual(kit.texts("record").length, now && failedBreaks(card) ? 1 : 0);
  }
});
check("an answer that is not whole says nothing, and does not take the page down", () => {
  const eod = cards.live.summary.find((r) => r.kind === "failed_breakdown").eod;
  const only = (part) => ({ ...cards.live, summary: [{ kind: "failed_breakdown", direction: "up", alerts: 640, eod: part }] });
  const broken = { nothing: {}, "no summary": { ...cards.live, summary: undefined }, "a null summary": { ...cards.live, summary: null }, "a summary that is no list": { ...cards.live, summary: {} }, "a null row": { ...cards.live, summary: [null] }, "no date": { ...cards.live, first_date: "" }, "a date that is none": { ...cards.live, first_date: null },
    "no close": only(undefined), "a null close": only(null), "no share": only({ ...eod, win_pct: null }), "no average": only({ ...eod, avg_pct: null }), "a share that is a text": only({ ...eod, win_pct: "46" }), "no count": only({ ...eod, n: undefined }), "a count that is a text": only({ ...eod, n: "639" }) };
  assert.strictEqual(failedBreaks(only(eod)), said([[46, 639, "breakdowns"]], ["-0.13%"], true));
  for (const [what, card] of Object.entries(broken)) {
    assert.strictEqual(failedBreaks(card), null, what);
    assert.ok(draw(card).includes("Reversals (1)"), what);
  }
});
console.log(`${n} checks passed`);
