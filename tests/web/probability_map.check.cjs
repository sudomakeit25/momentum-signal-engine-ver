// Checks the last session in the chart page's Probability map (what it said, what happened) without a browser.
//   node probability_map.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_probability_map.py from the server's own code)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, noting, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");

const kit = noting([]);
const page = { data: null };
const { ProbabilityMapPanel } = load(src("components", "chart", "probability-map-panel.tsx"), {
  "react/jsx-runtime": kit.runtime,
  "@/hooks/use-probability-map": { useProbabilityMap: () => ({ data: page.data, isLoading: false, isError: false }), useProbabilityMapGaveUp: () => false },
  "@/hooks/use-alert-levels": { useAlertLevels: () => ({ data: { levels: [] } }) },
  "next/link": { __esModule: true, default: ({ children }) => children },
});
/** The whole panel, drawn from the server's answer `name` with `extra` in place of parts of its last session. */
const draw = (name, extra = {}) => {
  const d = answers[name];
  page.data = { ...d, last_session: d.last_session && { ...d.last_session, ...extra } };
  return kit.draw(React.createElement(ProbabilityMapPanel, { symbol: d.symbol }));
};
/** What stands in the strip: its title, the table line by line, and the sentences under it. */
const strip = (name, extra) => {
  const html = draw(name, extra);
  assert.strictEqual(kit.texts("last-session").length, 1);
  assert.deepStrictEqual(kit.unseen(), []);
  const own = html.slice(html.indexOf('data-part="last-session"'));
  const [table] = own.match(/<table.*?<\/table>/s);
  const lines = [...table.matchAll(/<tr.*?<\/tr>/gs)].map(([tr]) => [...tr.matchAll(/<t([hd])([^>]*)>(.*?)<\/t\1>/gs)].map((m) => ({ text: plain(m[3]), of: m[2] })));
  const after = own.slice(own.indexOf("</table>"));
  return { title: plain(own.slice(own.indexOf(">") + 1, own.indexOf("<table"))), lines: lines.map((l) => l.map((c) => c.text)), cells: lines, html,
    said: [...after.matchAll(/<p[^>]*>(.*?)<\/p>/gs)].slice(0, 2).map((m) => plain(m[1])) };
};
const tone = (cell) => (/text-(emerald|red|zinc)-\d00/.exec(cell.of) || [])[1];
const ground = (cell) => (/rgba\((\d+), \d+, \d+, ([\d.]+)\)/.exec(cell.of) || []).slice(1).map(Number);
/** The rows of the answer with these odds, from +30% down to -30%. */
const odds = (name, said) => ({ rows: answers[name].last_session.rows.map((r, i) => ({ ...r, said: said[i] })) });
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("a day that reached nothing: the odds on one line, what came on the next, in the order of a scale", () => {
  const s = strip("calm", odds("calm", [0.001, 0.02, 0.166, 0.426, 0.422, 0.104, 0.005, 0]));
  assert.strictEqual(s.title, "What it said for Mon, Dec 28, and what happened");
  assert.deepStrictEqual(s.lines, [["Reached", "-10%", "-5%", "+5%", "+10%"], ["It said", "10%", "42%", "43%", "17%"], ["It happened", "no", "no", "no", "no"]]);
  assert.deepStrictEqual(s.cells[0].slice(1).map(tone), ["red", "red", "emerald", "emerald"]);
  assert.deepStrictEqual(s.cells[2].slice(1).map(tone), ["zinc", "zinc", "zinc", "zinc"]);
  // A phone has 298 px for up to six levels: with 4 px of padding the sixth was cut off.
  assert.ok(s.cells.every(([first, ...of]) => /[" ]px-1[" ]/.test(first.of) && of.every((c) => /[" ]px-0\.5[" ]/.test(c.of))));
});
check("what came: yes, in the color of its side", () => {
  const s = strip("both");
  assert.deepStrictEqual(s.lines[2], ["It happened", "no", "yes", "yes", "yes"]);
  assert.deepStrictEqual(s.cells[2].slice(1).map(tone), ["zinc", "red", "emerald", "emerald"]);
});
check("20% and 30%: only on a day that got there, each at its place", () => {
  assert.deepStrictEqual(strip("jump").lines.map((l) => l.slice(1)).filter((_, i) => i !== 1), [["-10%", "-5%", "+5%", "+10%", "+20%"], ["no", "no", "yes", "yes", "yes"]]);
  assert.deepStrictEqual(strip("crash").lines.map((l) => l.slice(1)).filter((_, i) => i !== 1), [["-30%", "-20%", "-10%", "-5%", "+5%", "+10%"], ["yes", "yes", "yes", "yes", "no", "no"]]);
});
check("the odds stand under their own level, shaded like the grid, with the usual ones on hover", () => {
  const s = strip("crash", odds("crash", [0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08]));
  assert.deepStrictEqual(s.lines[1], ["It said", "8%", "7%", "6%", "5%", "4%", "3%"]);
  const [low, high] = [strip("calm", odds("calm", [0, 0, 0.1, 0.5, 0.5, 0.1, 0, 0])).cells[1].slice(1).map(ground), s.cells[1].slice(1).map(ground)];
  assert.deepStrictEqual(low.map(([red]) => red), [239, 239, 16, 16]);
  assert.ok(low[1][1] > low[0][1] && low[2][1] > low[3][1] && high.every(([, a]) => a > 0), JSON.stringify([low, high]));
  const usual = answers.calm.last_session.rows.map((r) => ({ ...r, usual: 0.01 * Math.abs(r.level_pct) + (r.level_pct > 0 ? 0.5 : 0) }));
  assert.deepStrictEqual(strip("calm", { rows: usual }).cells[1].slice(1).map((c) => /title="([^"]*)"/.exec(c.of)[1]),
    ["Usual for CLSK: 10%", "Usual for CLSK: 5%", "Usual for CLSK: 55%", "Usual for CLSK: 60%"]);
});
check("odds at the ends, and none", () => {
  assert.deepStrictEqual(strip("calm", odds("calm", [0, 0, 0.996, 1, 0, 0.004, 0, 0])).lines[1], ["It said", "<1%", "0%", "100%", ">99%"]);
  assert.deepStrictEqual(strip("calm", odds("calm", Array(8).fill(null))).lines[1], ["It said", "--", "--", "--", "--"]);
});
check("the day in words", () => {
  const big = { up: 0.0819, down: 0.047, came: null };
  assert.strictEqual(strip("calm", { big_day: big }).said[0], "CLSK closed +0.9% at $5.34. Its high was +2.0% and its low -4.0%, from the Thu, Dec 24 close of $5.29. "
    + "For a close 10% or more away the map said up 8%, down 5%: neither came.");
  assert.ok(strip("jump", { big_day: { ...big, came: "up" } }).said[0].endsWith("the map said up 8%, down 5%: it closed up that much."));
  assert.ok(strip("crash", { big_day: { ...big, came: "down" } }).said[0].endsWith("the map said up 8%, down 5%: it closed down that much."));
  assert.deepStrictEqual(["calm", "both", "jump", "crash"].map((name) => /: ([^:]*)\.$/.exec(strip(name).said[0])[1]), ["neither came", "neither came", "it closed up that much", "it closed down that much"]);
});
check("a move never seems to stand on the other side of a level", () => {
  const moves = (high_pct, low_pct, close_pct) => { const [, c, h, l] = /closed (\S+) at .* high was (\S+) and its low (\S+), from/.exec(strip("calm", { high_pct, low_pct, close_pct }).said[0]); return [h, l, c]; };
  assert.deepStrictEqual(moves(4.96, -4.96, 0), ["+4.96%", "-4.96%", "0.0%"]);
  assert.deepStrictEqual(moves(4.9962, -9.9962, 0.04), ["+4.996%", "-9.996%", "+0.04%"]);
  assert.deepStrictEqual(moves(4.9998, -29.9998, -0.0004), ["+4.9998%", "-29.9998%", "-0.0004%"]);
  assert.deepStrictEqual(moves(4.99996, -29.9999996, 0), ["+4.99996%", "-29.9999996%", "0.0%"]);
  assert.deepStrictEqual(moves(5, -10, 5.04), ["+5.0%", "-10.0%", "+5.0%"]);
  assert.deepStrictEqual(moves(12.34, 1.26, 10.05), ["+12.3%", "+1.3%", "+10.1%"]);
  assert.ok(strip("cheap").said[0].startsWith("CLSK closed +1.8% at $0.5600. "), strip("cheap").said[0]);
});
check("whether the odds were saved then or worked out later, by the day they count from", () => {
  const end = "the Thu, Dec 24 close. One day cannot show whether they are right.";
  assert.strictEqual(strip("calm", { saved: true }).said[1], `These odds were saved after ${end}`);
  assert.strictEqual(strip("calm", { saved: false }).said[1], `These odds were worked out later, from what was known at ${end}`);
  assert.ok(plain(strip("calm").html).includes("Past prices are adjusted for splits and dividends."));
});
check("its place: after the grid, before the check; and a panel without it", () => {
  const html = draw("calm"), at = (text) => { const i = html.indexOf(text); assert.ok(i >= 0, text); return i; };
  assert.ok(at("within 20 sessions") < at("What it said for") && at("What it said for") < at("How accurate this has been"));
  for (const last_session of [null, undefined]) {                // too little history, or a server from before it existed
    page.data = { ...answers.calm, last_session };
    const bare = plain(kit.draw(React.createElement(ProbabilityMapPanel, { symbol: "CLSK" })));
    assert.ok(!bare.includes("What it said for") && bare.includes("How accurate this has been for CLSK") && bare.includes("within 1 session"), bare.slice(0, 300));
  }
});
console.log(`${n} checks passed`);
