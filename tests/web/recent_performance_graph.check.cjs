// Checks the web's graph for the Recent performance card without a browser.
//
// The web app has no test runner, so this script compiles the TypeScript it
// needs in memory, checks the pure helpers, and draws the real component with
// React's server renderer to check what ends up on the page.
//
//   node recent_performance_graph.check.cjs <frontend dir> [answers.json]
//
// answers.json, when given, holds answers made by the server's own code
// (tests/test_web_recent_performance_graph.py writes it), so the two sides
// are checked against each other and not against a hand-made copy:
//   { "answers": { name: what the table's code returns },
//     "cards":   { name: what the route sends the card } }
// Run by tests/test_web_recent_performance_graph.py.

const fs = require("fs");
const path = require("path");
const assert = require("assert");
const Module = require("module");

const frontend = path.resolve(process.argv[2] || "");
const answersFile = process.argv[3];
const fromFrontend = Module.createRequire(path.join(frontend, "package.json"));
const ts = fromFrontend("typescript");

// ---- a small loader: TypeScript and TSX compiled on the way in, "@/" is frontend/src ----
const loaded = new Map();
function sourceFile(base) {
  for (const ext of ["", ".ts", ".tsx"]) {
    if (fs.existsSync(base + ext) && fs.statSync(base + ext).isFile()) return base + ext;
  }
  throw new Error(`no source file for ${base}`);
}
/** `instead`, when given, replaces the named imports of this one file and the file is not kept. */
function load(file, instead = null) {
  if (!instead && loaded.has(file)) return loaded.get(file).exports;
  const js = ts.transpileModule(fs.readFileSync(file, "utf8"), {
    fileName: file,
    compilerOptions: {
      module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020,
      jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
    },
  }).outputText;
  const mod = { exports: {} };
  if (!instead) loaded.set(file, mod);
  const req = (name) => {
    if (instead && Object.prototype.hasOwnProperty.call(instead, name)) return instead[name];
    if (name.startsWith("@/")) return load(sourceFile(path.join(frontend, "src", name.slice(2))));
    if (name.startsWith(".")) return load(sourceFile(path.resolve(path.dirname(file), name)));
    return fromFrontend(name);
  };
  new Function("module", "exports", "require", js)(mod, mod.exports, req);
  return mod.exports;
}

const React = fromFrontend("react");
const { renderToStaticMarkup } = fromFrontend("react-dom/server");
const g = load(path.join(frontend, "src", "lib", "recent-performance-graph.ts"));
const { DayGraph } = load(path.join(frontend, "src", "components", "chart", "recent-performance-graph.tsx"));

// The card itself, drawn the way a browser gets to it: drawn once, its
// effects run, drawn again with what they changed. A server render does
// neither of the last two, so for this one file React's useState and
// useEffect are stood in for by the few lines below (state kept between the
// two draws, effects collected and run after the first), and the hook that
// fetches is replaced by one that records what it was asked and hands back
// an answer. The card asks for nothing until it has read the browser's
// storage, so a card that never gets that far draws no graph here either.
// Not covered: clicks (the Sessions buttons), which need a browser.
const STORED_SIZE = "mse-recent-performance-sessions";
const card = { answer: null, asked: [], slots: [], at: 0, effects: [], first: "" };
const { RecentPerformancePanel } = load(path.join(frontend, "src", "components", "chart", "recent-performance-panel.tsx"), {
  "@/hooks/use-recent-performance": {
    useRecentPerformance: (symbol, sessions) => {
      card.asked.push([symbol, sessions]);
      // with no symbol the real query is switched off: it has nothing and is not loading
      return symbol ? card.answer : { data: undefined, isLoading: false, isError: false, error: null };
    },
  },
  react: {
    ...React,
    useState: (init) => {
      const i = card.at;
      card.at += 1;
      if (!(i in card.slots)) card.slots[i] = typeof init === "function" ? init() : init;
      return [card.slots[i], (v) => { card.slots[i] = typeof v === "function" ? v(card.slots[i]) : v; }];
    },
    useEffect: (fn) => { card.effects.push(fn); },
  },
});
/** The card as a browser has it after loading. `stored` is what the browser's
 *  storage holds for the table's size (left out: there is no storage at all).
 *  card.first is the first draw, card.asked every request the card made. */
function drawCard(data, extra = {}, stored) {
  card.answer = { data, isLoading: false, isError: false, error: null, ...extra };
  card.asked = [];
  card.slots = [];
  const once = () => {
    card.at = 0;
    card.effects = [];
    return renderToStaticMarkup(React.createElement(RecentPerformancePanel, { symbol: "CLSK" }));
  };
  card.first = once();
  const effects = card.effects;
  if (stored !== undefined) {
    global.window = { localStorage: { getItem: (key) => (key === STORED_SIZE ? stored : null), setItem() {} } };
  }
  try {
    for (const fn of effects) fn();
  } finally {
    delete global.window;
  }
  return once();
}

// the hook that really fetches, with the query library and the fetch helper stood in
const realHook = load(path.join(frontend, "src", "hooks", "use-recent-performance.ts"), {
  "@tanstack/react-query": { useQuery: (options) => options },
  "@/lib/api": { apiFetch: (address, params) => ({ address, params }) },
});

let n = 0;
function check(name, fn) {
  try {
    fn();
  } catch (e) {
    console.error(`FAILED: ${name}`);
    throw e;
  }
  n += 1;
}
const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} is not ${b}`);

// ---- what the card hands the graph ----
const fmt = {
  day: (iso) => `D${iso.slice(5)}`,
  shortDay: (iso) => `d${iso.slice(8)}`,
  pct: (v) => (v == null ? "--" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`),
};
const day = fmt.shortDay;

// the ten sessions in the owner's screenshot of the table, oldest first
const DATES = ["2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18",
  "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"];
const SHOWN = [-10.62, -7.31, 2.35, 2.53, 13.79, 8.37, -7.09, -6.46, 3.97, 6.44];
const CLOSES = [4.58, 4.25, 4.35, 4.46, 5.08, 5.5, 5.11, 4.78, 4.97, 5.29];

function rowsOf(changes, big = []) {
  return changes.map((c, i) => ({
    date: DATES[i] ?? `2027-01-${String(i + 1).padStart(2, "0")}`,
    open: null, high: null, low: null, close: CLOSES[i] ?? 5, change_pct: c,
    volume: null, rvol: null, cum_pct: 0, big: big.includes(i),
  }));
}
const block = (colour, days, start, end, change_pct, began_earlier = false) =>
  ({ colour, days, start, end, change_pct, began_earlier });
const R1 = block("red", 2, "2026-12-11", "2026-12-14", -17.15);
const G1 = block("green", 4, "2026-12-15", "2026-12-18", 29.41);
const R2 = block("red", 2, "2026-12-21", "2026-12-22", -13.09);
const G2 = block("green", 2, "2026-12-23", "2026-12-24", 10.67);
const SHOWN_TURNS = { blocks: [R1, G1, R2, G2], switches: 3, longest_green: G1, longest_red: R2, current: G2 };

function answer(changes, turns, extra = {}) {
  const rows = rowsOf(changes, extra.big || []);
  return {
    rows, turns, in_progress: false,
    up_days: changes.filter((c) => c > 0).length, down_days: changes.filter((c) => c < 0).length,
    ...extra,
  };
}
const SHOWN_ANSWER = answer(SHOWN, SHOWN_TURNS, { big: [0, 4] });
// the whole of what the route sends the card for those ten sessions
const CARD = {
  ...SHOWN_ANSWER, symbol: "CLSK", data_ok: true, note: null, sessions: 10, sessions_requested: 10,
  change_pct: 3.12, base_close: 5.13, base_date: "2026-12-10", last_close: 5.29, last_date: "2026-12-24",
  low: 4.05, high: 5.57, range_pos: 82, avg_abs_move: 6.89, typical_move: 4.38,
  best_day: { date: "2026-12-17", change_pct: 13.79 }, worst_day: { date: "2026-12-11", change_pct: -10.62 },
  peer_group: "crypto_miners", compared: [{ symbol: "SPY", change_pct: 5.6, is_market: true }],
  big_days: [], big_day_rule: null,
};

