// Measures the Index Outlook page as a real browser lays it out.
//
// Class names cannot measure a page: cards 450 px wide on a 390 px screen,
// and a table cut off at 320 px, were both found by looking. This script
// draws the real page with React's server renderer (as index_outlook.check.cjs
// does), builds the app's own stylesheet for it (globals.css through the
// app's Tailwind config), opens it in headless Chrome at each width from a
// small phone to a wide desktop, and measures where things ended up.
//
//   node index_outlook.layout.cjs <frontend dir> <pages.json> <chrome binary> <work dir>
//
// pages.json lists the pages to measure: [{name, answers, spoil}, ...].
// `answers`, when given, is the file index_outlook.check.cjs takes: its server
// cards are the cards measured. Without it they are this folder's hand-made
// ones. `spoil`, when given as "old=>new", is replaced throughout the drawn
// page before measuring: a test hands in known ways of breaking the layout
// and expects this script to find fault with each.
//
// What came of each page goes to <work dir>/results.json, as {name: {ok,
// said}}: `said` is the line that is also printed. The script ends with 0
// when every page is as meant, and with 1 when one is not.
//
// Chrome is started with no network (every host name fails to resolve) and
// an empty profile of its own in <work dir>. It is started ONCE for all the
// pages: each start can flash an icon in the Dock of a Mac, and sixteen in a
// row (one for each page, as this once did) is a flicker. Each page at each
// width is an iframe of that width in one host page, one page after another;
// the measurements are written into it and read back from --dump-dom.
//
// Not the live page in one way: of the app's shell only <main> is there
// (with the shell's own classes, read from layout.tsx), not the menu or the
// ticker bar above the page. The text is in the system's sans serif, as on
// the live page (the app's stylesheet names no font of its own).

const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { spawnSync } = require("child_process");

const kit = require("./index_outlook.check.cjs");            // reads the frontend folder from the same first argument
const [pagesFile, chrome, work] = process.argv.slice(3);

// 639 and 640, 1279 and 1280: each side of the two breakpoints the page uses (sm and xl)
const WIDTHS = [320, 360, 390, 414, 600, 639, 640, 768, 1024, 1279, 1280, 1536];
const CHROME_MS = Number(process.env.LAYOUT_CHROME_MS) || 120000;         // how long Chrome is given
const SM = 640;
const XL = 1280;

function cardsToMeasure(answersFile) {
  if (answersFile) {
    const { cards, answer } = JSON.parse(fs.readFileSync(answersFile, "utf8"));
    return { ok: true, indexes: Object.values(cards), missing: answer.missing, note: answer.note };
  }
  const today = { ...kit.AVERAGES[0], since: "2026-12-24", periods: 1, under_way: true };
  const open = { ...kit.CARD, symbol: "QQQ", name: "Nasdaq 100", in_progress: true, averages: [today, kit.AVERAGES[1]], patterns: [{ ...kit.PATTERN, so_far: true }] };
  return { ...kit.ANSWER, indexes: [kit.CARD, open, kit.ANSWER.indexes[2], { ...kit.CARD, symbol: "IWM", name: "Russell 2000" }] };
}

async function stylesheet(html) {
  const postcss = kit.fromFrontend("postcss");
  const tailwind = kit.fromFrontend("tailwindcss");
  const config = kit.load(path.join(kit.frontend, "tailwind.config.ts")).default;
  const globals = kit.src("app", "globals.css");
  const built = await postcss([tailwind({ ...config, content: [{ raw: html, extension: "html" }] })])
    .process(fs.readFileSync(globals, "utf8"), { from: globals });
  return built.css;
}

