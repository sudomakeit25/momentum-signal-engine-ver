// Checks the web's Index Outlook card, page and hook without a browser.
//
// The web app has no test runner, so this script compiles the TypeScript it
// needs in memory and draws the real components with React's server
// renderer, then reads what ended up on the page.
//
//   node index_outlook.check.cjs <frontend dir> [answers.json]
//
// answers.json, when given, holds answers made by the server's own code
// (tests/test_web_index_outlook.py writes it), so the page is checked
// against what the server really sends and not against a hand-made copy:
//   { "cards":  { name: one index's card },
//     "answer": what GET /market/outlook sends }
// What the page should say is worked out here from each card with this
// script's own few formatters, not with the page's.
//
// Not covered here: how the page is laid out. Class names cannot measure a
// page; this script pins the layout classes of the parts that carry the
// layout, and index_outlook.layout.cjs measures the drawn page in a browser.
// Not covered at all: clicks in a browser (the one button's handler is called directly).

const fs = require("fs");
const path = require("path");
const assert = require("assert");
const Module = require("module");

const frontend = path.resolve(process.argv[2] || "");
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
const src = (...parts) => path.join(frontend, "src", ...parts);
const cardFile = load(src("components", "market", "index-outlook-card.tsx"));
const { IndexOutlookCardView } = cardFile;