// ---- reading what was drawn ----
function draw(d) {
  return renderToStaticMarkup(React.createElement(DayGraph, { d, fmt }));
}
function attr(tag, name) {
  const m = tag.match(new RegExp(`\\b${name}="([^"]*)"`));
  return m ? m[1].replace(/&#x27;/g, "'").replace(/&amp;/g, "&") : null;
}
function tagsWith(html, name) {
  return html.match(new RegExp(`<[a-z]+[^>]*\\b${name}="[^"]*"[^>]*>`, "g")) || [];
}
function part(html, name) {
  const tag = tagsWith(html, "data-part").find((t) => attr(t, "data-part") === name);
  return tag || null;
}
/** The runs as drawn: colour, flex, the classes of the block, of its coloured box and of its count, and the count. */
function drawnRuns(html) {
  const out = [];
  const re = /<div([^>]*\bdata-run="[^"]*"[^>]*)>\s*<div class="([^"]*)"[^>]*><\/div>\s*<span class="([^"]*)"[^>]*>([^<]*)<\/span>/g;
  let m;
  while ((m = re.exec(html)) !== null) {
    out.push({
      colour: attr(m[1], "data-run"), flex: (attr(m[1], "style") || "").replace(/^flex:/, ""),
      cls: attr(m[1], "class") || "", box: m[2], text: m[3], label: m[4], title: attr(m[1], "title"),
    });
  }
  return out;
}
// ---- reading the elements the component returns (it uses no hooks, so it can be called as a function) ----
const kids = (e) => [].concat(e && e.props ? e.props.children ?? [] : []).flat(Infinity).filter((c) => c && typeof c === "object");
const classes = (e) => String((e.props && e.props.className) || "").split(/\s+/).filter(Boolean).sort().join(" ");
const exactly = (text) => text.split(/\s+/).filter(Boolean).sort().join(" ");
function findAll(e, test, parent = null, out = []) {
  if (!e || typeof e !== "object") return out;
  if (test(e)) out.push([e, parent]);
  for (const c of kids(e)) findAll(c, test, e, out);
  return out;
}
const partOf = (tree, name) => findAll(tree, (e) => e.props["data-part"] === name)[0] || [null, null];

/** Classes that take width away from an element or put space beside it. */
const SPACING = /(^|\s)(p|px|pl|pr|ps|pe|m|mx|ml|mr|ms|me|gap|gap-x|space-x|border|border-x|border-l|border-r|w|basis)-/;

// =====================================================================
// the pure helpers
// =====================================================================
check("scale is the largest rise and the largest fall, in any order", () => {
  assert.deepStrictEqual(g.barScale(SHOWN), { up: 13.79, down: 10.62 });
  assert.deepStrictEqual(g.barScale([...SHOWN].reverse()), { up: 13.79, down: 10.62 });
});
check("scale of nothing, of level days and of unknown days", () => {
  assert.deepStrictEqual(g.barScale([]), { up: 0, down: 0 });
  assert.deepStrictEqual(g.barScale([0, 0]), { up: 0, down: 0 });
  assert.deepStrictEqual(g.barScale([null, undefined, NaN, Infinity, -Infinity]), { up: 0, down: 0 });
  assert.deepStrictEqual(g.barScale([null, 2, NaN, -3]), { up: 2, down: 3 });
});
check("one-sided scales", () => {
  assert.deepStrictEqual(g.barScale([1, 2, 3]), { up: 3, down: 0 });
  assert.deepStrictEqual(g.barScale([-1, -2, -3]), { up: 0, down: 3 });
});
check("zero line", () => {
  near(g.zeroLinePct({ up: 13.79, down: 10.62 }), (13.79 / 24.41) * 100);
  assert.strictEqual(g.zeroLinePct({ up: 3, down: 0 }), 100);     // all green: zero at the bottom
  assert.strictEqual(g.zeroLinePct({ up: 0, down: 3 }), 0);       // all red: zero at the top
  assert.strictEqual(g.zeroLinePct({ up: 0, down: 0 }), 50);
  assert.strictEqual(g.zeroLinePct({ up: 5, down: 5 }), 50);
});
check("an up bar stands on the zero line and a down bar hangs from it", () => {
  const s = g.barScale(SHOWN);
  const zero = g.zeroLinePct(s);
  const up = g.barBox(13.79, s);
  assert.strictEqual(up.side, "up");
  near(up.fromEdgePct, 100 - zero);            // its bottom edge is the zero line, measured from the bottom
  near(up.fromEdgePct + up.heightPct, 100);    // the largest rise reaches the top
  const down = g.barBox(-10.62, s);
  assert.strictEqual(down.side, "down");
  near(down.fromEdgePct, zero);                // its top edge is the zero line, measured from the top
  near(down.fromEdgePct + down.heightPct, 100);
});
check("bars are in proportion to the moves, up and down alike", () => {
  const s = g.barScale(SHOWN);
  near(g.barBox(6.44, s).heightPct / g.barBox(3.97, s).heightPct, 6.44 / 3.97);
  near(g.barBox(-7.31, s).heightPct / g.barBox(7.31 / 2, s).heightPct, 2);
  near(g.barBox(2.35, s).heightPct, (2.35 / 24.41) * 100);
});
check("every bar stays inside the plot", () => {
  const s = g.barScale(SHOWN);
  for (const c of SHOWN) {
    const b = g.barBox(c, s);
    assert.ok(b.heightPct > 0 && b.fromEdgePct >= 0 && b.fromEdgePct + b.heightPct <= 100 + 1e-9);
    assert.strictEqual(b.side, c > 0 ? "up" : "down");
  }
});
check("a move larger than the scale handed in is cut at the edge", () => {
  const b = g.barBox(50, { up: 10, down: 10 });
  near(b.fromEdgePct + b.heightPct, 100);
  const d = g.barBox(-50, { up: 10, down: 30 });
  near(d.fromEdgePct + d.heightPct, 100);
  const u = g.barBox(50, { up: 10, down: 30 });
  near(u.fromEdgePct + u.heightPct, 100);
});
check("no bar for a level or unknown day, or with no scale", () => {
  const s = g.barScale(SHOWN);
  for (const v of [0, -0, null, undefined, NaN, Infinity]) assert.strictEqual(g.barBox(v, s), null);
  assert.strictEqual(g.barBox(1, { up: 0, down: 0 }), null);
});
check("one-sided plots", () => {
  assert.deepStrictEqual(g.barBox(3, { up: 3, down: 0 }), { side: "up", fromEdgePct: 0, heightPct: 100 });
  assert.deepStrictEqual(g.barBox(-1.5, { up: 0, down: 3 }), { side: "down", fromEdgePct: 0, heightPct: 50 });
});
check("signed percent", () => {
  assert.strictEqual(g.signedPct(3.46), "+3.5%");
  assert.strictEqual(g.signedPct(-7.71), "-7.7%");
  assert.strictEqual(g.signedPct(0), "0.0%");
  assert.strictEqual(g.signedPct(-0.004), "0.0%");     // never "-0.0%"
  assert.strictEqual(g.signedPct(29.3, 2), "+29.30%");
  assert.strictEqual(g.signedPct(0.1), "+0.1%");
  assert.strictEqual(g.signedPct(-0.12), "-0.1%");
});
check("a real move is never printed as nothing", () => {
  // found in review: ten days of +0.01% to +0.03% gave an axis of "+0.0%" and a run of "(0.0%)"
  assert.strictEqual(g.signedPct(0.03), "+0.03%");
  assert.strictEqual(g.signedPct(-0.04), "-0.04%");
  assert.strictEqual(g.signedPct(0.005), "+0.01%");
  assert.strictEqual(g.signedPct(0.099), "+0.10%");
  assert.strictEqual(g.signedPct(-0.06), "-0.06%");
});
check("day of the month", () => {
  assert.strictEqual(g.dayNumber("2026-12-04"), "4");
  assert.strictEqual(g.dayNumber("2026-12-24"), "24");
  assert.strictEqual(g.dayNumber("2026-12-10"), "10");
  assert.strictEqual(g.dayNumber("2026-12-30"), "30");
});
check("span", () => {
  assert.strictEqual(g.span(G1, day), "d15 to d18");
  assert.strictEqual(g.span(block("red", 1, "2026-12-14", "2026-12-14", -7.3), day), "d14");
});
check("what a block says", () => {
  assert.strictEqual(g.blockText(G1, day), "4 green days, d15 to d18: +29.4%");
  assert.strictEqual(g.blockText(block("red", 1, "2026-12-14", "2026-12-14", -7.31), day), "1 red day, d14: -7.3%");
  assert.strictEqual(g.blockText(block("green", 1, "2026-12-14", "2026-12-14", null), day), "1 green day, d14");
  assert.strictEqual(g.blockText(block("level", 1, "2026-12-14", "2026-12-14", 0), day), "1 day closed level, d14");
  assert.strictEqual(g.blockText(block("level", 2, "2026-12-14", "2026-12-15", 0), day), "2 days closed level, d14 to d15");
  assert.strictEqual(g.blockText(block("unknown", 1, "2026-12-14", "2026-12-14", null), day), "1 day with no known change, d14");
  assert.strictEqual(g.blockText(block("purple", 3, "2026-12-14", "2026-12-16", 1), day), "3 days with no known change, d14 to d16");
});
check("a block that began before the table says so", () => {
  assert.strictEqual(g.blockText(block("red", 4, "2026-12-11", "2026-12-16", -7.8, true), day),
    "4 red days, d11 to d16: -7.8%; it began before the first day shown");
  assert.strictEqual(g.blockText(block("green", 1, "2026-12-11", "2026-12-11", 2, true), day),
    "1 green day, d11: +2.0%; it began before the first day shown");
  // an answer from a server that does not send the mark
  const old = { colour: "green", days: 1, start: "2026-12-11", end: "2026-12-11", change_pct: 2 };
  assert.strictEqual(g.blockText(old, day), "1 green day, d11: +2.0%");
});
check("a block whose last day is still trading is not said to have closed", () => {
  // found in review: "1 day closed level, Dec 24" beside "Today is level so far."
  const lv = block("level", 1, "2026-12-14", "2026-12-14", 0);
  assert.strictEqual(g.blockText(lv, day, true), "1 day level, d14, counting today so far");
  assert.strictEqual(g.blockText(block("level", 2, "2026-12-14", "2026-12-15", 0), day, true), "2 days level, d14 to d15, counting today so far");
  assert.strictEqual(g.blockText(G1, day, true), "4 green days, d15 to d18: +29.4%, counting today so far");
  assert.strictEqual(g.blockText(block("red", 4, "2026-12-11", "2026-12-16", -7.8, true), day, true),
    "4 red days, d11 to d16: -7.8%; it began before the first day shown, counting today so far");
  assert.strictEqual(g.blockText(block("unknown", 1, "2026-12-14", "2026-12-14", null), day, true), "1 day with no known change, d14");
  assert.strictEqual(g.blockText(lv, day, false), "1 day closed level, d14");
  assert.strictEqual(g.blockText(lv, day), "1 day closed level, d14");
});
check("a small move in the longest run is still printed", () => {
  const r = block("red", 1, "2026-12-23", "2026-12-23", -0.04);
  const gr = block("green", 1, "2026-12-24", "2026-12-24", 0.03);
  assert.deepStrictEqual(g.turnsText({ blocks: [r, gr], switches: 1, longest_green: gr, longest_red: r, current: gr }, 2, day), [
    "Changed direction 1 time in 2 sessions.",
    "Longest green run: 1 day, d24 (+0.03%).",
    "Longest red run: 1 day, d23 (-0.04%).",
    "The last session was green.",
  ]);
  assert.strictEqual(g.blockText(r, day), "1 red day, d23: -0.04%");
});
check("the sentences for the screenshot's ten sessions", () => {
  assert.deepStrictEqual(g.turnsText(SHOWN_TURNS, 10, day), [
    "Changed direction 3 times in 10 sessions.",
    "Longest green run: 4 days, d15 to d18 (+29.4%).",
    "Longest red run: 2 days, d21 to d22 (-13.1%).",
    "Green for the last 2 sessions.",
  ]);
});
check("one switch, one day, one session", () => {
  const g1 = block("green", 1, "2026-12-23", "2026-12-23", 2);
  const r1 = block("red", 1, "2026-12-24", "2026-12-24", -1);
  assert.deepStrictEqual(g.turnsText({ blocks: [g1, r1], switches: 1, longest_green: g1, longest_red: r1, current: r1 }, 2, day), [
    "Changed direction 1 time in 2 sessions.",
    "Longest green run: 1 day, d23 (+2.0%).",
    "Longest red run: 1 day, d24 (-1.0%).",
    "The last session was red.",
  ]);
  assert.deepStrictEqual(g.turnsText({ blocks: [r1], switches: 0, longest_green: null, longest_red: r1, current: r1 }, 1, day), [
    "Did not change direction in 1 session.",
    "Longest red run: 1 day, d24 (-1.0%).",
    "The last session was red.",
  ]);
});
check("one colour throughout", () => {
  const all = block("red", 10, "2026-12-11", "2026-12-24", -30);
  assert.deepStrictEqual(g.turnsText({ blocks: [all], switches: 0, longest_green: null, longest_red: all, current: all }, 10, day), [
    "Did not change direction in 10 sessions.",
    "Longest red run: 10 days, d11 to d24 (-30.0%).",
    "Red for the last 10 sessions.",
  ]);
});
check("a run that began before the table", () => {
  // found in review: seven red days of which the table held four read as "Longest red run: 4 days"
  const red = block("red", 4, "2026-12-11", "2026-12-16", -7.8, true);
  const green = block("green", 6, "2026-12-17", "2026-12-24", 9);
  assert.deepStrictEqual(g.turnsText({ blocks: [red, green], switches: 1, longest_green: green, longest_red: red, current: green }, 10, day), [
    "Changed direction 1 time in 10 sessions.",
    "Longest green run: 6 days, d17 to d24 (+9.0%).",
    "Longest red run: 4 days, d11 to d16 (-7.8%), and it began before the first day shown.",
    "Green for the last 6 sessions.",
  ]);
  const all = block("green", 10, "2026-12-11", "2026-12-24", 30, true);
  assert.deepStrictEqual(g.turnsText({ blocks: [all], switches: 0, longest_green: all, longest_red: null, current: all }, 10, day), [
    "Did not change direction in 10 sessions.",
    "Longest green run: 10 days, d11 to d24 (+30.0%), and it began before the first day shown.",
    "Green for all 10 sessions shown, in a run that began earlier.",
  ]);
  const one = block("red", 1, "2026-12-24", "2026-12-24", -1, true);
  assert.strictEqual(g.turnsText({ blocks: [one], switches: 0, longest_green: null, longest_red: one, current: one }, 1, day)[2],
    "The last session was red, in a run that began earlier.");
});
check("a level newest day", () => {
  const gr = block("green", 2, "2026-12-21", "2026-12-22", 4);
  const lv = block("level", 1, "2026-12-23", "2026-12-23", 0);
  assert.deepStrictEqual(g.turnsText({ blocks: [gr, lv], switches: 0, longest_green: gr, longest_red: null, current: null }, 3, day), [
    "Did not change direction in 3 sessions.",
    "Longest green run: 2 days, d21 to d22 (+4.0%).",
    "The last session closed level.",
  ]);
});
check("a day still trading is not said to have closed", () => {
  // found in review: "The last session closed level. Today's bar is still forming"
  const gr = block("green", 2, "2026-12-21", "2026-12-22", 4);
  const lv = block("level", 1, "2026-12-23", "2026-12-23", 0);
  const level = { blocks: [gr, lv], switches: 0, longest_green: gr, longest_red: null, current: null };
  assert.strictEqual(g.turnsText(level, 3, day, true)[2], "Today is level so far.");
  const r1 = block("red", 1, "2026-12-24", "2026-12-24", -1);
  const red = { blocks: [gr, r1], switches: 1, longest_green: gr, longest_red: r1, current: r1 };
  assert.strictEqual(g.turnsText(red, 3, day, true)[3], "Today is red so far.");
  assert.strictEqual(g.turnsText(red, 3, day, false)[3], "The last session was red.");
  assert.strictEqual(g.turnsText(SHOWN_TURNS, 10, day, true)[3], "Green for the last 2 sessions, counting today so far.");
  const all = block("red", 10, "2026-12-11", "2026-12-24", -30, true);
  assert.strictEqual(
    g.turnsText({ blocks: [all], switches: 0, longest_green: null, longest_red: all, current: all }, 10, day, true)[2],
    "Red for the last 10 sessions, counting today so far.");
});
check("an unknown newest day says nothing about the last session", () => {
  const gr = block("green", 2, "2026-12-21", "2026-12-22", 4);
  const un = block("unknown", 1, "2026-12-23", "2026-12-23", null);
  const t = { blocks: [gr, un], switches: 0, longest_green: gr, longest_red: null, current: null };
  assert.strictEqual(g.turnsText(t, 3, day).length, 2);
  assert.strictEqual(g.turnsText(t, 3, day, true).length, 2);
});
check("nothing green or red", () => {
  const lv = block("level", 6, "2026-12-11", "2026-12-18", 0);
  assert.deepStrictEqual(g.turnsText({ blocks: [lv], switches: 0, longest_green: null, longest_red: null, current: null }, 6, day),
    ["No green or red day in 6 sessions."]);
  assert.deepStrictEqual(g.turnsText({ blocks: [], switches: 0, longest_green: null, longest_red: null, current: null }, 0, day),
    ["No green or red day in 0 sessions."]);
});
check("a run with no known move leaves the brackets out", () => {
  const gr = block("green", 2, "2026-12-21", "2026-12-22", null);
  assert.strictEqual(g.turnsText({ blocks: [gr], switches: 0, longest_green: gr, longest_red: null, current: gr }, 2, day)[1],
    "Longest green run: 2 days, d21 to d22.");
});

// =====================================================================
// the model: what the component is told to draw
// =====================================================================
check("one bar per day, oldest first", () => {
  const m = g.graphModel(SHOWN_ANSWER, fmt);
  assert.deepStrictEqual(m.bars.map((b) => b.date), DATES);
  assert.deepStrictEqual(m.bars.map((b) => b.kind), SHOWN.map((c) => (c > 0 ? "up" : "down")));
});
check("an up bar is placed from the bottom, a down bar from the top", () => {
  const m = g.graphModel(SHOWN_ANSWER, fmt);
  const zero = (13.79 / 24.41) * 100;
  const up = m.bars[4];                      // +13.79, the largest rise
  assert.deepStrictEqual(Object.keys(up.style), ["bottom", "height"]);
  near(parseFloat(up.style.bottom), 100 - zero, 1e-6);
  near(parseFloat(up.style.bottom) + parseFloat(up.style.height), 100, 1e-6);
  const down = m.bars[0];                    // -10.62, the largest fall
  assert.deepStrictEqual(Object.keys(down.style), ["top", "height"]);
  near(parseFloat(down.style.top), zero, 1e-6);
  near(parseFloat(down.style.top) + parseFloat(down.style.height), 100, 1e-6);
  assert.ok(Object.values(up.style).concat(Object.values(down.style)).every((v) => v.endsWith("%")));
  near(parseFloat(m.zeroTop), zero, 1e-6);
  assert.ok(m.zeroTop.endsWith("%"));
});
check("a bar says its day, its change and its close", () => {
  const m = g.graphModel(SHOWN_ANSWER, fmt);
  assert.strictEqual(m.bars[4].title, "D12-17: +13.79%, close $5.08, big day");
  assert.strictEqual(m.bars[1].title, "D12-14: -7.31%, close $4.25");
  assert.deepStrictEqual(m.bars.map((b) => b.big), [true, false, false, false, true, false, false, false, false, false]);
});
check("only the newest bar is still forming, and only while the session trades", () => {
  assert.ok(g.graphModel(SHOWN_ANSWER, fmt).bars.every((b) => !b.forming));
  const m = g.graphModel({ ...SHOWN_ANSWER, in_progress: true }, fmt);
  assert.deepStrictEqual(m.bars.map((b) => b.forming), [false, false, false, false, false, false, false, false, false, true]);
  assert.strictEqual(m.bars[9].title, "D12-24: +6.44%, close $5.29, still forming");
  assert.ok(m.sentence.endsWith("Today's bar is still forming, so its colour can change."));
  assert.ok(m.sentence.includes("Green for the last 2 sessions, counting today so far."));
});
check("a level day is a mark on the zero line and an unknown day draws nothing", () => {
  const m = g.graphModel(answer([2, 0, null, -2], null), fmt);
  assert.deepStrictEqual(m.bars.map((b) => b.kind), ["up", "level", "none", "down"]);
  assert.deepStrictEqual(m.bars[1].style, { top: "50%" });
  assert.deepStrictEqual(m.bars[2].style, {});
  assert.strictEqual(m.bars[2].title, "D12-15: --, close $4.35");
});
check("the strip: a block per run, as wide as its days, counted for green and red only", () => {
  const m = g.graphModel(SHOWN_ANSWER, fmt);
  assert.deepStrictEqual(m.runs.map((r) => [r.colour, r.flex, r.label]),
    [["red", "2 1 0%", "2"], ["green", "4 1 0%", "4"], ["red", "2 1 0%", "2"], ["green", "2 1 0%", "2"]]);
  assert.deepStrictEqual(m.runs.map((r) => r.key), ["2026-12-11", "2026-12-15", "2026-12-21", "2026-12-23"]);
  assert.strictEqual(m.runs[1].title, "4 green days, d15 to d18: +29.4%");
  const lv = block("level", 1, "2026-12-15", "2026-12-15", 0);
  const un = block("unknown", 2, "2026-12-16", "2026-12-17", null);
  const mixed = g.graphModel(answer([1, 1, 0, null, null], { blocks: [block("green", 2, "2026-12-11", "2026-12-14", 2), lv, un], switches: 0, longest_green: null, longest_red: null, current: null }), fmt);
  assert.deepStrictEqual(mixed.runs.map((r) => r.label), ["2", "", ""]);
});
check("the sentence counts the sessions that are drawn, whatever their number", () => {
  // found in review: the count was pinned only at ten
  for (const n of [1, 2, 20, 30, 40]) {
    const changes = Array.from({ length: n }, () => 1);
    const d = answer(changes, null);
    const all = block("green", n, d.rows[0].date, d.rows[n - 1].date, 5);
    d.turns = { blocks: [all], switches: 0, longest_green: all, longest_red: null, current: all };
    const m = g.graphModel(d, fmt);
    assert.ok(m.sentence.startsWith(`Did not change direction in ${n} session${n === 1 ? "" : "s"}.`), m.sentence);
    assert.strictEqual(m.label, `Daily change over ${n} session${n === 1 ? "" : "s"}: ${n} up, 0 down.`);
  }
});
check("only the newest block is told its day is still trading", () => {
  const trading = g.graphModel({ ...SHOWN_ANSWER, in_progress: true }, fmt);
  assert.deepStrictEqual(trading.runs.map((r) => r.title.endsWith(", counting today so far")), [false, false, false, true]);
  assert.strictEqual(trading.runs[3].title, "2 green days, d23 to d24: +10.7%, counting today so far");
  assert.ok(g.graphModel(SHOWN_ANSWER, fmt).runs.every((r) => !r.title.includes("so far")));
  const lv = block("level", 1, "2026-12-15", "2026-12-15", 0);
  const gr = block("green", 2, "2026-12-11", "2026-12-14", 2);
  const level = g.graphModel(answer([1, 1, 0], { blocks: [gr, lv], switches: 0, longest_green: gr, longest_red: null, current: null }, { in_progress: true }), fmt);
  assert.deepStrictEqual(level.runs.map((r) => r.title), ["2 green days, d11 to d14: +2.0%", "1 day level, d15, counting today so far"]);
});
check("no runs from the server: bars, no strip, no run sentence", () => {
  for (const turns of [undefined, null]) {
    const m = g.graphModel(answer(SHOWN, turns), fmt);
    assert.strictEqual(m.bars.length, 10);
    assert.deepStrictEqual(m.runs, []);
    assert.strictEqual(m.sentence, "");
    assert.strictEqual(m.note, "A green day closed above the close before it; a red day, below it.");
  }
});
check("no runs from the server while the session trades: the paler bar is still explained", () => {
  // found in review: the note was only added to the run sentences
  const m = g.graphModel(answer(SHOWN, undefined, { in_progress: true }), fmt);
  assert.strictEqual(m.sentence, "Today's bar is still forming, so its colour can change.");
  assert.strictEqual(m.bars[9].forming, true);
});
check("the note names the strip and the amber edge only when they are drawn", () => {
  assert.strictEqual(g.graphModel(SHOWN_ANSWER, fmt).note,
    "A green day closed above the close before it; a red day, below it. The strip under the bars counts the days in each run. A bar with an amber edge is a big day.");
  assert.strictEqual(g.graphModel(answer(SHOWN, SHOWN_TURNS), fmt).note,
    "A green day closed above the close before it; a red day, below it. The strip under the bars counts the days in each run.");
});
check("caption and the words for a screen reader", () => {
  const m = g.graphModel(SHOWN_ANSWER, fmt);
  assert.strictEqual(m.caption, "Each day's change, D12-11 to D12-24, oldest on the left");
  assert.strictEqual(m.label, "Daily change over 10 sessions: 6 up, 4 down.");
  assert.strictEqual(g.graphModel(answer([1], null), fmt).label, "Daily change over 1 session: 1 up, 0 down.");
});
check("the scale's labels", () => {
  const m = g.graphModel(SHOWN_ANSWER, fmt);
  assert.deepStrictEqual(m.axis, { up: "+13.8%", down: "-10.6%", zero: "line" });
  // one-sided windows: the zero label is pinned to the edge the line is on
  assert.deepStrictEqual(g.graphModel(answer([1, 2, 3], null), fmt).axis, { up: "+3.0%", down: null, zero: "bottom" });
  assert.deepStrictEqual(g.graphModel(answer([-1, -2, -3], null), fmt).axis, { up: null, down: "-3.0%", zero: "top" });
  assert.deepStrictEqual(g.graphModel(answer([0, 0], null), fmt).axis, { up: null, down: null, zero: "line" });
  // tiny moves keep their size
  assert.deepStrictEqual(g.graphModel(answer([0.01, 0.02, -0.01], null), fmt).axis, { up: "+0.02%", down: "-0.01%", zero: "line" });
});
check("a label that would sit on the zero label is left out", () => {
  // zero line 10% down: the largest rise's label at the top edge would touch "0%"
  const a = g.graphModel(answer([1, -9], null), fmt).axis;
  assert.deepStrictEqual(a, { up: null, down: "-9.0%", zero: "line" });
  const b = g.graphModel(answer([9, -1], null), fmt).axis;
  assert.deepStrictEqual(b, { up: "+9.0%", down: null, zero: "line" });
  // exactly at the thresholds: 15% and 85% keep both, under 5% and over 95% pin the zero label
  assert.deepStrictEqual(g.graphModel(answer([15, -85], null), fmt).axis, { up: "+15.0%", down: "-85.0%", zero: "line" });
  assert.deepStrictEqual(g.graphModel(answer([85, -15], null), fmt).axis, { up: "+85.0%", down: "-15.0%", zero: "line" });
  assert.deepStrictEqual(g.graphModel(answer([14, -86], null), fmt).axis.up, null);
  assert.deepStrictEqual(g.graphModel(answer([86, -14], null), fmt).axis.down, null);
  assert.strictEqual(g.graphModel(answer([4, -96], null), fmt).axis.zero, "top");
  assert.strictEqual(g.graphModel(answer([5, -95], null), fmt).axis.zero, "line");
  assert.strictEqual(g.graphModel(answer([96, -4], null), fmt).axis.zero, "bottom");
  assert.strictEqual(g.graphModel(answer([95, -5], null), fmt).axis.zero, "line");
});
check("day numbers: always for 10 bars, on wide screens for 20, never beyond", () => {
  const of = (count) => g.graphModel(answer(Array.from({ length: count }, (_, i) => (i % 2 ? 1 : -1)), null), fmt).dayNumbers;
  assert.deepStrictEqual([2, 10, 11, 20, 21, 30, 40].map(of), ["always", "always", "wide", "wide", "never", "never", "never"]);
});
check("nothing to draw", () => {
  assert.strictEqual(g.graphModel(answer([], null), fmt), null);
  assert.strictEqual(g.graphModel({ rows: undefined, in_progress: false, up_days: 0, down_days: 0 }, fmt), null);
});
check("a row with no close does not stop the graph", () => {
  const d = answer([1, -1], null);
  d.rows[0].close = null;
  assert.strictEqual(g.graphModel(d, fmt).bars[0].title, "D12-11: +1.00%, close --");
});

// =====================================================================
// the component: what is on the page
// =====================================================================
check("the page has a column per day, oldest on the left", () => {
  const html = draw(SHOWN_ANSWER);
  assert.deepStrictEqual(tagsWith(html, "data-day").map((t) => attr(t, "data-day")), DATES);
});
check("green bars stand on the line and red bars hang from it", () => {
  const html = draw(SHOWN_ANSWER);
  const bars = tagsWith(html, "data-bar");
  assert.deepStrictEqual(bars.map((t) => attr(t, "data-bar")), SHOWN.map((c) => (c > 0 ? "up" : "down")));
  for (const t of bars) {
    const up = attr(t, "data-bar") === "up";
    const cls = attr(t, "class");
    const style = attr(t, "style");
    assert.ok(up ? /\bbg-emerald-500\b/.test(cls) && !/\bbg-red-500\b/.test(cls) : /\bbg-red-500\b/.test(cls) && !/\bbg-emerald-500\b/.test(cls), cls);
    assert.ok(up ? /^bottom:[\d.]+%;height:[\d.]+%$/.test(style) : /^top:[\d.]+%;height:[\d.]+%$/.test(style), style);
    assert.ok(/\binset-x-px\b/.test(cls) && /\babsolute\b/.test(cls), cls);
  }
});
check("the legend uses the bars' own colours", () => {
  const html = draw(SHOWN_ANSWER);
  const legend = html.slice(0, html.indexOf('data-part="bars"'));
  assert.ok(/bg-emerald-500[^>]*><\/span>closed up/.test(legend), legend);
  assert.ok(/bg-red-500[^>]*><\/span>closed down/.test(legend), legend);
});
check("a big day has an amber edge and no other bar has", () => {
  const bars = tagsWith(draw(SHOWN_ANSWER), "data-bar");
  assert.deepStrictEqual(bars.map((t) => /\bring-amber-300\b/.test(attr(t, "class"))),
    [true, false, false, false, true, false, false, false, false, false]);
});
check("only a bar still forming is drawn paler", () => {
  assert.ok(tagsWith(draw(SHOWN_ANSWER), "data-bar").every((t) => !/\bopacity-60\b/.test(attr(t, "class"))));
  const bars = tagsWith(draw({ ...SHOWN_ANSWER, in_progress: true }), "data-bar");
  assert.deepStrictEqual(bars.map((t) => /\bopacity-60\b/.test(attr(t, "class"))),
    [false, false, false, false, false, false, false, false, false, true]);
});
check("each column says its day when pointed at", () => {
  const cols = tagsWith(draw(SHOWN_ANSWER), "data-day");
  assert.strictEqual(attr(cols[4], "title"), "D12-17: +13.79%, close $5.08, big day");
});
check("a level day is a mark on the line; an unknown day is an empty column", () => {
  const html = draw(answer([2, 0, null, -2], null));
  assert.strictEqual(tagsWith(html, "data-day").length, 4);
  const marks = tagsWith(html, "data-bar");
  assert.deepStrictEqual(marks.map((t) => attr(t, "data-bar")), ["up", "level", "down"]);
  assert.strictEqual(attr(marks[1], "style"), "top:50%");
  assert.ok(/\bbg-zinc-500\b/.test(attr(marks[1], "class")));
});
check("the strip is drawn as the model says", () => {
  const runs = drawnRuns(draw(SHOWN_ANSWER));
  assert.deepStrictEqual(runs.map((r) => [r.colour, r.flex, r.label]),
    [["red", "2 1 0%", "2"], ["green", "4 1 0%", "4"], ["red", "2 1 0%", "2"], ["green", "2 1 0%", "2"]]);
  assert.strictEqual(runs[1].title, "4 green days, d15 to d18: +29.4%");
  for (const r of runs) {
    const both = `${r.box} ${r.text}`;
    assert.ok(r.colour === "green" ? /bg-emerald/.test(r.box) && /text-emerald/.test(r.text) && !/red/.test(both)
      : /bg-red/.test(r.box) && /text-red/.test(r.text) && !/emerald/.test(both), both);
  }
});
check("a run's count is not cut off", () => {
  // Seen in a browser: at 40 sessions on a phone a one-day block is under 7px
  // wide, and a count clipped to the coloured box inside it lost its edges.
  // The count spans the whole block and nothing on the way up hides overflow.
  const html = draw(SHOWN_ANSWER);
  for (const r of drawnRuns(html)) {
    assert.ok(/\binset-0\b/.test(r.text) && /\babsolute\b/.test(r.text), r.text);
    for (const cls of [r.text, r.box, r.cls]) assert.ok(!/overflow-|truncate/.test(cls), cls);
  }
  assert.ok(!/overflow-|truncate/.test(attr(part(html, "runs"), "class")));
});
check("the strip lines up with the bars: nothing takes width from a block or a column", () => {
  // Found in review: a pixel of padding on each side of every block was not
  // part of what the row shares out, so a block was 2px wider than its days
  // and the strip drifted from the bars (by more than two bars on a phone at
  // 40 sessions). Blocks and columns must share their rows' width in plain
  // proportion: no padding, margin, border, gap or fixed width on either.
  const html = draw(SHOWN_ANSWER);
  const runs = drawnRuns(html);
  const cols = tagsWith(html, "data-day");
  assert.ok(runs.length === 4 && cols.length === 10);
  for (const r of runs) assert.ok(!SPACING.test(r.cls), `a run block carries spacing: ${r.cls}`);
  for (const t of cols) {
    assert.ok(!SPACING.test(attr(t, "class")), `a bar column carries spacing: ${attr(t, "class")}`);
    assert.ok(/(^|\s)flex-1(\s|$)/.test(attr(t, "class")) && /(^|\s)min-w-0(\s|$)/.test(attr(t, "class")));
    assert.strictEqual(attr(t, "style"), null);
  }
  for (const r of runs) assert.ok(/(^|\s)min-w-0(\s|$)/.test(r.cls), r.cls);
  // and the two rows are plain flex rows of the same parent, with nothing between their children
  for (const name of ["bars", "runs"]) {
    const cls = attr(part(html, name), "class");
    assert.ok(/(^|\s)flex(\s|$)/.test(cls) && !SPACING.test(cls), `${name}: ${cls}`);
  }
  // the gap between neighbours is drawn inside the block, as it is inside a bar's column
  for (const r of runs) assert.ok(/\binset-x-px\b/.test(r.box) && /\babsolute\b/.test(r.box), r.box);
});
check("the layout that keeps the strip under its bars, stated exactly", () => {
  // Found in review: forbidding the spellings of the last bug (a padding
  // class on a block) let the same bug through under another spelling (a
  // bare border, a divider on the row, a smallest width, a label put in the
  // row, a row drawn right to left). So the shape is stated instead: which
  // element holds which, and exactly which classes each one carries. This
  // check fails on any restyle of these elements, and that is meant: whoever
  // changes them has to look at the page at 40 sessions on a phone, where
  // the strip and the bars were measured within a tenth of a pixel.
  const d = SHOWN_ANSWER;
  const m = g.graphModel(d, fmt);
  const tree = DayGraph({ d, fmt });
  assert.strictEqual(classes(tree), exactly("space-y-2"), "the graph's own box");
  const [barsRow, barsParent] = partOf(tree, "bars");
  const [runsRow, runsParent] = partOf(tree, "runs");
  const [numbersRow, numbersParent] = partOf(tree, "day-numbers");
  // the three rows share one parent, so they share one width
  assert.ok(barsParent && barsParent === runsParent && barsParent === numbersParent, "the rows have one parent");
  assert.strictEqual(classes(barsParent), exactly("min-w-0 flex-1"));
  assert.deepStrictEqual(kids(barsParent), [barsRow, runsRow, numbersRow], "the rows and nothing else, in this order");
  // beside the scale, in a plain row
  const [, plotRow] = findAll(tree, (e) => e === barsParent)[0];
  assert.strictEqual(classes(plotRow), exactly("flex"));
  const [scale, plot] = kids(plotRow);
  assert.strictEqual(kids(plotRow).length, 2);
  assert.strictEqual(plot, barsParent);
  assert.strictEqual(classes(scale), exactly("relative mr-2 h-28 w-11 shrink-0 text-right text-[10px] tabular-nums leading-none text-zinc-500"));

  // the bars' row: the zero line, then one column per day, and nothing else
  assert.strictEqual(classes(barsRow), exactly("relative flex h-28"), "the bars' row");
  const [line, ...cols] = kids(barsRow);
  assert.strictEqual(classes(line), exactly("pointer-events-none absolute inset-x-0 border-t border-zinc-700"));
  assert.deepStrictEqual(line.props.style, { top: m.zeroTop }, "the zero line is where the bars start");
  assert.deepStrictEqual(cols.map((c) => c.props["data-day"]), DATES);
  cols.forEach((c, i) => {
    assert.strictEqual(classes(c), exactly("relative h-full min-w-0 flex-1"), "a bar's column");
    assert.strictEqual(c.props.style, undefined);
    const [bar, ...more] = kids(c);
    assert.strictEqual(more.length, 0);
    const up = SHOWN[i] > 0;
    assert.strictEqual(classes(bar), exactly(`absolute inset-x-px min-h-[2px] rounded-sm ${up ? "bg-emerald-500" : "bg-red-500"}${d.rows[i].big ? " ring-1 ring-inset ring-amber-300" : ""}`), "a bar");
    assert.deepStrictEqual(bar.props.style, m.bars[i].style);
  });

  // the strip's row: one block per run, and nothing else
  assert.strictEqual(classes(runsRow), exactly("mt-1 flex h-5"), "the strip's row");
  const blocks = kids(runsRow);
  assert.deepStrictEqual(blocks.map((b) => b.props["data-run"]), ["red", "green", "red", "green"]);
  blocks.forEach((b, i) => {
    assert.strictEqual(classes(b), exactly("relative h-full min-w-0"), "a strip block");
    assert.deepStrictEqual(b.props.style, { flex: `${d.turns.blocks[i].days} 1 0%` });
    const [box, count, ...more] = kids(b);
    assert.strictEqual(more.length, 0);
    const green = d.turns.blocks[i].colour === "green";
    assert.strictEqual(classes(box), exactly(`absolute inset-x-px inset-y-0 rounded-sm ${green ? "bg-emerald-500/20" : "bg-red-500/20"}`));
    assert.strictEqual(classes(count), exactly(`absolute inset-0 flex items-center justify-center text-[10px] tabular-nums leading-none ${green ? "text-emerald-300" : "text-red-300"}`));
    assert.strictEqual(count.props.children, String(d.turns.blocks[i].days));
  });

  // the day numbers: one per day, shared out as the columns are
  assert.strictEqual(classes(numbersRow), exactly("mt-1 flex text-[10px] tabular-nums leading-none text-zinc-600"));
  const numbers = kids(numbersRow);
  assert.strictEqual(numbers.length, 10);
  for (const n of numbers) assert.strictEqual(classes(n), exactly("min-w-0 flex-1 text-center"));

  // the scale is as tall as the plot and its 0% sits on the zero line
  const [zero] = findAll(scale, (e) => e.props.children === "0%")[0];
  assert.strictEqual(classes(zero), exactly("absolute right-0 -translate-y-1/2"));
  assert.deepStrictEqual(zero.props.style, { top: m.zeroTop });
});
check("the shapes of a level day and of a bar still forming, stated exactly", () => {
  const lv = block("level", 1, "2026-12-14", "2026-12-14", 0);
  const d = answer([2, 0, null, -2], null, { in_progress: true });
  const tree = DayGraph({ d, fmt });
  const [barsRow] = partOf(tree, "bars");
  const [, ...cols] = kids(barsRow);
  assert.strictEqual(cols.length, 4);
  const marks = cols.map((c) => kids(c));
  assert.strictEqual(classes(marks[0][0]), exactly("absolute inset-x-px min-h-[2px] rounded-sm bg-emerald-500"));
  assert.strictEqual(classes(marks[1][0]), exactly("absolute inset-x-px h-0.5 -translate-y-1/2 bg-zinc-500"), "the mark of a level day");
  assert.deepStrictEqual(marks[1][0].props.style, { top: "50%" });
  assert.strictEqual(marks[2].length, 0, "an unknown day has an empty column");
  assert.strictEqual(classes(marks[3][0]), exactly("absolute inset-x-px min-h-[2px] rounded-sm bg-red-500 opacity-60"), "the bar still forming");
  // with no runs and four days there are day numbers and no strip
  assert.strictEqual(partOf(tree, "runs")[0], null);
  // 20 days: the numbers are for wide screens only
  const twenty = DayGraph({ d: answer(Array.from({ length: 20 }, (_, i) => (i % 2 ? 1 : -1)), null), fmt });
  assert.strictEqual(classes(partOf(twenty, "day-numbers")[0]), exactly("mt-1 hidden sm:flex text-[10px] tabular-nums leading-none text-zinc-600"));
  // a grey block: level, or a name this page does not know
  const grey = DayGraph({ d: answer([0], { blocks: [lv], switches: 0, longest_green: null, longest_red: null, current: null }), fmt });
  const [box, count] = kids(kids(partOf(grey, "runs")[0])[0]);
  assert.strictEqual(classes(box), exactly("absolute inset-x-px inset-y-0 rounded-sm bg-zinc-700/30"));
  assert.strictEqual(classes(count), exactly("absolute inset-0 flex items-center justify-center text-[10px] tabular-nums leading-none text-zinc-500"));
});
check("the days in the strip add up to the bars above it", () => {
  for (const d of [SHOWN_ANSWER]) {
    const html = draw(d);
    const days = drawnRuns(html).reduce((a, r) => a + parseInt(r.flex, 10), 0);
    assert.strictEqual(days, tagsWith(html, "data-day").length);
  }
});
check("a colour name this page does not know is drawn grey with no count", () => {
  const odd = { blocks: [block("purple", 2, "2026-12-11", "2026-12-14", 1), block("level", 1, "2026-12-15", "2026-12-15", 0)],
    switches: 0, longest_green: null, longest_red: null, current: null };
  const runs = drawnRuns(draw(answer([1, 1, 0], odd)));
  assert.deepStrictEqual(runs.map((r) => r.label), ["", ""]);
  for (const r of runs) {
    assert.ok(/bg-zinc/.test(r.box) && /text-zinc/.test(r.text) && !/emerald|red/.test(`${r.box} ${r.text}`), `${r.box} ${r.text}`);
  }
});
check("no runs from the server: the bars are drawn and there is no strip", () => {
  for (const turns of [undefined, null]) {
    const html = draw(answer(SHOWN, turns));
    assert.strictEqual(tagsWith(html, "data-bar").length, 10);
    assert.strictEqual(part(html, "runs"), null);
    assert.ok(!html.includes("The strip under the bars"));
  }
});
check("nothing is drawn with no rows", () => {
  assert.strictEqual(draw(answer([], null)), "");
});
check("two rows and forty rows draw", () => {
  assert.strictEqual(tagsWith(draw(answer([1, -1], null)), "data-bar").length, 2);
  const forty = Array.from({ length: 40 }, (_, i) => (i % 3 ? 1.5 : -2));
  assert.strictEqual(tagsWith(draw(answer(forty, null)), "data-bar").length, 40);
});
check("day numbers on the page", () => {
  const of = (count) => {
    const html = draw(answer(Array.from({ length: count }, (_, i) => (i % 2 ? 1 : -1)), null));
    const tag = part(html, "day-numbers");
    return tag ? attr(tag, "class") : null;
  };
  assert.ok(/(^|\s)flex(\s|$)/.test(of(10)) && !/hidden/.test(of(10)));
  assert.ok(/(^|\s)hidden(\s|$)/.test(of(20)) && /(^|\s)sm:flex(\s|$)/.test(of(20)));
  assert.strictEqual(of(30), null);
  assert.strictEqual(of(40), null);
  const html = draw(SHOWN_ANSWER);
  const numbers = html.slice(html.indexOf('data-part="day-numbers"')).match(/<span class="[^"]*">(\d+)<\/span>/g).map((s) => s.replace(/<[^>]+>/g, ""));
  assert.deepStrictEqual(numbers, ["11", "14", "15", "16", "17", "18", "21", "22", "23", "24"]);
});
check("the scale's labels on the page", () => {
  const html = draw(SHOWN_ANSWER);
  assert.ok(html.includes(">+13.8%</span>") && html.includes(">-10.6%</span>") && html.includes(">0%</span>"));
  const allRed = draw(answer([-1, -2, -3], null));
  assert.ok(!allRed.includes(">+") && allRed.includes(">-3.0%</span>"));
  assert.ok(/class="[^"]*\btop-0\b[^"]*">0%<\/span>/.test(allRed), "zero label pinned to the top");
  const allGreen = draw(answer([1, 2, 3], null));
  assert.ok(/class="[^"]*\bbottom-0\b[^"]*">0%<\/span>/.test(allGreen), "zero label pinned to the bottom");
});
check("the sentence and the caption on the page", () => {
  const html = draw(SHOWN_ANSWER);
  assert.ok(html.includes("Changed direction 3 times in 10 sessions. Longest green run: 4 days, d15 to d18 (+29.4%). Longest red run: 2 days, d21 to d22 (-13.1%). Green for the last 2 sessions."));
  assert.ok(html.includes("Each day&#x27;s change, D12-11 to D12-24, oldest on the left"));
  assert.ok(html.includes('aria-label="Daily change over 10 sessions: 6 up, 4 down."'));
  assert.ok(draw({ ...SHOWN_ANSWER, in_progress: true }).includes("Today&#x27;s bar is still forming, so its colour can change."));
});

// =====================================================================
// the card: the graph is on the page the owner opens
// =====================================================================
/** What the card drew: the graph's days and closes left to right, and the table's closes top to bottom. */
function cardParts(html) {
  const body = html.slice(html.indexOf("<tbody"), html.indexOf("</tbody>"));
  return {
    graphs: html.split('data-graph="recent-performance"').length - 1,
    graphAt: html.indexOf('data-graph="recent-performance"'),
    days: tagsWith(html, "data-day").map((t) => attr(t, "data-day")),
    graphCloses: tagsWith(html, "data-day").map((t) => (attr(t, "title").match(/close \$([\d.]+)/) || [])[1]),
    tableRows: (body.match(/<tr/g) || []).length,
    tableCloses: [...body.matchAll(/>\$([\d.]+)<\/td>/g)].map((m) => m[1]),
    // the table's Day column, top to bottom: what it prints and the colour it prints it in
    tableDays: body.split("<tr").slice(1).map((row) => {
      const cells = [...row.matchAll(/<td class="([^"]*)"[^>]*>(.*?)<\/td>/g)];
      const tone = /text-emerald-400/.test(cells[2][1]) ? "up" : /text-red-400/.test(cells[2][1]) ? "down" : "other";
      return [cells[2][2], tone];
    }),
    // the bars, left to right: the change in their words, and what is drawn
    graphDays: tagsWith(html, "data-day").map((t) => {
      const at = html.indexOf(t) + t.length;
      const drawn = (html.slice(at, at + 400).match(/^<div data-bar="([a-z]+)"/) || [])[1];
      return [(attr(t, "title").match(/: ([^,]+), close/) || [])[1], drawn === "up" || drawn === "down" ? drawn : "other"];
    }),
    newestDate: (body.match(/<td class="[^"]*\bwhitespace-nowrap\b[^"]*">([^<]+)</) || [])[1],
  };
}
check("the card draws the graph once, below the peers and above the table", () => {
  const html = drawCard(CARD);
  const c = cardParts(html);
  assert.strictEqual(c.graphs, 1);
  assert.ok(html.indexOf("Same window, against") > 0 && html.indexOf("Same window, against") < c.graphAt, "below the peers");
  assert.ok(c.graphAt < html.indexOf("<table"), "above the table");
});
check("the card's graph shows the table's own days: the same closes, oldest on the left", () => {
  const c = cardParts(drawCard(CARD));
  assert.deepStrictEqual(c.days, DATES);
  assert.strictEqual(c.tableRows, 10);
  const closes = CLOSES.map((x) => x.toFixed(2));
  assert.deepStrictEqual(c.graphCloses, closes);
  assert.deepStrictEqual(c.tableCloses, [...closes].reverse());      // the table is newest first
});
check("the card's graph writes a day as the table does", () => {
  const html = drawCard(CARD);
  const c = cardParts(html);
  assert.ok(c.newestDate && c.newestDate.length > 3, "the table's newest date was not found");
  assert.ok(html.includes(` to ${c.newestDate}, oldest on the left`), `caption does not end on "${c.newestDate}"`);
  assert.ok(html.includes(`title="${c.newestDate}: +6.44%, close $5.29"`), "the newest bar's words");
});
check("each bar says what the table's Day column says for that day, in the same colour", () => {
  const c = cardParts(drawCard(CARD));
  assert.strictEqual(c.tableDays.length, 10);
  assert.deepStrictEqual(c.graphDays, [...c.tableDays].reverse());
  assert.deepStrictEqual(c.graphDays.map((x) => x[1]), SHOWN.map((x) => (x > 0 ? "up" : "down")));
  assert.deepStrictEqual(c.graphDays[9], ["+6.44%", "up"]);
  // with a level day and a day with no known change in the table
  const odd = { ...CARD, rows: CARD.rows.map((r, i) => (i === 3 ? { ...r, change_pct: 0 } : i === 5 ? { ...r, change_pct: null } : r)), turns: null };
  const o = cardParts(drawCard(odd));
  assert.deepStrictEqual(o.graphDays, [...o.tableDays].reverse());
  assert.deepStrictEqual([o.graphDays[3], o.graphDays[5]], [["+0.00%", "other"], ["--", "other"]]);
});
check("the card asks for nothing until it has read the browser, then for its symbol and ten sessions", () => {
  const html = drawCard(CARD);
  assert.deepStrictEqual(card.asked, [["", 10], ["CLSK", 10]]);
  assert.ok(!card.first.includes("data-graph"), "the first draw has no answer to draw");
  assert.strictEqual(cardParts(html).graphs, 1);
});
check("the card asks for the size chosen last time in this browser", () => {
  drawCard(CARD, {}, "40");
  assert.deepStrictEqual(card.asked, [["", 10], ["CLSK", 40]]);
  for (const kept of [null, "", "15", "40.0", "junk"]) {
    drawCard(CARD, {}, kept);
    assert.deepStrictEqual(card.asked, [["", 10], ["CLSK", 10]], `stored ${JSON.stringify(kept)}`);
  }
});
check("the card's request: the route's address, the size asked for, and nothing without a symbol", () => {
  const q = realHook.useRecentPerformance("BRK B", 40);
  assert.deepStrictEqual(q.queryKey, ["recent-performance", "BRK B", 40]);
  assert.deepStrictEqual(q.queryFn(), { address: "/recent-performance/BRK%20B", params: { sessions: 40 } });
  assert.strictEqual(q.enabled, true);
  assert.strictEqual(realHook.useRecentPerformance("", 10).enabled, false);
});
check("the card with no runs from the server still draws the bars and the table", () => {
  for (const turns of [null, undefined]) {
    const html = drawCard({ ...CARD, turns });
    const c = cardParts(html);
    assert.strictEqual(c.graphs, 1);
    assert.strictEqual(tagsWith(html, "data-bar").length, 10);
    assert.strictEqual(part(html, "runs"), null);
    assert.strictEqual(c.tableRows, 10);
  }
});
check("the card draws no graph when it has no table to draw", () => {
  assert.ok(!drawCard({ ...CARD, data_ok: false, note: "No daily bars." }).includes("data-graph"));
  assert.ok(!drawCard(undefined).includes("data-graph"));
  assert.ok(!drawCard(undefined, { isLoading: true }).includes("data-graph"));
  assert.ok(!drawCard(CARD, { isLoading: true }).includes("data-graph"));
});
check("a refresh that failed keeps the graph on the page", () => {
  const html = drawCard(CARD, { isError: true, error: new Error("timed out") });
  assert.ok(html.includes("Not refreshed") && cardParts(html).graphs === 1);
});

// =====================================================================
// the server's own answers, when handed over: the two sides against each other
// =====================================================================
if (answersFile) {
  const handed = JSON.parse(fs.readFileSync(answersFile, "utf8"));
  const cases = handed.answers || {};
  const cards = handed.cards || {};
  const names = Object.keys(cases);
  assert.ok(names.length + Object.keys(cards).length > 0, "no server answers in the file");
  const kindOf = { green: "up", red: "down", level: "level", unknown: "none" };
  for (const name of names) {
    const d = cases[name];
    check(`server answer "${name}": the bars, the strip and the counts agree`, () => {
      const m = g.graphModel(d, fmt);
      assert.deepStrictEqual(m.bars.map((b) => b.date), d.rows.map((r) => r.date));
      assert.strictEqual(m.bars.filter((b) => b.kind === "up").length, d.up_days);
      assert.strictEqual(m.bars.filter((b) => b.kind === "down").length, d.down_days);
      const html = draw(d);
      assert.strictEqual(tagsWith(html, "data-day").length, d.rows.length);
      assert.strictEqual(tagsWith(html, "data-bar").filter((t) => attr(t, "data-bar") === "up").length, d.up_days);
      assert.strictEqual(tagsWith(html, "data-bar").filter((t) => attr(t, "data-bar") === "down").length, d.down_days);
      if (d.turns == null) {
        assert.deepStrictEqual(m.runs, []);
        assert.strictEqual(part(html, "runs"), null);
        return;
      }
      // every day under a block is the block's colour, and the blocks cover the days exactly
      let at = 0;
      for (const b of d.turns.blocks) {
        assert.strictEqual(m.bars[at].date, b.start);
        for (let i = 0; i < b.days; i += 1) assert.strictEqual(m.bars[at + i].kind, kindOf[b.colour], `${name} day ${at + i}`);
        at += b.days;
        assert.strictEqual(m.bars[at - 1].date, b.end);
      }
      assert.strictEqual(at, d.rows.length);
      const runs = drawnRuns(html);
      assert.deepStrictEqual(runs.map((r) => [r.colour, r.flex]), d.turns.blocks.map((b) => [b.colour, `${b.days} 1 0%`]));
      for (const r of runs) assert.ok(!SPACING.test(r.cls), r.cls);
      // the sentence tells the server's count of switches
      const s = d.turns.switches;
      const coloured = d.turns.blocks.some((b) => b.colour === "green" || b.colour === "red");
      const first = !coloured ? "No green or red day in" : s === 0 ? "Did not change direction in" : `Changed direction ${s} time${s === 1 ? "" : "s"} in`;
      const n = d.rows.length;
      assert.ok(m.sentence.startsWith(`${first} ${n} session${n === 1 ? "" : "s"}.`), `${name}: ${m.sentence}`);
      for (const b of [d.turns.longest_green, d.turns.longest_red]) {
        if (b && b.began_earlier) assert.ok(m.sentence.includes("it began before the first day shown"), m.sentence);
      }
    });
  }
  if (cases.shown) {
    check("server answer \"shown\": the owner's ten sessions", () => {
      const m = g.graphModel(cases.shown, fmt);
      assert.deepStrictEqual(m.runs.map((r) => [r.colour, r.label]), [["red", "2"], ["green", "4"], ["red", "2"], ["green", "2"]]);
      assert.ok(m.sentence.startsWith("Changed direction 3 times in 10 sessions. Longest green run: 4 days,"), m.sentence);
      assert.ok(m.sentence.endsWith("Green for the last 2 sessions."), m.sentence);
    });
  }
  for (const name of Object.keys(cards)) {
    const d = cards[name];
    check(`route answer "${name}": the card draws its graph from the table's days`, () => {
      const html = drawCard(d);
      const c = cardParts(html);
      assert.strictEqual(c.graphs, 1);
      assert.ok(c.graphAt < html.indexOf("<table"));
      assert.deepStrictEqual(c.days, d.rows.map((r) => r.date));
      assert.strictEqual(c.tableRows, d.rows.length);
      const closes = d.rows.map((r) => r.close.toFixed(2));
      assert.deepStrictEqual(c.graphCloses, closes);
      assert.deepStrictEqual(c.tableCloses, [...closes].reverse());
      assert.deepStrictEqual(c.graphDays, [...c.tableDays].reverse());
      assert.deepStrictEqual(card.asked, [["", 10], ["CLSK", 10]]);
      assert.strictEqual(tagsWith(html, "data-bar").filter((t) => attr(t, "data-bar") === "up").length, d.up_days);
      assert.strictEqual(tagsWith(html, "data-bar").filter((t) => attr(t, "data-bar") === "down").length, d.down_days);
      const runs = drawnRuns(html);
      if (d.turns == null) {
        assert.strictEqual(runs.length, 0);
      } else {
        assert.deepStrictEqual(runs.map((r) => [r.colour, r.flex]), d.turns.blocks.map((b) => [b.colour, `${b.days} 1 0%`]));
        assert.strictEqual(runs.reduce((a, r) => a + parseInt(r.flex, 10), 0), d.rows.length);
      }
    });
  }
}

console.log(`all ok (${n} checks)`);