/** Runs in the browser, once for each width: where everything on the page ended up. */
function measure(frame) {
  const doc = frame.contentDocument;
  const view = frame.contentWindow;
  const box = (el) => {
    if (!el) return null;
    const b = el.getBoundingClientRect();
    const round = (v) => Math.round(v * 100) / 100;
    return { l: round(b.left), r: round(b.right), t: round(b.top), b: round(b.bottom), w: round(b.width) };
  };
  const told = (el) => `<${el.tagName.toLowerCase()} class="${el.getAttribute("class") || ""}"> ${(el.textContent || "").slice(0, 40)}`;
  const main = doc.querySelector("main");
  const padding = view.getComputedStyle(main);
  return {
    width: view.innerWidth,
    scrollWidth: doc.documentElement.scrollWidth,
    main: { ...box(main), padL: parseFloat(padding.paddingLeft), padR: parseFloat(padding.paddingRight) },
    intro: box(doc.querySelector('[data-part="intro"]')),
    notes: box(doc.querySelector('[data-part="notes"]')),
    cards: [...doc.querySelectorAll("section[data-index]")].map((card) => {
      const edge = card.getBoundingClientRect();
      const inside = [...card.querySelectorAll("*")];
      return {
        symbol: card.dataset.index,
        box: box(card),
        // anything reaching past the card's own edges
        sticking: inside.filter((el) => { const b = el.getBoundingClientRect(); return b.width > 0 && (b.right > edge.right + 0.5 || b.left < edge.left - 0.5); }).map(told),
        // anything whose words are wider than its own box (cut off, scrolling, or spilling over its neighbour)
        overflowing: inside.filter((el) => el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1).map(told),
        rows: [...card.querySelectorAll("[data-average]")].map((row) => ({
          name: row.dataset.average,
          box: box(row),
          cells: Object.fromEntries([...row.querySelectorAll("[data-cell]")].map((cell) => [cell.dataset.cell, box(cell)])),
        })),
        above: box(card.querySelector('[data-part="above"]')),
        below: box(card.querySelector('[data-part="below"]')),
      };
    }),
  };
}

/** One host page for all the documents: one after another, each at every width at once. */
function hostPage(documents) {
  const asData = (value) => JSON.stringify(value).replace(/</g, "\\u003c");
  return `<!doctype html><html><head><meta charset="utf-8"><title>layout</title></head><body style="margin:0">
<pre id="result">pending</pre>
<script id="documents" type="application/json">${asData(documents)}</script>
<script>
const measure = ${measure.toString()};
const widths = ${JSON.stringify(WIDTHS)};
const documents = JSON.parse(document.getElementById("documents").textContent);
const all = [];
function next() {
  if (all.length === documents.length) {
    document.getElementById("result").textContent = JSON.stringify(all);
    document.getElementById("documents").remove();
    return;
  }
  const results = {};
  for (const width of widths) {
    const frame = document.createElement("iframe");
    frame.style.cssText = "display:block;border:0;height:3000px;width:" + width + "px";
    frame.onload = () => {
      if (!frame.contentDocument || !frame.contentDocument.querySelector("main")) return;
      try { results[width] = measure(frame); } catch (e) { results[width] = { error: String(e) }; }
      if (Object.keys(results).length < widths.length) return;
      document.querySelectorAll("iframe").forEach((drawn) => drawn.remove());
      all.push(widths.map((w) => results[w]));
      next();
    };
    frame.srcdoc = documents[all.length];
    document.body.appendChild(frame);
  }
}
next();
</script></body></html>`;
}

