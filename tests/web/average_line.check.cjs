// Checks the box "Under its 20-day average?" of the Next Green Day page without a browser.
//   node average_line.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_average_line.py from the server's own code)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, noting, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const lib = load(src("lib", "average-line.ts"));

const kit = noting([]);
const page = { result: null, asked: [] };
const { AverageLine } = load(src("components", "market", "average-line.tsx"), {
  "react/jsx-runtime": kit.runtime, "@/hooks/use-average-line": { useAverageLine: (s) => { page.asked.push(s); return page.result; } },
});
/** What stands in the box, without its title, and the color of the answer. */
const box = (result, symbol = "CLSK") => {
  Object.assign(page, { result, asked: [] });
  const html = kit.draw(React.createElement(AverageLine, { symbol }));
  assert.deepStrictEqual([page.asked, kit.texts("average").length, kit.unseen()], [[symbol], 1, []]);
  const [title, ...rest] = html.replace(/<\/(h2|p)>/g, "\u0002").split("\u0002").map(plain).filter(Boolean);
  assert.strictEqual(title, "Under its 20-day average?");
  return rest;
};
const show = (name, extra = {}) => box({ data: { ...answers[name], ...extra } });
const color = () => ["text-amber-400", "text-zinc-100"].filter((c) => kit.made.some((p) => String(p.className).split(" ").includes(c)));
const WHAT = "The first close under it, after five or more in a row over it, can be the start of a long slide.";
// (the server leaves out the signs of the last 21 sessions, so "to a month ago")
const COUNTED = `${WHAT} That came 24 times from May 2024 to a month ago. A month (21 sessions) later CLSK was 20% or more lower 6 times (25%; on any day 11%) `
  + "and 20% or more higher 3 times (13%; on any day 20%). By that measure it was a false alarm 18 times.";
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("over it: no, where the close stands, and what the sign has been worth", () => {
  assert.deepStrictEqual(show("over"), ["No",
    "CLSK closed at $11.00 on Mon, Dec 28; the average of its last 20 closes is $10.05. It has closed over it 37 times in a row. A next close under $10.06 would be under it.", COUNTED]);
  assert.deepStrictEqual(color(), ["text-zinc-100"]);
  assert.strictEqual(show("first_over")[1], "CLSK closed at $11.00 on Mon, Dec 28; the average of its last 20 closes is $10.00. It is the first close over it. A next close under $10.00 would be under it.");
});
check("under it, with a sign: since when, and that this is one", () => {
  assert.deepStrictEqual(show("sign"), ["Yes, since Mon, Dec 28",
    "CLSK closed at $9.50 on Mon, Dec 28; the average of its last 20 closes is $9.98. It is the first close under it. A next close of $9.98 or more would be back over it.",
    "Before that it was over it for 36 closes: this is the sign described below.", COUNTED]);
  assert.deepStrictEqual(color(), ["text-amber-400"]);
  const [answer, standing, sign] = show("sign_runs_on");
  assert.deepStrictEqual([answer, sign], ["Yes, since Sat, Dec 26", "Before that it was over it for 36 closes: this is the sign described below."]);
  assert.ok(standing.includes(" It has closed under it 3 times in a row. "), standing);
});
check("under it, without a sign: why not, and when the last one was", () => {
  const [answer, , why, record] = show("no_new_sign");
  assert.deepStrictEqual([answer, why, record], ["Yes, since Mon, Dec 28", "Before that it was over it for only 2 closes, so this is no new sign. The last one came on Dec 24, 2026.", COUNTED]);
  assert.strictEqual(show("no_new_sign", { before: 1, last: null })[2], "Before that it was over it for only 1 close, so this is no new sign.");
  assert.strictEqual(show("falling").length, 3);                 // under it since the prices begin: nothing is known of what was before
});
check("no sign yet that is a month old", () => {
  const nothing = (since) => `${WHAT} CLSK has had none since ${since} that is a month old, so what it is worth is not known.`;
  assert.deepStrictEqual([show("falling").at(-1), show("first_ever").at(-1), show("quiet").at(-1)], [nothing("November 2026"), nothing("December 2026"), nothing("December 2026")]);
});
check("once, every time, and so few that they say little", () => {
  const [once, few] = [show("once").at(-1), show("few").at(-1)];
  assert.strictEqual(once, `${WHAT} That came once from December 2026 to a month ago. A month (21 sessions) later CLSK was 20% or more lower once (100%; on any day 100%) `
    + "and 20% or more higher 0 times (0%; on any day 0%). By that measure it was a false alarm 0 times. So few cases say little.");
  assert.ok(few.includes(" That came 2 times from October 2026 to a month ago. ") && few.endsWith(" By that measure it was a false alarm every time. So few cases say little."), few);
  const said = (after) => show("over", { after }).at(-1);
  assert.ok(said({ n: 1, fell: 0, rose: 0 }).endsWith(" By that measure it was a false alarm once. So few cases say little."));
  assert.deepStrictEqual([19, 20].map((count) => said({ n: count, fell: 3, rose: 3 }).endsWith(" So few cases say little.")), [true, false]);
});
check("as many decimals as show which is higher", () => {
  const prices = (name, extra) => show(name, extra)[1].match(/\$[\d.,]*\d/g);
  assert.deepStrictEqual([prices("close_by"), prices("closer"), prices("quiet")], [["$9.998", "$10.000", "$10.00"], ["$9.9998", "$10.0000", "$10.00"], ["$10.00", "$10.00", "$10.00"]]);
  assert.deepStrictEqual([prices("cheap"), prices("cheap_under")], [["$0.56", "$0.55", "$0.5506"], ["$0.53", "$0.55", "$0.5490"]]);
  assert.deepStrictEqual(prices("over", { close: 1234.5, average: 1200, turn: 1 }), ["$1,234.50", "$1,200.00", "$1.00"]);
});
check("reading, no such stock, and a request that failed", () => {
  assert.deepStrictEqual(box({ data: undefined, isError: false }, "NVDA"), ["Reading the closes of NVDA..."]);
  assert.deepStrictEqual(box({ data: undefined, isError: true }), ["It could not be read just now."]);
  assert.deepStrictEqual(box({ data: { ok: false, symbol: "ZZZZ", note: "No daily prices for ZZZZ up to the last close." }, isError: false }, "ZZZZ"), ["No daily prices for ZZZZ up to the last close."]);
  assert.deepStrictEqual(box({ data: answers.over, isError: true }), show("over"));           // what is known stands, with its date
});
check("where the hook asks, and how often", () => {
  const { useAverageLine } = load(src("hooks", "use-average-line.ts"), { "@tanstack/react-query": { useQuery: (o) => o }, "@/lib/api": { apiFetch: (a) => a } });
  const q = useAverageLine("CLSK");
  assert.deepStrictEqual([q.queryKey, q.queryFn(), useAverageLine("A&B").queryFn(), q.staleTime], [["average-line", "CLSK"], "/average-line?symbol=CLSK", "/average-line?symbol=A%26B", 60000]);
  const every = (data, status = "success") => q.refetchInterval({ state: { data, status } }) / 60000;
  assert.deepStrictEqual([every({ ok: true }), every({ ok: false }), every(undefined, "pending"), every({ ok: true }, "error")], [10, 1, 1, 1]);
  assert.ok(!("placeholderData" in q));                          // another stock's average is not shown under this one's name
});
check("it promises nothing and sends nobody to buy", () => {
  const all = Object.keys(answers).flatMap((name) => show(name)).join(" ").toLowerCase();
  for (const word of ["buy", "sell", "bullish", "bearish", "will", "recommend", "guarantee", "undefined", "nan", "n/a", "null", "\u2013", "\u2014"]) assert.ok(!new RegExp(`(^|[^a-z])${word}([^a-z]|$)`).test(all), word);
});
console.log(`${n} checks passed`);
