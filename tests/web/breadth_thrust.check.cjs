// Checks the breadth thrust on the web's Index Outlook page without a browser.
//   node breadth_thrust.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_breadth_thrust.py from the server's own code)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, noting, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");

const kit = noting([]);
const asked = { options: null, result: null, again: [] };
const hook = load(src("hooks", "use-breadth-thrust.ts"), {
  "@tanstack/react-query": { useQuery: (options) => { asked.options = options; return asked.result; } },
  "@/lib/api": { apiFetch: (path) => path },
});
const { BreadthThrustCard } = load(src("components", "market", "breadth-thrust-card.tsx"), {
  "react/jsx-runtime": kit.runtime, "@/hooks/use-breadth-thrust": hook,
  "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: (what) => asked.again.push(what) }) },
});
const draw = (result) => { asked.result = { isLoading: false, ...result }; return kit.draw(React.createElement(BreadthThrustCard)); };
const show = (name, extra = {}, now = {}) => draw({ data: { ...answers[name], ...extra, now: answers[name].now && { ...answers[name].now, ...now } } });
const one = (name) => { const all = kit.texts(name); assert.strictEqual(all.length, 1, `${all.length} parts named ${name}`); return all[0]; };
/** What the card says of where it stands, sentence by sentence. */
const said = (name, extra, now) => { show(name, extra, now); return [one("status"), ...kit.texts("stands"), ...kit.texts("doubt"), ...kit.texts("behind")]; };
const signed = (v) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
const OFF = "The app's count can be a point off the exchange's, so see whether others report the signal.";
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("it asks the server for it, and sooner again while something is missing", () => {
  show("armed");
  const { queryFn, queryKey, refetchInterval } = asked.options;
  assert.deepStrictEqual([queryFn(), queryKey], ["/market/breadth-thrust", ["breadth-thrust"]]);
  const minutes = (status, data) => refetchInterval({ state: { status, data } }) / 60000;
  assert.deepStrictEqual(["armed", "fired", "never"].map((name) => minutes("success", answers[name])), [10, 10, 10]);
  assert.deepStrictEqual(["first", "behind", "lost", "unread"].map((name) => minutes("success", answers[name])), [1, 1, 1, 1]);
  assert.deepStrictEqual([minutes("error", answers.armed), minutes("error"), minutes("pending")], [1, 1, 1]);
});
check("while it can fire: until when, what that takes, and how often it comes", () => {
  assert.deepStrictEqual(said("armed"), ["can fire, 3 sessions left",
    "It was last under 40% on Dec 15, and fires if it gets over 61.5% by Wednesday, Dec 30.",
    "That takes about 64% of the stocks rising on each of the 3 sessions left, or about 71% on Monday alone.",
    "From 2000 to 2020 any 3 sessions in a row were strong enough for that 23% of the time, and a single one 14%."]);
  assert.strictEqual(one("average"), "59.3%");
  const { up, down } = answers.armed.now;
  assert.strictEqual(one("what"), `of the NYSE's stocks rose, averaged over about ten sessions to Dec 24. That day ${up} rose and ${down} fell.`);
  show("armed", {}, { up: 2040, down: 1558 });
  assert.ok(one("what").endsWith("That day 2,040 rose and 1,558 fell."));
});
check("on a day under the line, and while one session alone cannot do it", () => {
  const { needs_pct } = answers.low.now;
  assert.deepStrictEqual(said("low"), ["can fire, 10 sessions left", "It is under 40%, and fires if it gets over 61.5% by Monday, Jan 11.",
    `That takes about ${Math.round(needs_pct)}% of the stocks rising on each of the 10 sessions left.`, "From 2000 to 2020 any 10 sessions in a row were strong enough for that 2% of the time."]);
  assert.ok(needs_pct > 62 && needs_pct < 70);
  assert.ok(said("far")[1].startsWith("It was last under 40% on Dec 23, and fires if it gets over 61.5% by Friday, Jan 8."));
});
check("with one session left", () => {
  assert.deepStrictEqual(said("last"), ["can fire, 1 session left", "It was last under 40% on Dec 15, and fires if it gets over 61.5% by Wednesday, Dec 30.",
    "That takes about 68% of the stocks rising on Wednesday, the last session left.", "From 2000 to 2020 a single session was strong enough for that 18% of the time."]);
  assert.ok(said("last", {}, { chance_pct: 0 })[3].endsWith("strong enough for that less than 1% of the time."));
  assert.ok(said("last", {}, { chance_pct: 1 })[3].endsWith("strong enough for that 1% of the time."));
  assert.ok(said("armed", {}, { next_chance_pct: 0 })[3].endsWith("23% of the time, and a single one less than 1%."));
});
check("while the exchange's calendar cannot be read, no day is named that is not known", () => {
  assert.deepStrictEqual([answers.lost.next, answers.lost.until, answers.lost.waiting], [null, null, null]);
  assert.deepStrictEqual(said("lost").slice(1, 3), ["It was last under 40% on Dec 15, and fires if it gets over 61.5% within 3 sessions.",
    "That takes about 64% of the stocks rising on each of the 3 sessions left, or about 71% on the next session alone."]);
  assert.strictEqual(kit.texts("behind").length, 0);
  assert.strictEqual(said("last", { next: null, until: null })[2], "That takes about 68% of the stocks rising on the next session, the last session left.");
});
check("too close to call: from where to where, and that the exchange's count decides", () => {
  const got = said("close");
  assert.strictEqual(got[0], "can fire, 1 session left");
  assert.strictEqual(got.at(-1), `Too close to call: from 38.5% on Dec 15 to 60.9% on Dec 29. ${OFF}`);
  assert.strictEqual(got.length, 5);
  assert.ok(said("close", { margin_pct: 1.5 }).at(-1).endsWith("The app's count can be 1.5 points off the exchange's, so see whether others report the signal."));
  for (const name of Object.keys(answers)) if (!["first", "unread", "close", "edge", "missed", "thin"].includes(name)) { show(name); assert.strictEqual(kit.texts("doubt").length, 0, name); }
  // once its ten sessions are over that is what there is to say
  assert.deepStrictEqual(said("missed"), ["too close to call", "By the app's count it did not fire, and the next one takes a fall under 40% first.",
    `Too close to call: from 38.5% on Dec 15 to 60.9% on Dec 29. ${OFF}`]);
});
check("an average just under the line does not look as if it were on it", () => {
  assert.strictEqual(answers.edge.now.average_pct, 61.46);
  assert.ok(said("edge").at(-1).startsWith("Too close to call: from 38.5% on Dec 15 to 61.46% on Dec 29."));
  assert.deepStrictEqual([one("average"), kit.texts("day")[0].split(" ").at(-1)], ["61.46%", "61.46%"]);
  const html = show("edge");
  assert.ok(html.includes("and 61.46% on Dec 29") && html.includes("Dec 29: average 61.46%."));
  assert.ok(said("fired", {}, { fired: { ...answers.fired.now.fired, average_pct: 61.52, low: { day: "2026-12-15", average_pct: 39.97 } } })[1].includes("from 39.97% on Dec 15 to 61.52% in"));
  assert.ok(said("lapsed", {}, { best: { day: "2026-12-23", average_pct: 40.04 } })[1].includes("(40.04% at best"));
});
check("it fired", () => {
  assert.deepStrictEqual(said("fired"), ["fired on Dec 29", "It fired on Dec 29: from 38.5% on Dec 15 to 63.0% in 9 sessions.",
    "What it speaks of is the S&P 500 in the months after, not the next days."]);
  assert.strictEqual(said("thin").at(-1), `It fired by less than a point. ${OFF}`);
  // it can have gone on rising: then the count hardly decides
  assert.deepStrictEqual([said("rose")[1], said("rose").length], ["It fired on Dec 29: from 38.5% on Dec 15 to 62.0% in 9 sessions.", 3]);
});
check("when it cannot: what came of the last fall, and what the next one needs", () => {
  const again = "The next one takes a fall under 40% first.";
  assert.deepStrictEqual(said("over"), ["no signal", "It was last under 40% on Dec 16 and can no longer get over 61.5% within ten sessions (50.0% at best, on Dec 18).", again]);
  assert.deepStrictEqual(said("lapsed"), ["no signal", "It was last under 40% on Dec 14 and did not get over 61.5% within ten sessions (59.3% at best, on Dec 23).", again]);
  assert.deepStrictEqual(said("long_ago"), ["no signal", "It last fired on Nov 23, 2026.", again]);
  assert.ok(answers.again.now.fired.day < answers.again.now.low.day);
  assert.deepStrictEqual(said("again"), ["no signal", "It was last under 40% on Dec 11 and did not get over 61.5% within ten sessions (52.1% at best, on Dec 15).", again]);
  // a day the graph does not reach back to has its year
  assert.strictEqual(said("older")[1], "It was last under 40% on Oct 8, 2026 and did not get over 61.5% within ten sessions (58.5% at best, on Oct 16, 2026).");
  assert.strictEqual(said("lapsed", { days: answers.lapsed.days.slice(-5) })[1], "It was last under 40% on Dec 14, 2026 and did not get over 61.5% within ten sessions (59.3% at best, on Dec 23).");
  assert.deepStrictEqual(said("never"), ["no signal", "It was not under 40% on any of the last 40 sessions.", again]);
  assert.strictEqual(said("lapsed", {}, { best: null })[1], "It was last under 40% on Dec 14 and did not get over 61.5% within ten sessions.");
});
check("a close that is not counted yet is named, and nothing said of sessions that are over", () => {
  assert.deepStrictEqual([said("behind")[0], said("behind").at(-1)], ["can fire, 3 sessions left", "The close of Dec 28 is not counted yet."]);
  assert.deepStrictEqual(said("far_behind"), ["not known yet",
    "It was last under 40% on Dec 15 and could fire until Wednesday, Dec 30. Whether it did is known once the closes since Dec 24 are counted.", "The last 3 sessions are not counted yet."]);
  assert.strictEqual(said("far_behind", { waiting: ["2026-12-28", "2026-12-29"] })[0], "can fire, 3 sessions left");
});
check("the graph: every session where its average belongs, between the two lines", () => {
  for (const name of ["armed", "fired", "rose", "low", "never"]) {
    const html = show(name), { days, now } = answers[name], values = days.map((d) => d.average_pct);
    const [x0, x1] = [42, 354], top = Math.max(61.5, ...values) + 4, bottom = Math.min(40, ...values) - 4;
    const y = (pct) => 130 * (1 - (pct - bottom) / (top - bottom)), x = (i) => x0 + ((x1 - x0) * i) / 39;
    const near = (a, b) => assert.ok(Math.abs(a - b) <= 0.051, `${name}: ${a} for ${b}`);
    const points = /<path d="M([^"]+)" class="fill-none stroke-cyan-400"/.exec(html)[1].split("L").map((p) => p.split(" ").map(Number));
    assert.strictEqual(points.length, 40);
    points.forEach(([px, py], i) => { near(px, x(i)); near(py, y(values[i])); assert.ok(py > 5 && py < 125, name); });
    const lines = [...html.matchAll(/<g data-line="([\d.]+)"><line x1="42" x2="354" y1="([\d.]+)" y2="([\d.]+)" class="stroke-zinc-600"[^>]*><\/line><text [^>]*>([\d.]+)%<\/text>/g)];
    assert.deepStrictEqual(lines.map((m) => [m[1], m[4]]), [["40", "40"], ["61.5", "61.5"]]);
    lines.forEach((m) => { near(+m[2], y(+m[1])); assert.strictEqual(m[2], m[3]); });
    const marks = Object.fromEntries([...html.matchAll(/<circle cx="([\d.]+)" cy="([\d.]+)" [^>]*data-mark="(\w+)"/g)].map((m) => [m[3], [+m[1], +m[2]]]));
    const want = { ...(now.low ? { low: now.low.day } : {}), ...(["armed", "rose", "never"].includes(name) ? { last: now.day } : {}), ...(now.fired ? { fired: now.fired.day } : {}) };        // one mark a session
    assert.deepStrictEqual(Object.keys(marks).sort(), Object.keys(want).sort());
    for (const [mark, day] of Object.entries(want)) { const i = days.findIndex((d) => d.day === day); near(marks[mark][0], x(i)); near(marks[mark][1], y(values[i])); }
  }
});
check("each session says its figures when pointed at, and stands in the table", () => {
  const html = show("armed"), { days } = answers.armed;
  const over = [...html.matchAll(/<rect x="([\d.]+)" y="0" width="([\d.]+)" height="130" fill="transparent" data-day="([^"]+)"><title>([^<]*)<\/title>/g)];
  assert.deepStrictEqual(over.map((m) => m[3]), days.map((d) => d.day));
  const last = days.at(-1);
  assert.strictEqual(over.at(-1)[4], `Dec 24: average 59.3%. ${last.up} rose and ${last.down} fell, ${last.share_pct.toFixed(1)}% up.`);
  over.slice(1).forEach((m, i) => assert.ok(Math.abs(+m[1] - (+over[i][1] + +over[i][2])) < 1e-6));            // side by side, without a gap
  const rows = kit.texts("day");
  assert.strictEqual(rows.length, 40);
  assert.deepStrictEqual([rows[0], rows[39].split(" ").slice(0, 2).join(" ")], [`Dec 24 ${last.up} ${last.down} ${last.share_pct.toFixed(1)}% 59.3%`, "Oct 29"]);
  assert.ok(html.includes('aria-label="The average after each of the last 40 sessions, 50.0% on Oct 29 and 59.3% on Dec 24"'));
});
check("the key names what is in the picture, and nothing that is not", () => {
  const key = (name, extra) => { show(name, extra); return one("key"); };
  assert.strictEqual(key("armed"), "last under 40%, Dec 15 Dec 24");
  assert.strictEqual(key("rose"), "last under 40%, Dec 15 fired, Dec 29 Dec 30");
  assert.deepStrictEqual([key("fired"), key("low")], ["last under 40%, Dec 15 fired, Dec 29", "last under 40%, Dec 24"]);          // the last session has that mark already
  assert.strictEqual(key("never"), "Dec 30");
  assert.strictEqual(key("older"), "Dec 30");
  const short = { days: answers.long_ago.days.slice(-10) };
  assert.strictEqual(key("long_ago", short), "Dec 30");
  assert.deepStrictEqual([...show("long_ago", short).matchAll(/data-mark="(\w+)"/g)].map((m) => m[1]), ["last"]);
  const html = show("rose");
  for (const [mark, color] of [["low", "stroke-amber-400"], ["last", "fill-cyan-400"], ["fired", "fill-emerald-400"]]) {
    assert.ok(new RegExp(`<circle [^>]*class="[^"]*${color}[^"]*" data-mark="${mark}"`).test(html), mark);
    assert.ok(html.includes(`rounded-full ${color.replace("fill-", "bg-").replace("stroke-", "border-2 border-")}`), mark);
  }
});
check("what followed: the average, any day, how often higher, and each signal", () => {
  show("armed");
  const { record } = answers.armed, count = (i) => record.signals.filter((s) => s.after[i] > 0).length;
  assert.deepStrictEqual(kit.texts("row").slice(0, 4), [`On average ${record.average.map(signed).join(" ")}`, `From any day ${record.any_day.map(signed).join(" ")}`,
    `Higher ${[0, 1, 2, 3].map((i) => `${count(i)} of 14`).join(" ")}`, "From any day 61% 65% 69% 75%"]);
  assert.deepStrictEqual([count(0), count(1), count(2), count(3)], [14, 12, 14, 14]);
  assert.deepStrictEqual([kit.texts("row").length, kit.texts("row")[4], kit.texts("row")[17]], [18, "Dec 3, 1971 +5.2% +11.2% +13.1% +20.9%", "Apr 24, 2025 +5.8% +16.5% +22.9% +30.8%"]);
  assert.ok(one("record").startsWith("After 1 month 3 months 6 months 1 year On average") && one("signals").startsWith("Fired 1 month 3 months 6 months 1 year Dec 3, 1971"));
  assert.ok(kit.texts("row")[9].includes("-0.7%"));
});
check("that most falls come to nothing, that nearly is not the same, and what it does not say", () => {
  const text = plain(show("armed"));
  assert.ok(text.includes("The S&P 500 after the 14 signals since 1965"));
  assert.ok(one("source").startsWith("It says nothing about a single stock.") && one("source").endsWith("On the day it fires, or is too close to call, a message goes to Telegram."));
  assert.strictEqual(one("rate"), "Most falls under 40% come to nothing: from 1965 to 2020 there were 164, those within ten sessions of each other taken as one, and it fired 11 times.");
  assert.strictEqual(one("caution"), "14 cases are few, and nearly is not the same: 8 times in those years it came within a point of firing and no further. A year later the S&P 500 was up 4.4% on average "
    + "(from any day: 8.8%), and down 40.8% after Feb 1, 2008.");
  assert.ok(one("source").startsWith("It says nothing about a single stock. Signals to 2020 are by the exchange's own counts, the later ones as others reported them"));
  assert.ok(one("rule").endsWith("It fires when the average below goes from under 40% to over 61.5% within 10 sessions."));
  const { record } = answers.armed;
  show("armed", { record: { ...record, from: "1970-01-02", to: "2021-01-04", dips: 1170, fired: 9, signals: record.signals.slice(3), any_day: [1, 2, 3, 7.5], nearly: { times: 25, average: [1, 2, 3, 5.5], worst: { day: "1987-08-03", pct: -20 } } } });
  assert.strictEqual(one("rate"), "Most falls under 40% come to nothing: from 1970 to 2021 there were 1,170, those within ten sessions of each other taken as one, and it fired 9 times.");
  assert.ok(one("caution").startsWith("11 cases are few, and nearly is not the same: 25 times") && one("caution").endsWith("was up 5.5% on average (from any day: 7.5%), and down 20.0% after Aug 3, 1987."));
});
check("before the first count the record stands there all the same", () => {
  const html = show("first");
  assert.strictEqual(one("none"), "Nothing is counted yet. The server makes the first count by itself, which takes a few minutes, and tries again when it fails.");
  assert.deepStrictEqual([kit.texts("status"), kit.texts("average"), html.includes("<svg"), kit.texts("row").length], [[], [], false, 18]);
});
check("unread, failed and loading", () => {
  for (const result of [{ data: answers.unread }, { isError: true }, { isError: true, data: answers.armed }, { data: undefined }]) {
    const html = draw(result);
    assert.ok(one("thrust-unread").startsWith("The breadth thrust could not be read just now.") && !html.includes('data-part="thrust"'));
  }
  kit.made.find((p) => p.onClick).onClick();
  assert.deepStrictEqual(asked.again, [{ queryKey: ["breadth-thrust"] }]);
  const loading = draw({ isLoading: true });
  assert.ok(loading.includes("animate-pulse") && !loading.includes("could not"));
});
check("a record of another version is left out, and the page stays up", () => {
  const { record } = answers.fired, without = (part, inner) => (inner ? { ...record, [part]: { ...record[part], [inner]: undefined } } : { ...record, [part]: undefined });
  const others = [undefined, null, {}, ...["from", "to", "signals", "average", "any_day", "any_day_up_pct", "nearly"].map((p) => without(p)), without("nearly", "average"), without("nearly", "worst")];
  for (const other of others) {
    const html = show("fired", { record: other });
    assert.ok(kit.texts("stands")[0].startsWith("It fired on ") && !html.includes("cases are few") && !/NaN|undefined|n\/a/.test(html), JSON.stringify(other));
  }
  assert.ok(show("fired").includes("cases are few"));
});
check("its color says the state, and on a phone it is one column of its width", () => {
  const color = (name) => /class="text-xs font-medium ([^"]+)" data-part="status"/.exec(show(name))[1];
  assert.deepStrictEqual(["fired", "armed", "missed", "never"].map(color), ["text-emerald-400", "text-cyan-400", "text-amber-300/90", "text-zinc-400"]);
  const html = show("rose"), classes = [...html.matchAll(/class="([^"]*)"/g)].flatMap((m) => m[1].split(" "));
  assert.deepStrictEqual(classes.filter((c) => /grid-cols/.test(c)), ["xl:grid-cols-2"]);
  assert.deepStrictEqual(classes.filter((c) => (/^(min-w-|w-)/.test(c) && !["min-w-0", "w-full", "w-2"].includes(c)) || /hidden|overflow/.test(c)), []);
  assert.ok([...html.matchAll(/<(table|svg)[^>]*class="([^"]*)"/g)].every((m) => m[2].split(" ").includes("w-full")) && !/style=/.test(html) && !/whitespace-nowrap/.test(html));
  assert.ok(asked.options.staleTime <= 10 * 60000);
});
check("in every state it can be read, and holds no broken figure", () => {
  assert.strictEqual(Object.keys(answers).length, 21);
  for (const name of Object.keys(answers)) {
    const html = show(name), text = plain(html);
    assert.deepStrictEqual(kit.unseen(), [], name);
    assert.ok(!/undefined|NaN|null|n\/a|Invalid|[\u2013\u2014]/.test(html), `${name}: ${text}`);
    if (name !== "unread") assert.ok(text.startsWith("Breadth thrust"), name);
  }
});
console.log(`${n} checks passed`);