function inChrome(hostFile) {
  const run = spawnSync(chrome, [
    "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
    "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-default-apps",
    "--host-resolver-rules=MAP * ~NOTFOUND", `--user-data-dir=${path.join(work, "chrome-profile")}`,
    "--window-size=1700,1200", "--virtual-time-budget=20000", "--dump-dom", `file://${hostFile}`,
    // a Chrome that hung once outlived the plain signal by three hours: this one cannot be waited out
  ], { encoding: "utf8", timeout: CHROME_MS, killSignal: "SIGKILL", maxBuffer: 256 * 1024 * 1024 });
  if (run.error) throw run.error;
  const found = (run.stdout || "").match(/<pre id="result">([\s\S]*?)<\/pre>/);
  assert.ok(found && found[1] !== "pending", `Chrome gave no measurements (exit ${run.status}): ${(run.stderr || "").slice(-600)}`);
  return JSON.parse(found[1].replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&"));
}

let measurements = 0;
function near(a, b, what, slack = 0.6) {
  measurements += 1;
  assert.ok(Math.abs(a - b) <= slack, `${what}: ${a} against ${b}`);
}
function holds(condition, what) {
  measurements += 1;
  assert.ok(condition, what);
}

/** What the page promises at one width. */
function judge(m, expected) {
  const W = m.width;
  holds(m.scrollWidth <= W, `the page is ${m.scrollWidth} px wide and scrolls sideways`);
  holds(m.cards.length === expected.length, `${m.cards.length} cards drawn, ${expected.length} sent`);
  const left = m.main.l + m.main.padL;
  const right = m.main.r - m.main.padR;
  holds(right <= W + 0.5 && left >= -0.5, `the page's own box runs from ${left} to ${right}`);
  const columns = [...new Set(m.cards.map((c) => Math.round(c.box.l)))];
  holds(columns.length === (W >= XL ? 2 : 1), `${columns.length} column(s) of cards`);
  const cardWidth = W >= XL ? (right - left - 16) / 2 : right - left;                     // gap-4 between two columns
  m.cards.forEach((card, i) => {
    const sent = expected[i];
    const at = `${card.symbol} (card ${i + 1})`;
    holds(card.sticking.length === 0, `${at}: reaches past the card's edge: ${card.sticking.slice(0, 3).join(" | ")}`);
    holds(card.overflowing.length === 0, `${at}: wider than its own box: ${card.overflowing.slice(0, 3).join(" | ")}`);
    holds(card.box.l >= left - 0.5 && card.box.r <= right + 0.5, `${at}: runs from ${card.box.l} to ${card.box.r}, outside ${left} to ${right}`);
    near(card.box.w, cardWidth, `${at}: its width`, 1);
    if (!sent.ok) return;

    // the averages: three parts in line and in columns, the long part under them on a phone and beside them from sm up
    holds(card.rows.length === (sent.averages || []).length, `${at}: ${card.rows.length} rows of averages`);
    for (const row of card.rows) {
      const { name, value, side, since } = row.cells;
      const where = `${at} ${row.name}`;
      near(name.l, row.box.l, `${where}: the name starts the row`);
      // least widths: each column starts at the same place in every row unless a figure is longer than usual
      near(name.w, 56, `${where}: the name's width`);
      holds(value.w >= 63.4, `${where}: the value is ${value.w} px wide, under its least width of 64`);
      holds(side.w >= 95.4, `${where}: the side is ${side.w} px wide, under its least width of 96`);
      if (W <= 320) holds(name.w + value.w + side.w + 16 <= row.box.w + 0.5, `${where}: its three parts do not fit one line at ${W} px`);
      near(value.l, name.r + 8, `${where}: the value follows the name`);
      near(side.l, value.r + 8, `${where}: the side follows the value`);
      near(value.t, name.t, `${where}: the value is on the name's line`, 2);
      near(side.t, name.t, `${where}: the side is on the name's line`, 2);
      if (W < SM) {
        holds(since.t >= name.b - 1, `${where}: "since" should have a line of its own under the rest`);
        near(since.l, row.box.l, `${where}: "since" starts at the row's left`);
        near(since.r, row.box.r, `${where}: "since" has the row's whole width`);
      } else {
        holds(since.t < name.b, `${where}: "since" should be on the row's line`);
        near(since.l, side.r + 8, `${where}: "since" follows the side`);
        near(since.r, row.box.r, `${where}: "since" takes the rest of the row`);
      }
    }

    // the two lists of levels: one under the other on a phone, side by side from sm up
    if (W < SM) {
      holds(card.below.t >= card.above.b - 0.5, `${at}: the levels below should come under the levels above`);
      near(card.below.l, card.above.l, `${at}: the two lists of levels start at the same left`);
    } else {
      near(card.below.t, card.above.t, `${at}: the two lists of levels are side by side`);
      holds(card.below.l >= card.above.r - 0.5, `${at}: the levels below are to the right of the levels above`);
      near(card.below.w, card.above.w, `${at}: the two lists of levels are as wide as each other`, 1);
    }
  });
  holds(m.intro.b <= Math.min(...m.cards.map((c) => c.box.t)) + 0.5, "the page's opening words come above the cards");
  holds(m.notes.t >= Math.max(...m.cards.map((c) => c.box.b)) - 0.5, "the notes come under the cards");
}

/** The page as a document of its own, ready to be opened: the app's shell, its stylesheet, and what React draws. */
async function documentOf(data, spoil) {
  let drawn = kit.drawPage({ data, isLoading: false, isError: false });
  if (spoil) {
    const [was, now] = spoil.split("=>");
    assert.ok(drawn.includes(was), `nothing to spoil: "${was}" is not on the page`);
    drawn = drawn.split(was).join(now);
  }
  const shell = (fs.readFileSync(kit.src("app", "layout.tsx"), "utf8").match(/<main className="([^"]*)"/) || [])[1];
  assert.ok(shell, "the app shell's <main> was not found in layout.tsx");
  const body = `<body class="antialiased bg-background text-foreground"><main class="${shell}">${drawn}</main></body>`;
  const css = await stylesheet(body);
  // two classes of the shell's own, which no spoiling of the page touches
  assert.ok(css.includes(".min-h-screen") && css.includes(".antialiased"), "the stylesheet was not built for the classes on the page");
  return `<!doctype html><html lang="en"><head><meta charset="utf-8">`
    + `<meta name="viewport" content="width=device-width, initial-scale=1"><style>${css}</style></head>${body}</html>`;
}

/** What is to be said of one page's measurements: a line, and whether the page is as meant. */
function verdict(measured, data) {
  measurements = 0;
  if (measured.length !== WIDTHS.length) return { ok: false, said: `FAILED: ${measured.length} widths measured of ${WIDTHS.length}` };
  for (let i = 0; i < WIDTHS.length; i++) {
    const m = measured[i];
    try {
      assert.ok(m && !m.error, `could not be measured: ${m && m.error}`);
      assert.strictEqual(m.width, WIDTHS[i], "the frame is not the width asked for");
      judge(m, data.indexes);
    } catch (e) {
      return { ok: false, said: `FAILED at ${WIDTHS[i]} px: ${e.message}` };
    }
  }
  return { ok: true, said: `layout ok (${WIDTHS.length} widths, ${data.indexes.length} cards, ${measurements} measurements)` };
}

async function main() {
  assert.ok(pagesFile && chrome && work, "usage: node index_outlook.layout.cjs <frontend dir> <pages.json> <chrome binary> <work dir>");
  const pages = JSON.parse(fs.readFileSync(pagesFile, "utf8"));
  assert.ok(pages.length > 0 && new Set(pages.map((p) => p.name)).size === pages.length, "each page to measure needs a name of its own");
  const data = pages.map((p) => cardsToMeasure(p.answers));
  const documents = [];
  for (let i = 0; i < pages.length; i++) documents.push(await documentOf(data[i], pages[i].spoil));
  fs.mkdirSync(work, { recursive: true });
  const hostFile = path.join(work, "layout.html");
  fs.writeFileSync(hostFile, hostPage(documents));
  const measured = inChrome(hostFile);
  assert.strictEqual(measured.length, pages.length, "pages measured");
  const results = {};
  pages.forEach((p, i) => { results[p.name] = verdict(measured[i], data[i]); });
  fs.writeFileSync(path.join(work, "results.json"), JSON.stringify(results, null, 1));
  for (const [name, r] of Object.entries(results)) console.log(`${name}: ${r.said}`);
  if (Object.values(results).some((r) => !r.ok)) process.exitCode = 1;
}

main().catch((e) => {
  process.exitCode = 1;
  console.error(`FAILED: ${e.stack || e}`);
});
