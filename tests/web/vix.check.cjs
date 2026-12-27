// Checks the web's two cards on the size of the next day (the expected S&P range and the VIX) without a browser.
//   node vix.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_vix.py from the server's own code)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const { renderToStaticMarkup } = fromFrontend("react-dom/server");
const jsx = fromFrontend("react/jsx-runtime");
const lib = load(src("lib", "vix.ts"));

const page = { vix: null, stock: null, asked: [], typed: [], states: 0, set: [], made: [], again: [] };
const noted = (make) => (type, props, key) => { page.made.push({ type, props }); return make(type, props, key); };
const cards = load(src("components", "market", "vix-cards.tsx"), {
  react: { ...React, useState: (first) => { const i = page.states++; return [page.typed[i] ?? first, (v) => page.set.push([i, v])]; } },
  "react/jsx-runtime": { ...jsx, jsx: noted(jsx.jsx), jsxs: noted(jsx.jsxs) },
  "@/hooks/use-vix": { useVix: () => page.vix, useVixStock: (s) => { page.asked.push(s); return page.stock; } },
  "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: (what) => page.again.push(what) }) },
});
const draw = (vix, stock = { data: answers.CLSK }, typed = []) => {
  Object.assign(page, { vix, stock, typed, asked: [], states: 0, set: [], made: [], again: [] });
  return renderToStaticMarkup(React.createElement(cards.VixCards));
};
const whole = (range = {}, size = {}, stock, typed) =>
  draw({ data: { ...answers.vix, range: { ...answers.vix.range, ...range }, size: { ...answers.vix.size, ...size } } }, stock, typed);