// the page, with the hook that fetches and the query client stood in for
const page = { result: null, asked: 0, invalidated: [] };
const Page = load(src("app", "index-outlook", "page.tsx"), {
  "@/hooks/use-index-outlook": { useIndexOutlook: () => { page.asked += 1; return page.result; } },
  "@/components/market/vix-cards": { VixCards: () => fromFrontend("react").createElement("hr", { "data-part": "size-of-days" }) },       // its own check: vix.check.cjs
  "@/components/market/breadth-thrust-card": { BreadthThrustCard: () => fromFrontend("react").createElement("hr", { "data-part": "thrust" }) },      // and breadth_thrust.check.cjs
  "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: (what) => page.invalidated.push(what) }) },
}).default;
// the hook that really fetches, with the query library and the fetch helper stood in
const realHook = load(src("hooks", "use-index-outlook.ts"), {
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

// ---- reading what was drawn ----
const plain = (html) => html.replace(/<[^>]*>/g, "")
  .replace(/&amp;/g, "&").replace(/&#x27;/g, "'").replace(/&quot;/g, '"').replace(/&lt;/g, "<").replace(/&gt;/g, ">");
const inner = (html, re) => { const m = html.match(re); return m ? m[1] : null; };
const each = (html, re) => [...html.matchAll(re)];
const items = (html) => each(html || "", /<li[^>]*>(.*?)<\/li>/gs).map((m) => plain(m[1]));
/** The opening tags that carry `attribute` (with `value`, when given). */
const tags = (html, attribute, value) => each(html, /<[a-z0-9]+\b[^>]*>/g).map((m) => m[0])
  .filter((tag) => (value === undefined ? tag.includes(` ${attribute}="`) : tag.includes(` ${attribute}="${value}"`)));
const classOf = (tag) => inner(tag, / class="([^"]*)"/) ?? "";
/** A class list without its colours and lettering: what is left places and sizes the element. */
const DECORATION = /^(hover:)?(text-(zinc|emerald|red|amber|cyan)-|bg-|border-(zinc|red|amber)-|rounded|font-|tabular-nums$|uppercase$|tracking-|leading-)/;
const layoutOf = (tag) => classOf(tag).split(/\s+/).filter((token) => token && !DECORATION.test(token)).join(" ");

// ---- what the page should say, by this script's own formatters ----
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const day = (iso) => { const [, m, d] = iso.split("-").map(Number); return `${MONTHS[m - 1]} ${d}`; };
const usd = (v) => `$${v.toFixed(2)}`;
const pct = (v, digits = 2) => `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%`;
function since(a) {
  const count = `${a.periods} ${a.unit}${a.periods === 1 ? "" : "s"}`;
  if (a.whole_history) return `for the ${count} read, and longer`;
  if (a.under_way) return a.unit === "week" ? "this week" : "so far today";
  return a.unit === "week" ? `since the week ending ${day(a.since)} (${count})` : `since ${day(a.since)} (${count})`;
}
function patternText(p, inProgress) {
  const up = p.bias === "bullish";
  const side = up ? "above" : "below";
  const state = p.so_far ? "So far today" : p.confirmed ? "Confirmed" : "Not confirmed";
  const level = p.so_far
    ? `${up ? "Above" : "Below"} ${usd(p.level)} so far today; a close ${side} it would confirm it.`
    : `${p.confirmed ? "Closed" : "Needs a close"} ${side} ${usd(p.level)}.`;
  return `${p.name}${up ? "Bullish" : "Bearish"}${state}${level} Measured target ${usd(p.target)} `
    + `(${pct(p.to_target_pct, 1)} from ${inProgress ? "the price so far" : "the close"}).`;
}

const draw = (card) => renderToStaticMarkup(React.createElement(IndexOutlookCardView, { card }));

/** The layout classes of the parts that carry the card's layout: colours aside, exactly these. A card
 *  wider than a phone's screen was first seen in a browser (a table with a minimum width), and a check
 *  that only forbade that spelling let eleven other ways of breaking the layout through. */
const LAYOUT = {
  card: "min-w-0 border p-4",
  averages: "mt-1 text-xs",
  row: "flex flex-wrap items-baseline gap-x-2 gap-y-0.5 border-t py-1.5",
  name: "min-w-14",
  value: "min-w-16 text-right",
  side: "min-w-24 whitespace-nowrap",
  since: "basis-full sm:flex-1",
  levels: "mt-1 grid gap-3 text-xs sm:grid-cols-2",
  level: "py-0.5",
  reading: "mt-3 space-y-1.5 text-xs",
  patterns: "mt-1 space-y-2",
  pattern: "border p-2.5",
  // rows whose parts go to the next line when they do not fit: without flex-wrap they are squeezed instead,
  // which nothing measures as an overflow (the words break inside their boxes)
  head: "flex flex-wrap items-baseline justify-between gap-2",
  badges: "flex flex-wrap items-center gap-x-2 gap-y-1",
  levelRow: "flex items-baseline justify-between gap-3",
};

function cardIsLaidOutAsMeant(card, html) {
  assert.ok(!/ style="/.test(html), "an inline style");
  const all = each(html, / class="([^"]*)"/g).flatMap((m) => m[1].split(/\s+/)).map((token) => token.split(":").pop());
  for (const token of all) {
    // nothing may cut text off or scroll sideways; no part has a fixed width, and only the parts below a least one
    assert.ok(!/^(truncate|overflow-|line-clamp-|min-w-(?!0$|14$|16$|24$)|max-w-|shrink-0|flex-none|size-|w-)/.test(token), `"${token}"`);
  }
  const [section] = tags(html, "data-index");
  assert.strictEqual(layoutOf(section), LAYOUT.card);
  const averages = card.ok && Array.isArray(card.averages) ? card.averages : [];
  const levels = card.ok ? ["above", "below"].flatMap((side) => card.levels?.[side] ?? []) : [];
  // one line that may not wrap for each average's side and each level's price; everything else wraps
  // (a card that could not be worked out has neither: its note wraps like any sentence)
  assert.strictEqual(all.filter((token) => token === "whitespace-nowrap").length, averages.length + levels.length);
  if (!card.ok) return;
  assert.strictEqual(layoutOf(inner(html, /<section[^>]*>(<div[^>]*>)/)), LAYOUT.head);
  for (const m of each(html, /<li[^>]*data-pattern="[^"]*"[^>]*>(<div[^>]*>)/g)) assert.strictEqual(layoutOf(m[1]), LAYOUT.badges);
  for (const m of each(html, /<li[^>]*data-level="[^"]*"[^>]*>(<div[^>]*>)/g)) assert.strictEqual(layoutOf(m[1]), LAYOUT.levelRow);
  assert.strictEqual(each(html, /<li[^>]*data-level="[^"]*"[^>]*><div/g).length, levels.length);
  if (averages.length) assert.strictEqual(layoutOf(tags(html, "data-part", "averages")[0]), LAYOUT.averages);
  const rows = tags(html, "data-average");
  assert.strictEqual(rows.length, averages.length);
  for (const row of rows) assert.strictEqual(layoutOf(row), LAYOUT.row);
  for (const cell of ["name", "value", "side", "since"]) {
    const drawn = tags(html, "data-cell", cell);
    assert.strictEqual(drawn.length, averages.length, cell);
    for (const tag of drawn) assert.strictEqual(layoutOf(tag), LAYOUT[cell], cell);
  }
  assert.strictEqual(layoutOf(tags(html, "data-part", "levels")[0]), LAYOUT.levels);
  for (const tag of tags(html, "data-level")) assert.strictEqual(layoutOf(tag), LAYOUT.level);
  for (const tag of tags(html, "data-part", "reading")) assert.strictEqual(layoutOf(tag), LAYOUT.reading);
  for (const tag of tags(html, "data-part", "patterns")) assert.strictEqual(layoutOf(tag), LAYOUT.patterns);
  for (const tag of tags(html, "data-pattern")) assert.strictEqual(layoutOf(tag), LAYOUT.pattern);
}

/** The card has the fields the page reads, each of the kind the page takes it for
 *  (frontend/src/hooks/use-index-outlook.ts says the same in types, which nothing checks at run time). */
function hasTheFieldsThePageReads(card) {
  const is = (value, kind, what) => assert.strictEqual(typeof value, kind, `${what} should be a ${kind}: ${JSON.stringify(value)}`);
  const isDay = (value, what) => assert.ok(/^\d{4}-\d{2}-\d{2}$/.test(value), `${what} should be a day: ${JSON.stringify(value)}`);
  is(card.symbol, "string", "symbol"); is(card.name, "string", "name"); is(card.ok, "boolean", "ok");
  if (!card.ok) { is(card.note, "string", "note"); return; }
  is(card.price, "number", "price"); isDay(card.day, "day"); is(card.sessions, "number", "sessions");
  is(card.in_progress, "boolean", "in_progress"); is(card.analysis, "boolean", "analysis");
  assert.ok(Array.isArray(card.averages) && Array.isArray(card.patterns) && Array.isArray(card.reading));
  for (const a of card.averages) {
    is(a.name, "string", "average name"); is(a.value, "number", "average value"); is(a.above, "boolean", "average above");
    is(a.distance_pct, "number", "average distance_pct"); isDay(a.since, "average since"); is(a.periods, "number", "average periods");
    is(a.whole_history, "boolean", "average whole_history"); is(a.under_way, "boolean", "average under_way");
    assert.ok(a.unit === "session" || a.unit === "week", `average unit: ${a.unit}`);
  }
  for (const p of card.patterns) {
    is(p.type, "string", "pattern type"); is(p.name, "string", "pattern name"); is(p.level, "number", "pattern level");
    is(p.target, "number", "pattern target"); is(p.to_target_pct, "number", "pattern to_target_pct");
    is(p.confirmed, "boolean", "pattern confirmed"); is(p.so_far, "boolean", "pattern so_far");
    assert.ok(p.bias === "bullish" || p.bias === "bearish", `pattern bias: ${p.bias}`);
    assert.ok(!p.so_far || (p.confirmed && card.in_progress), "so far is said only of a session still open, beyond the level");
  }
  assert.ok(card.rsi.value === null || typeof card.rsi.value === "number", "rsi value");
  const d = card.rsi.divergence;
  if (d !== null) {
    assert.ok(d.kind === "bullish" || d.kind === "bearish", `divergence kind: ${d.kind}`);
    assert.ok(["equal", "lower", "higher"].includes(d.price), `divergence price: ${d.price}`);
    for (const point of [d.first, d.second]) {
      isDay(point.day, "divergence day"); is(point.price, "number", "divergence price"); is(point.rsi, "number", "divergence rsi");
      isDay(point.rsi_day, "divergence rsi_day");
    }
  }
  for (const side of ["above", "below"]) {
    assert.ok(Array.isArray(card.levels[side]), `levels ${side}`);
    for (const l of card.levels[side]) {
      is(l.price, "number", "level price"); is(l.label, "string", "level label"); is(l.reason, "string", "level reason");
      is(l.distance_pct, "number", "level distance_pct");
    }
  }
  for (const line of card.reading) is(line, "string", "sentence");
}

/** Everything a card's data says, found on the drawn card. */
function cardSaysWhatTheServerSent(card) {
  hasTheFieldsThePageReads(card);
  const html = draw(card);
  const text = plain(html);
  assert.ok(!/undefined|NaN|null|Infinity|n\/a\b|\[object/.test(text.replace("RSI (14) n/a", "")), `stray value on the page: ${text}`);
  assert.strictEqual(each(html, /<section[^>]*data-index="([^"]*)"/g).length, 1);
  assert.strictEqual(inner(html, /<section[^>]*data-index="([^"]*)"/), card.symbol);
  const heading = plain(inner(html, /<h2[^>]*>(.*?)<\/h2>/s));
  cardIsLaidOutAsMeant(card, html);

  if (!card.ok) {
    assert.strictEqual(heading, `${card.name} ${card.symbol}`);
    assert.ok(text.endsWith(card.note), text);
    for (const absent of ["Averages", "Pattern in play", "RSI", "Nearest levels", "$", "Read from"]) assert.ok(!text.includes(absent), absent);
    assert.ok(!html.includes("<a "));                         // no chart link for an index with nothing to show
    return;
  }

  assert.strictEqual(heading, `${card.name} ${card.symbol}`);
  assert.strictEqual(inner(html, /<h2[^>]*>.*?<a[^>]*href="([^"]*)"/s), `/chart/${card.symbol}`);
  const priced = `${usd(card.price)}${card.in_progress ? " so far on " : " at the close of "}${day(card.day)}`;
  assert.strictEqual(plain(inner(html, /<p[^>]*data-part="price"[^>]*>(.*?)<\/p>/s)), priced);
  // a session still open is never called a close, in the card's own words (the sentences are the server's)
  const own = plain(html.slice(html.indexOf(">Averages<")));
  if (card.in_progress) {
    for (const wrong of ["from the close", "Above the close", "Below the close"]) assert.ok(!own.includes(wrong), wrong);
    // "Closed above" is said only of a pattern an earlier close had confirmed
    assert.strictEqual(each(own, /Closed (above|below)/g).length, card.patterns.filter((p) => p.confirmed && !p.so_far).length);
  } else {
    assert.ok(!own.includes("so far"), own);
  }

  // the sentences, word for word and in order
  assert.deepStrictEqual(items(inner(html, /<ul[^>]*data-part="reading"[^>]*>(.*?)<\/ul>/s)), card.reading);

  // the averages
  const rows = each(html, /<li[^>]*data-average="([^"]*)"[^>]*>(.*?)<\/li>/gs);
  assert.deepStrictEqual(rows.map((r) => r[1]), card.averages.map((a) => a.name));
  card.averages.forEach((a, i) => {
    assert.strictEqual(plain(rows[i][2]), `${a.name}${usd(a.value)}${a.above ? "Above" : "Below"}${pct(a.distance_pct)}${since(a)}`);
    const cells = Object.fromEntries(each(rows[i][2], /<span[^>]*data-cell="([^"]*)"[^>]*>/g).map((m) => [m[1], m[0]]));
    assert.deepStrictEqual(Object.keys(cells), ["name", "value", "side", "since"]);
    assert.ok(cells.side.includes(a.above ? "text-emerald-400" : "text-red-400"));
    assert.ok(!rows[i][2].includes(a.above ? "text-red-400" : "text-emerald-400"));
  });
  assert.strictEqual(text.includes("Too little history for the averages."), card.averages.length === 0);

  // the patterns
  const drawn = each(html, /<li[^>]*data-pattern="([^"]*)"[^>]*>(.*?)<\/li>/gs);
  assert.deepStrictEqual(drawn.map((m) => m[1]), card.patterns.map((p) => p.type));
  card.patterns.forEach((p, i) => {
    assert.strictEqual(plain(drawn[i][2]), patternText(p, card.in_progress));
    const state = tags(drawn[i][2], "data-part", "state")[0];
    assert.ok(state.includes(p.so_far ? "amber" : p.confirmed ? "emerald" : "bg-zinc-700/40"), state);
  });
  const couldNot = "Patterns and lines could not be worked out for it.";
  const none = "No chart pattern with an open target.";
  const afterReading = plain(html.slice(html.indexOf("Pattern in play")));
  assert.strictEqual(afterReading.includes(couldNot), card.analysis === false);
  assert.strictEqual(afterReading.includes(none), card.analysis !== false && card.patterns.length === 0);

  // RSI against price: each reading on the day it was read, each low or high on its own
  const rsi = plain(inner(html, /<p[^>]*data-part="rsi"[^>]*>(.*?)<\/p>/s));
  const value = card.rsi.value === null ? "n/a" : card.rsi.value.toFixed(1);
  const d = card.rsi.divergence;
  if (d) {
    const bull = d.kind === "bullish";
    assert.strictEqual(rsi,
      `RSI (14) ${value}. ${bull ? "Bullish" : "Bearish"} divergence: RSI ${d.first.rsi.toFixed(1)} on ${day(d.first.rsi_day)}, `
      + `then ${d.second.rsi.toFixed(1)} on ${day(d.second.rsi_day)}, while the price ${bull ? "low" : "high"} was ${d.price} `
      + `(${usd(d.first.price)} on ${day(d.first.day)}, then ${usd(d.second.price)} on ${day(d.second.day)}).`);
  } else {
    assert.strictEqual(rsi, `RSI (14) ${value}. No divergence at the last two lows or highs.`);
  }

  // the nearest levels, each with its reason written out under it
  const price = card.in_progress ? "the price so far" : "the close";
  for (const side of ["above", "below"]) {
    const block = inner(html, new RegExp(`<div[^>]*data-part="${side}"[^>]*>(.*?)</div>(?=<div data-part="below"|</div><p|</div></section)`, "s"));
    assert.ok(plain(block).startsWith(side === "above" ? `Above ${price}` : `Below ${price}`), plain(block));
    const levels = card.levels[side];
    assert.deepStrictEqual(items(block), levels.map((l) => `${l.label}${usd(l.price)} ${pct(l.distance_pct)}${l.reason}`));
    assert.strictEqual(plain(block).includes("None found."), levels.length === 0);
    assert.strictEqual(tags(block, "data-part", "reason").length, levels.filter((l) => l.reason).length);
    assert.ok(!block.includes(" title="));                    // not in a hover title: a phone has no hover
  }

  assert.strictEqual(plain(inner(html, /<p[^>]*data-part="sessions"[^>]*>(.*?)<\/p>/s)), `Read from ${card.sessions} daily bars.`);
  assert.ok(text.endsWith(`Read from ${card.sessions} daily bars.`));
}

// ---- reading source files as parsed code, where a commented-out line is not there ----
function parsed(file) {
  return ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
}
/** Every object written out in a file, as {name: text | {identifier}}. */
function objectsIn(file) {
  const found = [];
  const visit = (node) => {
    if (ts.isObjectLiteralExpression(node)) {
      const o = {};
      for (const p of node.properties) {
        if (!ts.isPropertyAssignment(p) || !ts.isIdentifier(p.name)) continue;
        const v = p.initializer;
        o[p.name.text] = ts.isStringLiteralLike(v) ? v.text : ts.isIdentifier(v) ? { identifier: v.text } : undefined;
      }
      found.push(o);
    }
    ts.forEachChild(node, visit);
  };
  visit(parsed(file));
  return found;
}
function importsFrom(file, module) {
  return parsed(file).statements.filter((s) => ts.isImportDeclaration(s) && s.moduleSpecifier.text === module)
    .flatMap((s) => (s.importClause?.namedBindings?.elements ?? []).map((e) => e.name.text));
}
function startsWithUseClient(file) {
  const first = parsed(file).statements[0];
  return Boolean(first) && ts.isExpressionStatement(first) && ts.isStringLiteral(first.expression) && first.expression.text === "use client";
}

// ------------------------------------------------------------------ fixtures

const AVERAGES = [
  { name: "200-day", unit: "session", value: 732.85, above: true, distance_pct: 1.01, since: "2026-12-23", periods: 2, whole_history: false, under_way: false },
  { name: "20-week", unit: "week", value: 748.07, above: false, distance_pct: -1.05, since: "2026-10-30", periods: 9, whole_history: false, under_way: false },
];
const PATTERN = {
  type: "double_bottom", name: "Double Bottom", bias: "bullish", level: 738.91, confirmed: true, so_far: false, target: 792.79,
  to_target_pct: 7.1,
};
const CARD = {
  symbol: "SPY", name: "S&P 500", ok: true, price: 740.23, day: "2026-12-24", sessions: 420, in_progress: false,
  analysis: true, averages: AVERAGES, patterns: [PATTERN],
  rsi: {
    value: 57.5,
    divergence: {
      kind: "bullish", price: "equal",
      first: { day: "2026-11-20", price: 684.52, rsi: 24.9, rsi_day: "2026-11-20" },
      second: { day: "2026-12-16", price: 685.53, rsi: 31.3, rsi_day: "2026-12-15" },
    },
  },
  levels: {
    above: [{ price: 740.75, label: "Downtrend line", reason: "Downtrend line (5 touches), now $740.75", distance_pct: 0.07 }],
    below: [{ price: 739.78, label: "55-day average", reason: "", distance_pct: -0.06 }],
  },
  reading: ["Closed at $740.23 on Dec 24: above its 200-day average ($732.85) since Dec 23.", "Double Bottom: confirmed by a close above $738.91."],
};
const ANSWER = {
  ok: true,
  indexes: [CARD, { ...CARD, symbol: "QQQ", name: "Nasdaq 100" }, { symbol: "IWM", name: "Russell 2000", ok: false, note: "Its daily bars could not be read." }],
  missing: ["The index's average path.", "Something else."],
  note: "Worked out from the daily bars of the ETF that tracks each index.",
};

function drawPage(result) {
  page.result = result;
  page.asked = 0;
  return renderToStaticMarkup(React.createElement(Page));
}
/** Every element of a drawn tree, components called as they are met. */
function elements(node, out = []) {
  if (Array.isArray(node)) { node.forEach((x) => elements(x, out)); return out; }
  if (!node || typeof node !== "object" || !node.props) return out;
  out.push(node);
  elements(node.props.children, out);
  return out;
}

function runChecks(answersFile) {
  // ------------------------------------------------------------------ the helpers

  check("a day is written short, whatever the viewer's time zone", () => {
    const before = process.env.TZ;
    try {
      for (const zone of ["Pacific/Honolulu", "Pacific/Kiritimati", "America/New_York", "UTC"]) {
        process.env.TZ = zone;
        assert.strictEqual(cardFile.shortDay("2026-12-23"), "Dec 23", zone);
        assert.strictEqual(cardFile.shortDay("2026-01-01"), "Jan 1", zone);
        assert.strictEqual(cardFile.shortDay("2028-02-29"), "Feb 29", zone);
      }
    } finally {
      if (before === undefined) delete process.env.TZ; else process.env.TZ = before;
    }
    assert.strictEqual(cardFile.shortDay("soon"), "soon");
    assert.strictEqual(cardFile.shortDay(""), "");
    assert.strictEqual(cardFile.shortDay(undefined), "");
  });

  check("money and signed percentages", () => {
    assert.strictEqual(cardFile.money(740.2), "$740.20");
    assert.strictEqual(cardFile.money(0.5), "$0.50");
    assert.strictEqual(cardFile.signedPct(1.014), "+1.01%");
    assert.strictEqual(cardFile.signedPct(-0.84), "-0.84%");
    assert.strictEqual(cardFile.signedPct(0), "+0.00%");
    assert.strictEqual(cardFile.signedPct(7.06, 1), "+7.1%");
    assert.strictEqual(cardFile.signedPct(-20, 1), "-20.0%");
    for (const not of ["740.23", null, undefined, NaN, Infinity, {}]) {
      assert.strictEqual(cardFile.money(not), "n/a");
      assert.strictEqual(cardFile.signedPct(not), "n/a");
    }
  });

  check("how long the close has been on its side of an average", () => {
    const a = AVERAGES[0];
    assert.strictEqual(cardFile.sinceText(a), "since Dec 23 (2 sessions)");
    assert.strictEqual(cardFile.sinceText({ ...a, periods: 1 }), "since Dec 23 (1 session)");
    assert.strictEqual(cardFile.sinceText({ ...a, periods: 1, under_way: true }), "so far today");
    assert.strictEqual(cardFile.sinceText({ ...a, unit: "week", since: "2026-10-30", periods: 9 }), "since the week ending Oct 30 (9 weeks)");
    // one week on this side is "this week" only while it is this week; read later, it is dated
    assert.strictEqual(cardFile.sinceText({ ...a, unit: "week", since: "2026-12-18", periods: 1 }), "since the week ending Dec 18 (1 week)");
    assert.strictEqual(cardFile.sinceText({ ...a, unit: "week", periods: 1, under_way: true }), "this week");
    assert.strictEqual(cardFile.sinceText({ ...a, periods: 145, whole_history: true }), "for the 145 sessions read, and longer");
    assert.strictEqual(cardFile.sinceText({ ...a, unit: "week", periods: 1, whole_history: true, under_way: true }), "for the 1 week read, and longer");
    // a count left out or sent as text is "n/a", like any figure that did not arrive as a number
    assert.strictEqual(cardFile.sinceText({ ...a, periods: undefined }), "since Dec 23 (n/a sessions)");
    assert.strictEqual(cardFile.sinceText({ ...a, periods: "1" }), "since Dec 23 (n/a sessions)");
    assert.strictEqual(cardFile.sinceText({ ...a, unit: "week", periods: null, whole_history: true }), "for the n/a weeks read, and longer");
  });

  // ------------------------------------------------------------------ the card

  check("a whole card, as written out here", () => {
    const html = draw(CARD);
    const text = plain(html);
    cardSaysWhatTheServerSent(CARD);
    assert.ok(text.startsWith("S&P 500 SPY$740.23 at the close of Dec 24Closed at $740.23 on Dec 24:"), text);
    for (const said of [
      "200-day$732.85Above+1.01%since Dec 23 (2 sessions)",
      "20-week$748.07Below-1.05%since the week ending Oct 30 (9 weeks)",
      "Double BottomBullishConfirmedClosed above $738.91. Measured target $792.79 (+7.1% from the close).",
      "RSI (14) 57.5. Bullish divergence: RSI 24.9 on Nov 20, then 31.3 on Dec 15, while the price low was equal "
        + "($684.52 on Nov 20, then $685.53 on Dec 16).",
      "Above the closeDowntrend line$740.75 +0.07%Downtrend line (5 touches), now $740.75",
      "Below the close55-day average$739.78 -0.06%",
      "Read from 420 daily bars.",
    ]) assert.ok(text.includes(said), `${said}\n not in\n${text}`);
    // the order on the page: sentences, averages, pattern, RSI, levels, what it was read from
    const at = ["Closed at", "Averages", "Pattern in play", "RSI against price", "Nearest levels", "Read from"].map((s) => text.indexOf(s));
    assert.ok(at.every((p, i) => p >= 0 && (i === 0 || p > at[i - 1])), String(at));
  });

  check("a bearish, unconfirmed pattern and a bearish divergence", () => {
    const card = {
      ...CARD,
      patterns: [{ ...PATTERN, type: "double_top", name: "Double Top", bias: "bearish", level: 95, confirmed: false, target: 80, to_target_pct: -20 }],
      rsi: {
        value: 61.4,
        divergence: {
          kind: "bearish", price: "higher",
          first: { day: "2026-11-03", price: 120.5, rsi: 74.6, rsi_day: "2026-11-02" },
          second: { day: "2026-12-01", price: 124.5, rsi: 66.4, rsi_day: "2026-12-03" },
        },
      },
    };
    cardSaysWhatTheServerSent(card);
    const text = plain(draw(card));
    assert.ok(text.includes("Double TopBearishNot confirmedNeeds a close below $95.00. Measured target $80.00 (-20.0% from the close)."), text);
    assert.ok(text.includes("Bearish divergence: RSI 74.6 on Nov 2, then 66.4 on Dec 3, while the price high was higher "
      + "($120.50 on Nov 3, then $124.50 on Dec 1)."), text);
  });

  check("a card that could not be worked out says why and shows nothing else", () => {
    const card = { symbol: "IWM", name: "Russell 2000", ok: false, note: "Its daily bars could not be read." };
    cardSaysWhatTheServerSent(card);
    assert.strictEqual(plain(draw(card)), "Russell 2000 IWMIts daily bars could not be read.");
    assert.strictEqual(plain(draw({ symbol: "IWM", name: "Russell 2000", ok: false })), "Russell 2000 IWMIts outlook could not be worked out.");
  });

  check("no analysis is not the same as no pattern", () => {
    const without = { ...CARD, analysis: false, patterns: [] };
    cardSaysWhatTheServerSent(without);
    const text = plain(draw(without));
    assert.ok(text.includes("Patterns and lines could not be worked out for it.") && !text.includes("No chart pattern"));
    const none = { ...CARD, patterns: [] };
    cardSaysWhatTheServerSent(none);
    assert.ok(plain(draw(none)).includes("No chart pattern with an open target."));
  });

  check("a session still open: the price so far, and nothing called a close that is not one", () => {
    const today = { ...AVERAGES[0], since: "2026-12-24", periods: 1, under_way: true };
    const card = {
      ...CARD, in_progress: true, averages: [today, AVERAGES[1]],
      patterns: [{ ...PATTERN, so_far: true }, { ...PATTERN, type: "falling_wedge", name: "Falling Wedge", level: 656.28 },
        { ...PATTERN, type: "double_top", name: "Double Top", bias: "bearish", level: 95, confirmed: true, so_far: true, target: 80, to_target_pct: -20 }],
    };
    cardSaysWhatTheServerSent(card);
    const text = plain(draw(card));
    assert.ok(text.includes("$740.23 so far on Dec 24") && !text.includes("at the close of"), text);
    assert.ok(text.includes("200-day$732.85Above+1.01%so far today"), text);
    assert.ok(!text.includes("since Dec 24") && !text.includes("(1 session)"), text);
    assert.ok(text.includes("Double BottomBullishSo far todayAbove $738.91 so far today; a close above it would confirm it. "
      + "Measured target $792.79 (+7.1% from the price so far)."), text);
    assert.ok(text.includes("Double TopBearishSo far todayBelow $95.00 so far today; a close below it would confirm it. "
      + "Measured target $80.00 (-20.0% from the price so far)."), text);
    // one an earlier close had confirmed is still a close: only its distance is from the price so far
    assert.ok(text.includes("Falling WedgeBullishConfirmedClosed above $656.28. Measured target $792.79 (+7.1% from the price so far)."), text);
    assert.ok(text.includes("Above the price so farDowntrend line") && text.includes("Below the price so far55-day average"), text);
    assert.ok(!text.includes("from the close") && !text.includes("Above the close") && !text.includes("Below the close"), text);
    // the same card with the session over says none of it
    const over = plain(draw({ ...card, in_progress: false, averages: AVERAGES, patterns: [PATTERN] }));
    assert.ok(!over.includes("so far") && over.includes("from the close") && over.includes("Above the close"), over);
  });

  check("a session still open, no averages, no RSI, no levels", () => {
    const card = { ...CARD, in_progress: true, averages: [], rsi: { value: null, divergence: null }, levels: { above: [], below: [] } };
    cardSaysWhatTheServerSent(card);
    const text = plain(draw(card));
    assert.ok(text.includes("$740.23 so far on Dec 24"));
    assert.ok(text.includes("Too little history for the averages."));
    assert.ok(text.includes("RSI (14) n/a. No divergence at the last two lows or highs."));
    assert.strictEqual(text.split("None found.").length - 1, 2);
  });

  check("a card with parts left out or of the wrong kind still draws", () => {
    const bare = { symbol: "SPY", name: "S&P 500", ok: true };
    const text = plain(draw(bare));
    assert.ok(!/undefined|NaN|null/.test(text), text);
    assert.ok(text.includes("Too little history for the averages.") && text.includes("RSI (14) n/a."));
    assert.ok(!text.includes("daily bars"));
    // figures sent as text or as nothing are shown as n/a: the page is not taken down by one bad field
    const wrong = {
      ...CARD, price: "740.23", sessions: "420", averages: [{ ...AVERAGES[0], value: "732.85", distance_pct: null }],
      patterns: [{ ...PATTERN, level: null, target: "792.79", to_target_pct: undefined }],
      rsi: { value: "57.5", divergence: { kind: "bullish", price: "equal", first: { day: "2026-11-20" }, second: null } },
      levels: { above: "none", below: [{ label: "Support", reason: "", price: null, distance_pct: "x" }] }, reading: "none",
    };
    const drawn = plain(draw(wrong));
    assert.ok(drawn.includes("200-dayn/aAboven/asince Dec 23 (2 sessions)"), drawn);
    assert.ok(drawn.includes("Closed above n/a. Measured target n/a (n/a from the close)."), drawn);
    assert.ok(drawn.includes("RSI (14) n/a. Bullish divergence: RSI n/a on , then n/a on , while the price low was equal (n/a on Nov 20, then n/a on )."), drawn);
    assert.ok(drawn.includes("Supportn/a n/a") && !drawn.includes("daily bars"), drawn);
  });

  check("the parts that carry the layout have just the layout classes meant", () => {
    const failed = { symbol: "IWM", name: "Russell 2000", ok: false, note: "Its daily bars could not be read." };
    for (const card of [CARD, failed, { ...CARD, analysis: false, patterns: [], averages: [] }, { ...CARD, in_progress: true }]) {
      cardIsLaidOutAsMeant(card, draw(card));
    }
    // and the check itself can fail: each of these was a way to break the layout that only forbidding names let through
    const html = draw(CARD);
    for (const [was, now] of [
      ["basis-full text-zinc-500 sm:flex-1", "text-zinc-500 sm:flex-1"], ["basis-full text-zinc-500 sm:flex-1", "basis-full text-zinc-500"],
      ["flex flex-wrap items-baseline gap-x-2", "flex items-baseline gap-x-2"], ["sm:grid-cols-2", "grid-cols-2"], ["min-w-24 whitespace-nowrap", "min-w-24"], ["min-w-24 whitespace-nowrap", "w-24 whitespace-nowrap"],
      ["min-w-14 ", "min-w-40 "], ["min-w-0 rounded-lg", "rounded-lg"], ['class="text-zinc-400">Downtrend', 'class="text-zinc-400 whitespace-nowrap">Downtrend'],
      ["mt-1 text-xs", "mt-1 text-xs columns-2"], ["mt-3 space-y-1.5", "mt-3 flex space-y-1.5"],
      ["flex flex-wrap items-baseline justify-between gap-2", "flex items-baseline justify-between gap-2"],
      ["flex flex-wrap items-center gap-x-2 gap-y-1", "flex items-center gap-x-2 gap-y-1"],
      ["flex items-baseline justify-between gap-3", "flex w-[30rem] items-baseline justify-between gap-3"],
    ]) {
      assert.ok(html.includes(was), was);
      assert.throws(() => cardIsLaidOutAsMeant(CARD, html.replace(was, now)), assert.AssertionError, `${was} -> ${now}`);
    }
    const note = draw(failed);
    assert.throws(() => cardIsLaidOutAsMeant(failed, note.replace('class="mt-2 text-xs', 'class="mt-2 whitespace-nowrap text-xs')), assert.AssertionError);
    assert.ok(note.includes('class="mt-2 text-xs'));
  });

  // ------------------------------------------------------------------ the page

  check("the page draws a card for each index, in the server's order, then the notes", () => {
    const html = drawPage({ data: ANSWER, isLoading: false, isError: false });
    assert.strictEqual(page.asked, 1);
    assert.deepStrictEqual(each(html, /<section[^>]*data-index="([^"]*)"/g).map((m) => m[1]), ["SPY", "QQQ", "IWM"]);
    const text = plain(html);
    assert.ok(text.startsWith("Index Outlook"), text.slice(0, 80));
    const order = ["Russell 2000 IWM", ANSWER.note, "Not shown here, because the data is not there:", ANSWER.missing[0], ANSWER.missing[1]].map((s) => text.indexOf(s));
    assert.ok(order.every((p, i) => p >= 0 && (i === 0 || p > order[i - 1])), String(order));
    assert.ok(!text.includes("Failed to load data.") && !text.includes("No outlook available.") && !text.includes("None of the indexes"));
    // one column of cards, two on a wide screen: the cards sit straight in that grid
    const [grid] = tags(html, "data-part", "cards");
    assert.strictEqual(classOf(grid), "grid gap-4 xl:grid-cols-2");
    assert.ok(html.includes(`${grid}<section `) && html.split("</section><section ").length === 3);
  });

  check("the page says in its own words what it shows", () => {
    const html = drawPage({ data: ANSWER, isLoading: false, isError: false });
    assert.strictEqual(plain(inner(html, /<div[^>]*data-part="intro"[^>]*>(.*?)<\/div>/s)),
      "Where each index stands against its 200-day, 55-day and 20-week averages, the chart pattern in play with the level "
      + "that confirms it and its measured target, RSI against price, and the nearest levels each side of the close. Above them, how far "
      + "the S&P is expected to move in the next session, how large days are at today's VIX, and how near a breadth thrust is, a rare signal "
      + "for the months ahead, each with its record.");
    // above them, whatever becomes of the index cards
    for (const h of [html, drawPage({ data: undefined, isLoading: false, isError: true }), drawPage({ data: undefined, isLoading: true, isError: false })]) {
      assert.ok(h.includes('</div><hr data-part="size-of-days"/><hr data-part="thrust"/><div '));
    }
  });

  check("the page while loading, on an error, and with nothing", () => {
    const loading = drawPage({ data: undefined, isLoading: true, isError: false });
    assert.ok(!loading.includes("data-index") && !plain(loading).includes("Failed"));
    assert.strictEqual(each(loading, /animate-pulse/g).length, 2);
    assert.ok(loading.includes('<div class="grid gap-4 xl:grid-cols-2"><div class="animate-pulse'), loading);

    const failed = drawPage({ data: undefined, isLoading: false, isError: true });
    assert.ok(plain(failed).includes("Failed to load data.") && plain(failed).includes("Try again"));
    assert.ok(!failed.includes("data-index"));

    // "within two minutes" is the hook's own figure after a failure, with an earlier answer in hand or none
    assert.ok(plain(failed).includes("Failed to load data. The page asks again within two minutes."));
    for (const data of [undefined, { ...ANSWER, indexes: [CARD, CARD] }]) {
      assert.strictEqual(realHook.useIndexOutlook().refetchInterval({ state: { data, status: "error" } }), 2 * 60 * 1000);
    }

    // an error wins over an old answer: the cards on show would be of unknown age
    const stale = drawPage({ data: ANSWER, isLoading: false, isError: true });
    assert.ok(plain(stale).includes("Failed to load data.") && !stale.includes("data-index"));

    const nothing = drawPage({ data: undefined, isLoading: false, isError: false });
    assert.ok(plain(nothing).includes("No outlook available."));
  });

  check("the page says so when not one index could be read", () => {
    const failed = ANSWER.indexes[2];
    const none = { ...ANSWER, ok: false, indexes: [failed, { ...failed, symbol: "SPY", name: "S&P 500" }] };
    const html = drawPage({ data: none, isLoading: false, isError: false });
    const said = "None of the indexes could be read just now. The page asks again within two minutes.";
    assert.strictEqual(plain(inner(html, /<div[^>]*data-part="unread"[^>]*>(.*?)<\/div>/s)), said);
    assert.ok(html.indexOf('data-part="unread"') < html.indexOf("data-index"));       // above the cards, which still say why
    assert.strictEqual(each(html, /data-index=/g).length, 2);
    for (const ok of [true, undefined]) {
      assert.ok(!plain(drawPage({ data: { ...ANSWER, ok }, isLoading: false, isError: false })).includes(said), String(ok));
    }
    // "within two minutes" is the hook's own figure for an answer that is not whole
    assert.strictEqual(realHook.useIndexOutlook().refetchInterval({ state: { data: none } }), 2 * 60 * 1000);
  });

  check("the page draws an answer with parts missing", () => {
    const html = drawPage({ data: { ok: false, note: "n" }, isLoading: false, isError: false });
    assert.ok(!html.includes("data-index") && plain(html).includes("n"));
    assert.ok(!plain(html).includes("Not shown here"));
    const none = drawPage({ data: { ...ANSWER, missing: [] }, isLoading: false, isError: false });
    assert.ok(!plain(none).includes("Not shown here"));
  });

  check("the page draws an answer whose lists are not lists and whose cards are not cards", () => {
    const drawn = (data) => drawPage({ data, isLoading: false, isError: false });
    const symbols = (html) => each(html, /<section[^>]*data-index="([^"]*)"/g).map((m) => m[1]);
    // the cards as an object, what is missing as a sentence: read as none, and the rest of the page is there
    const odd = drawn({ ...ANSWER, indexes: { SPY: CARD }, missing: "nothing" });
    assert.deepStrictEqual(symbols(odd), []);
    assert.ok(plain(odd).includes(ANSWER.note) && !plain(odd).includes("Not shown here") && !plain(odd).includes("nothing"));
    // a card that is nothing, a word or a number is left out; the real ones are drawn, in order
    const holed = drawn({ ...ANSWER, indexes: [null, CARD, "SPY", 7, undefined, { ...CARD, symbol: "QQQ" }] });
    assert.deepStrictEqual(symbols(holed), ["SPY", "QQQ"]);
    // a line that is not a sentence is left out, and the others are listed
    const lines = drawn({ ...ANSWER, missing: [null, "The index's average path.", { a: 1 }, 7] });
    assert.deepStrictEqual(items(inner(lines, /<ul class="mt-1 list-disc[^"]*">(.*?)<\/ul>/s)), ["The index's average path."]);
    assert.ok(!plain(drawn({ ...ANSWER, missing: [null, { a: 1 }] })).includes("Not shown here"));
    // a note that is not a sentence is not printed (an object there took the page down)
    const noted = drawn({ ...ANSWER, note: { text: "n" } });
    assert.deepStrictEqual(symbols(noted), ["SPY", "QQQ", "IWM"]);
    assert.ok(!/\[object|undefined/.test(plain(noted)));
    for (const whole of [[], "no", 7, [CARD]]) assert.ok(!/undefined|NaN|\[object/.test(plain(drawn(whole))), JSON.stringify(whole));
  });

  check("Try again asks for the outlook again", () => {
    page.result = { data: undefined, isLoading: false, isError: true };
    page.invalidated = [];
    const button = elements(Page()).find((e) => e.type === "button");
    assert.ok(button && plain(renderToStaticMarkup(button)) === "Try again");
    button.props.onClick();
    assert.deepStrictEqual(page.invalidated, [{ queryKey: ["index-outlook"] }]);
  });

  // ------------------------------------------------------------------ the hook

  check("the hook asks the outlook route and keeps a whole answer as long as the server does", () => {
    const q = realHook.useIndexOutlook();
    // just these: an `enabled: false` here would leave the page loading for ever
    assert.deepStrictEqual(Object.keys(q).sort(), ["queryFn", "queryKey", "refetchInterval", "staleTime"]);
    assert.deepStrictEqual(q.queryKey, ["index-outlook"]);
    assert.deepStrictEqual(q.queryFn(), { address: "/market/outlook", params: undefined });
    const of = (data) => ({ state: { data, status: data ? "success" : "pending" } });
    const whole = { ...ANSWER, indexes: [CARD, CARD] };
    assert.strictEqual(q.staleTime(of(whole)), 10 * 60 * 1000);
    assert.strictEqual(q.refetchInterval(of(whole)), 10 * 60 * 1000);
    for (const partial of [ANSWER, undefined, { ...ANSWER, indexes: [] }, { ok: false }, { ...ANSWER, indexes: "none" },
      { ...ANSWER, indexes: [{ ...CARD, ok: "yes" }] }]) {
      assert.strictEqual(q.staleTime(of(partial)), 60 * 1000, JSON.stringify(partial));
      assert.strictEqual(q.refetchInterval(of(partial)), 2 * 60 * 1000);
      assert.strictEqual(realHook.isWhole(partial), false);
    }
    assert.strictEqual(realHook.isWhole(whole), true);
    // a card that is nothing among them: not whole, and the hook does not throw (it is asked on every answer)
    for (const cards of [[null], [CARD, null], [undefined, CARD], [7, "SPY"]]) {
      assert.strictEqual(realHook.isWhole({ ...ANSWER, indexes: cards }), false, JSON.stringify(cards));
      assert.strictEqual(q.refetchInterval(of({ ...ANSWER, indexes: cards })), 2 * 60 * 1000);
    }
  });

  // ------------------------------------------------------------------ the source, as parsed code

  check("the page and the hook run in the browser, and the page is linked from the menu and the search", () => {
    // without "use client" the page's hooks do not build; a comment is not a directive
    assert.ok(startsWithUseClient(src("app", "index-outlook", "page.tsx")), "page.tsx");
    assert.ok(startsWithUseClient(src("hooks", "use-index-outlook.ts")), "use-index-outlook.ts");
    const sidebar = src("components", "layout", "sidebar.tsx");
    const inMenu = objectsIn(sidebar).filter((o) => o.href === "/index-outlook");
    assert.deepStrictEqual(inMenu, [{ href: "/index-outlook", label: "Index Outlook", icon: { identifier: "Telescope" } }]);
    assert.ok(importsFrom(sidebar, "lucide-react").includes("Telescope"));
    const inSearch = objectsIn(src("components", "layout", "command-palette.tsx")).filter((o) => o.href === "/index-outlook");
    assert.deepStrictEqual(inSearch, [{ href: "/index-outlook", label: "Index Outlook" }]);
    // the reading itself: a commented-out entry is not found, a live one is
    const scratch = path.join(require("os").tmpdir(), `outlook-parse-${process.pid}.tsx`);
    try {
      fs.writeFileSync(scratch, '// "use client";\nconst a = [\n  // { href: "/x", label: "X" },\n  { href: "/y", label: "Y" },\n];\n');
      assert.deepStrictEqual(objectsIn(scratch), [{ href: "/y", label: "Y" }]);
      assert.strictEqual(startsWithUseClient(scratch), false);
    } finally {
      fs.rmSync(scratch, { force: true });
    }
  });

  // ------------------------------------------------------------------ the server's own answers

  if (answersFile) {
    const { cards, answer, page_holds_seconds: pageHolds } = JSON.parse(fs.readFileSync(answersFile, "utf8"));
    for (const name of Object.keys(cards)) {
      check(`server card "${name}": the page says what the server sent`, () => cardSaysWhatTheServerSent(cards[name]));
    }
    check("the route's answer on the page", () => {
      const html = drawPage({ data: answer, isLoading: false, isError: false });
      assert.deepStrictEqual(each(html, /<section[^>]*data-index="([^"]*)"/g).map((m) => m[1]), answer.indexes.map((c) => c.symbol));
      const text = plain(html);
      assert.ok(!/undefined|NaN|null|\[object/.test(text));
      assert.ok(text.includes(answer.note));
      for (const line of answer.missing) assert.ok(text.includes(line), line);
      for (const card of answer.indexes) {
        cardSaysWhatTheServerSent(card);
        assert.ok(html.includes(draw(card)), card.symbol);       // the card on the page is the card drawn alone
      }
      assert.strictEqual(realHook.isWhole(answer), answer.indexes.length > 0 && answer.indexes.every((c) => c.ok));
      assert.strictEqual(text.includes("None of the indexes could be read just now."), answer.ok === false);
    });
    check("the page shows a whole answer just as long as the server counts on", () => {
      // the age a card states for a price so far counts this hold (the route's _OUTLOOK_PAGE_HOLDS)
      const q = realHook.useIndexOutlook();
      const whole = { state: { data: { ...ANSWER, indexes: [CARD, CARD] }, status: "success" } };
      assert.strictEqual(q.refetchInterval(whole), pageHolds * 1000);
      assert.strictEqual(q.staleTime(whole), pageHolds * 1000);
    });
  }

  console.log(`all ok (${n} checks)`);
}

module.exports = { frontend, fromFrontend, load, src, React, renderToStaticMarkup, drawPage, draw, plain, CARD, ANSWER, AVERAGES, PATTERN };

if (require.main === module) runChecks(process.argv[3]);