/** The text of each part with this name. */
const said = (html, name) => [...html.matchAll(new RegExp(`<(\\w+)[^>]*data-part="${name}"[^>]*>(.*?)</\\1>`, "gs"))].map((m) => plain(m[2]));
const one = (html, name) => { const all = said(html, name); assert.strictEqual(all.length, 1, `${all.length} parts named ${name}`); return all[0]; };
const record = (extra) => ({ record: { ...answers.vix.range.record, ...extra } });
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("the range says what the server sent", () => {
  const html = whole();
  assert.strictEqual(one(html, "for"), "for Monday, Dec 28");
  assert.strictEqual(one(html, "figures"), "2,214 to 2,250");
  assert.strictEqual(one(html, "around"), "18 points or 0.82% each side of 2,232.04, the close of Dec 24. SPY: $221.37 to $225.03.");
  assert.strictEqual(one(html, "record"), "70% of 958 sessions since Apr 25, 2023 closed inside their range, 71% of the 191 Mondays. "
    + "Inside one and a half times the range: 88%. Inside twice the range: 97%. The worst miss: +1.87% on Aug 30, 2024, 2.9 times the range.");
  assert.deepStrictEqual(said(html, "over"), []);
  assert.ok(plain(html).includes("The move the one-day VIX expects from close to close (13.01 on Dec 24). It says how far, not which way."));
});
check("before the S&P's own close is out", () => {
  const html = whole({ close: null, points: null, low: null, high: null, spy: null });
  assert.strictEqual(one(html, "figures"), "0.82% either way");
  assert.strictEqual(one(html, "around"), "Around the close of Dec 24, which Cboe publishes later in the evening.");
});
check("a range whose session has closed says so, and is dimmed", () => {
  const html = whole({ over: true });
  assert.ok(one(html, "over").startsWith("That session has closed. The next range comes once Cboe has published"));
  const figures = (h) => /<p class="([^"]*)" data-part="figures"/.exec(h)[1];
  assert.ok(figures(html).includes("text-zinc-500") && !figures(html).includes("text-zinc-100") && figures(whole()).includes("text-zinc-100"));
});
check("no calendar, no weekday, no record", () => {
  assert.strictEqual(one(whole({ for_day: null }), "for"), "for the next session");
  assert.ok(!one(whole({ for_day: null }), "record").includes("of the"));
  assert.ok(!one(whole(record({ weekday_pct: null })), "record").includes("Monday"));
  assert.ok(!one(whole(record({ worst: null })), "record").includes("worst"));
  const none = whole({ ...record({ days: 0, from: null, to: null, inside_pct: null }), recent: [] });
  assert.deepStrictEqual([said(none, "record"), said(none, "recent"), said(none, "day"), none.includes("<svg")], [[], [], [], false]);
  assert.ok(plain(none).includes("No session to count yet."));
});
check("the strip: a column a session, oldest on the left, each dot where its change belongs", () => {
  const html = whole();
  const recent = answers.vix.range.recent;
  assert.strictEqual(one(html, "recent"), `The last 20 sessions: ${recent.filter((d) => d.inside).length} inside, ${recent.filter((d) => !d.inside).length} outside.`);
  const groups = [...html.matchAll(/<g data-day="([^"]+)">(.*?)<\/g>/gs)].map(([, day, g]) => {
    const bar = /<rect x="([\d.]+)" width="7" y="([\d.]+)" height="([\d.]+)"/.exec(g), dot = /<circle cx="([\d.]+)" cy="([\d.]+)" r="2.8" class="([^"]+)"/.exec(g);
    return { day, title: plain(/<title>(.*?)<\/title>/.exec(g)[1]), x: +bar[1], top: +bar[2], tall: +bar[3], cx: +dot[1], cy: +dot[2], color: dot[3] };
  });
  assert.deepStrictEqual(groups.map((g) => g.day), recent.map((d) => d.day).reverse());
  const most = Math.max(...recent.map((d) => Math.max(d.expected_pct, Math.abs(d.move_pct))));
  groups.forEach((g, i) => {
    const d = recent[recent.length - 1 - i];
    const at = (pct) => 45 - (pct / most) * 40;
    assert.ok(Math.abs(g.top - at(d.expected_pct)) < 1e-6 && Math.abs(g.top + g.tall - at(-d.expected_pct)) < 1e-6, `${d.day}: its bar`);
    assert.ok(Math.abs(g.cy - at(d.move_pct)) < 1e-6 && Math.abs(g.cx - (g.x + 3.5)) < 1e-6, `${d.day}: its dot`);
    assert.strictEqual(g.color, d.inside ? "fill-cyan-400" : "fill-amber-400");
    assert.ok(g.cy >= 4 && g.cy <= 86 && g.top >= 4, `${d.day}: inside the picture`);
    if (Math.abs(Math.abs(d.move_pct) - d.expected_pct) > 0.02) assert.strictEqual(g.cy > g.top && g.cy < g.top + g.tall, d.inside, `${d.day}: on its side of the bar`);
  });
  assert.strictEqual(groups[19].title, "Dec 24: 0.86% expected either way, +1.13% came");
  assert.strictEqual(one(html, "key"), "range expected closed inside closed outside");
  // each mark in the key has the colour of what it names in the picture
  const marks = [...html.matchAll(/<span class="inline-block rounded-full ([^"]*)"><\/span>([^<]*)</g)].map((m) => [m[1].split(" ").at(-1).slice(3), m[2]]);
  assert.deepStrictEqual(marks, [["zinc-700", "range expected"], ["cyan-400", "closed inside"], ["amber-400", "closed outside"]]);
  assert.ok(html.includes('class="fill-zinc-700"'));
  assert.deepStrictEqual(said(html, "day").slice(0, 3), ["Dec 24 0.86% +1.13% no", "Dec 23 0.83% +0.78% yes", "Dec 22 1.06% -0.86% yes"]);
  assert.strictEqual(said(html, "day").length, 20);
});
check("a change as large as the range at two decimals shows a third", () => {
  const day = (expected_pct, move_pct, inside) => ({ day: "2026-12-23", expected_pct, move_pct, inside });
  const close = [day(0.8204, 0.8231, false), day(1.4621, -1.4589, true), day(0.8204, 0.8301, false), day(0.7, 0, true)];
  const html = whole({ recent: close });
  assert.deepStrictEqual(said(html, "day"), ["Dec 23 0.820% +0.823% no", "Dec 23 1.462% -1.459% yes", "Dec 23 0.82% +0.83% no", "Dec 23 0.70% 0.00% yes"]);
  assert.ok(html.includes("Dec 23: 0.820% expected either way, +0.823% came"));
});
check("the zones, with the one of now marked", () => {
  const html = whole();
  assert.strictEqual(one(html, "vix"), "VIX 16.47 at the close of Dec 24");
  assert.strictEqual(one(html, "now"), "After evenings with the VIX 16 to 20, as now, a typical S&P day was 0.62% up or down.");
  assert.deepStrictEqual(said(html, "zone"), ["under 16 0.42% 19% 49% 100%", "16 to 20 now 0.62% 36% 52% 67%", "20 to 25 0.75% 44% 51% 56%",
    "25 to 30 0.91% 55% 53% 46%", "30 and over 1.41% 70% 50% 29%"]);
  assert.ok(plain(html).includes("VIX the evening before Typical day Over 0.84% Closed higher Same swing"));
  assert.ok(one(html, "reading").startsWith("3,899 sessions since Jan 16, 2012. Typical is the middle one of their sizes."));
  assert.ok(one(html, "reading").endsWith("the share that closed higher hardly changes (any day 51%)."));
  const wild = whole({}, { zone: 4, vix: 41.5 });
  assert.strictEqual(one(wild, "vix"), "VIX 41.50 at the close of Dec 24");
  assert.ok(one(wild, "now").includes("the VIX 30 and over, as now, a typical S&P day was 1.41%"));
  assert.deepStrictEqual(said(wild, "zone").map((z) => z.includes("now")), [false, false, false, false, true]);
  const lit = (h) => [...h.matchAll(/<tr class="([^"]*)" data-part="zone"/g)].map((m) => m[1].includes("text-zinc-100"));
  assert.deepStrictEqual([lit(html), lit(wild)], [[false, true, false, false, false], [false, false, false, false, true]]);
  const few = whole({}, { zones: answers.vix.size.zones.map((z) => ({ ...z, typical_pct: null, size_pct: null, large_pct: null, up_pct: null })) });
  assert.strictEqual(said(few, "zone")[2], "20 to 25 n/a n/a n/a n/a");
});
check("after the close, until Cboe's file is out, the evening before is not called now", () => {
  const html = whole({}, { behind: true });
  assert.strictEqual(one(html, "vix"), "VIX 16.47 at the close of Dec 24; the last session's is not out yet");
  assert.strictEqual(one(html, "now"), "After evenings with the VIX 16 to 20, as on Dec 24, a typical S&P day was 0.62% up or down.");
  assert.strictEqual(said(html, "zone")[1], "16 to 20 Dec 24 0.62% 36% 52% 67%");
  assert.ok(!/\bnow\b/.test(plain(html.split('data-part="stock"')[0])));
});
check("a stock the VIX says nothing about", () => {
  assert.deepStrictEqual(lib.stockLines(answers.CLSK), [
    "The VIX says nothing sure about the size of CLSK's days: typically 3.5% after evenings with it under 16, 3.5% with it 25 to 30.",       // five days at 30 and over: too few to name
    "Its own 20 days to Dec 24 moved 5.4% a day on average, up or down: the wildest fifth of the days since Jan 21, 2022. The day after such a stretch was typically 4.3%, after its calmest 2.6%. That says a little about the next day.",
    "To swing by as much money as on its calmest days, a position would be 60% as large by its own 20 days to Dec 24."]);
  assert.deepStrictEqual(said(whole(), "stock-lines"), [lib.stockLines(answers.CLSK).join(" ")]);
  assert.deepStrictEqual(page.asked, ["CLSK"]);                       // the stock the page opens with
});
check("the size of a position by each measure that says anything, the better one first", () => {
  const last = (extra) => lib.stockLines({ ...answers.NVDA, ...extra }).at(-1);
  const would = (rest) => `To swing by as much money as on its calmest days, a position would be ${rest}.`;
  assert.strictEqual(last({}), would("76% as large by the VIX of Dec 24 and 82% as large by its own 20 days to Dec 24"));                 // 0.25 against 0.10
  assert.strictEqual(last({ vix_says: 0.2, own_says: 0.4 }), would("82% as large by its own 20 days to Dec 24 and 76% as large by the VIX of Dec 24"));
  // a calm VIX over a stock in a wild spell of its own: both are said, and nothing is called calm
  assert.strictEqual(last({ zone: 0 }), would("100% as large by the VIX of Dec 24 and 82% as large by its own 20 days to Dec 24"));
  assert.strictEqual(last({ own_word: "nothing" }), would("76% as large by the VIX of Dec 24"));
  assert.strictEqual(last({ vix_word: "nothing", vix_says: 0.3 }), would("82% as large by its own 20 days to Dec 24"));         // the larger figure can be the one that is chance
  assert.strictEqual(last({ vix_word: "nothing", own_word: "nothing" }), "Neither is a guide here: its typical day was 1.5%, up or down, whatever came before.");
  // the two can be of different days, and an open page can be older than both: each names its own
  assert.strictEqual(last({ vix_day: "2026-12-23", day: "2026-12-22" }), would("76% as large by the VIX of Dec 23 and 82% as large by its own 20 days to Dec 22"));
  assert.ok(lib.stockLines({ ...answers.NVDA, vix_day: "2026-12-23", day: "2026-12-22" })[1].startsWith("Its own 20 days to Dec 22 moved "));
  const over = answers.NVDA.by_vix.map((g, i) => (i === 1 ? { ...g, size_pct: 108 } : g));                                // calmer than the calm zone: no more than a whole one
  assert.strictEqual(last({ by_vix: over, own_word: "nothing" }), would("100% as large by the VIX of Dec 24"));
  const wild = lib.stockLines({ ...answers.NVDA, zone: 4, own_word: "nothing" });       // five such days: no size, and the wildest zone with enough is named
  assert.strictEqual(wild.length, 2);
  assert.ok(wild[0].endsWith("typically 1.2% after evenings with it under 16, 2.3% with it 25 to 30."), wild[0]);
  assert.ok(wild[1].endsWith("That says nothing sure about the next day."), wild[1]);
});
check("no line sends anyone to buy or sell, or says which way", () => {
  const all = [whole(), ...["CLSK", "NVDA"].map((s) => lib.stockLines(answers[s]).join(" "))].map(plain).join(" ").toLowerCase();
  for (const word of ["buy", "sell", "bullish", "bearish", "should", "recommend"]) assert.ok(!all.includes(word), word);
});
check("another stock is asked for when the form is sent", () => {
  whole({}, {}, { data: answers.CLSK }, [" nvda "]);
  const [form] = page.made.filter((m) => m.type === "form"), [box] = page.made.filter((m) => m.type === "input");
  box.props.onChange({ target: { value: "nv" } });
  assert.deepStrictEqual(page.set, [[0, "nv"]]);
  let stopped = 0;
  form.props.onSubmit({ preventDefault: () => { stopped += 1; } });
  assert.deepStrictEqual([page.set[1], stopped], [[1, "NVDA"], 1]);
  assert.strictEqual(box.props.value, " nvda ");
  // the stock already shown is asked for again; an emptied box asks for nothing
  let again = 0;
  for (const [typed, shown, asked] of [["clsk ", "CLSK", 1], ["", "", 1], ["", "CLSK", 1]]) {
    whole({}, {}, { data: answers.CLSK, refetch: () => { again += 1; } }, [typed, shown]);
    page.made.find((m) => m.type === "form").props.onSubmit({ preventDefault: () => {} });
    assert.strictEqual(again, asked, `"${typed}" over "${shown}"`);
    assert.deepStrictEqual(page.set, typed === "" && shown ? [[1, ""]] : []);
  }
  whole({}, {}, { data: answers.NVDA }, ["NVDA", "NVDA"]);
  assert.deepStrictEqual(page.asked, ["NVDA"]);
});
check("a stock that is loading, refused or not there", () => {
  const under = (stock, typed) => plain(/data-part="stock">.*?<\/form>(.*?)<\/div>/s.exec(whole({}, {}, stock, typed))[1]);
  assert.strictEqual(under({ data: { symbol: "X", ok: false, note: "No daily prices for X." } }), "No daily prices for X.");
  assert.strictEqual(under({ isError: true }), "CLSK could not be read just now. Press Show to ask again.");
  assert.ok(/animate-pulse/.test(whole({}, {}, { isLoading: true })) && !/animate-pulse/.test(whole()));
  assert.ok(under({ data: undefined }, ["", ""]) === "" && !/animate-pulse/.test(whole({}, {}, { data: undefined }, ["", ""])));
});
check("one part or both missing: said, with a way to ask again, and the rest stays", () => {
  const notes = [[{ range: null }, "The expected range could not"], [{ size: null }, "The VIX could not"], [{ range: null, size: null }, "The VIX and the expected range could not"]];
  for (const [gone, words] of notes) {
    const html = draw({ data: { ...answers.vix, ...gone } });
    assert.ok(one(html, "vix-unread").startsWith(words), words);
    assert.deepStrictEqual([html.includes('data-part="range"'), html.includes('data-part="size"')], [!("range" in gone), !("size" in gone)]);
  }
  page.made.find((m) => m.type === "button" && m.props.onClick).props.onClick();
  assert.deepStrictEqual(page.again, [{ queryKey: ["vix"] }]);
  const failed = draw({ isError: true, data: answers.vix });             // the failure, not the answer that came before it
  assert.ok(one(failed, "vix-unread").startsWith("The VIX and the expected range could not") && !failed.includes('data-part="vix-cards"'));
  assert.deepStrictEqual(said(whole(), "vix-unread"), []);
  const loading = draw({ isLoading: true });
  assert.ok(loading.includes("animate-pulse") && !loading.includes("could not"));
});
check("figures sent as something else do not take the page down", () => {
  const html = whole({ recent: "x", points: "52", pct: null, spy: null }, { zones: null, vix: "high" });
  assert.ok(html.includes("n/a") && !html.includes("NaN") && !html.includes("undefined"));
  assert.deepStrictEqual([lib.num("7"), lib.num(NaN), lib.percent(undefined), lib.signed(null), lib.weekday("soon"), lib.shortDate(5)], ["n/a", "n/a", "n/a", "n/a", "", ""]);
  assert.deepStrictEqual([lib.signed(0.5), lib.signed(-0.5), lib.num(1234.5, 1), lib.percent(0.7049, 2)], ["+0.50%", "-0.50%", "1,234.5", "0.70%"]);
  assert.deepStrictEqual([0, -0, 0.004, -0.004].map((x) => lib.signed(x)), ["0.00%", "0.00%", "0.00%", "0.00%"]);
});
check("a day does not move with the viewer's clock", () => {
  assert.deepStrictEqual([lib.weekday("2026-12-28"), lib.shortDate("2026-12-28"), lib.shortDate("2023-04-25", true)], ["Monday", "Dec 28", "Apr 25, 2023"]);
});
check("where the hooks ask, and how often", () => {
  const hooks = load(src("hooks", "use-vix.ts"), { "@tanstack/react-query": { useQuery: (o) => o }, "@/lib/api": { apiFetch: (a) => a } });
  const q = hooks.useVix(), s = hooks.useVixStock("BRK.B");
  assert.deepStrictEqual([q.queryFn(), s.queryFn(), hooks.useVixStock("A/B").queryFn()], ["/market/vix", "/market/vix/BRK.B", "/market/vix/A%2FB"]);
  assert.deepStrictEqual([q.queryKey, s.queryKey, s.enabled, hooks.useVixStock("").enabled], [["vix"], ["vix", "BRK.B"], true, false]);
  assert.deepStrictEqual([{ ok: true }, { ok: false }, undefined].map((data) => q.refetchInterval({ state: { data } }) / 60000), [10, 2, 2]);
  assert.strictEqual(q.refetchInterval({ state: { data: { ok: true }, status: "error" } }) / 60000, 2);
  assert.deepStrictEqual([{ ok: true }, { ok: false }, undefined].map((data) => s.staleTime({ state: { data } }) / 60000), [30, 1, 1]);
  assert.strictEqual(s.refetchInterval / 60000, 10);                  // a page left open gets the evening's figures too
});
console.log(`${n} checks passed`);
