// Checks the line of news at the top of every page without a browser, drawn from the server's own answer. React's hooks in it are
// stood in for by a few lines that keep what is set, and its box by one that scrolls as far as a browser's would, so that it can be
// used as a person does: opened, stopped, looked at again the next day. Chicago's clock.
//   TZ=America/Chicago node news_line.check.cjs <frontend dir> <answer.json>    (run by tests/test_web_news_line.py)
const fs = require("fs");
const os = require("os");
const path = require("path");
const assert = require("assert");
const { spawnSync } = require("child_process");
process.env.NEXT_PUBLIC_API_URL = "https://api.test";
const { frontend, fromFrontend, load, noting, plain, src } = require("./load.cjs")(process.argv[2]);
const answer = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const kit = noting([]);

const MORNING = Date.parse("2026-12-30T08:50:00-06:00");
let clock = MORNING;
Date.now = () => clock;
const page = {}, kept = {}, asked = [];
/** The library's element maker, which also notes the keys of the lists and of what is in them: with a new key a list is a new one,
 * its turn starts anew, and a link in it that had the keyboard loses it. */
const keyed = (make) => (type, props, key) => { if (type === "ul") page.keys.push(key); if (type.name === "Item") page.own.push(key); return make(type, props, key); };
/** The box, 1000 wide and 40 from the left, with lists of 3600 in it that have run `gone` to the left. */
const box = {
  clientWidth: 1000, place: 0, gone: 0,
  get scrollLeft() { return this.place; },
  set scrollLeft(x) { this.place = Math.max(0, Math.min(x, page.keys.length * 3600 - 1000)); },
  getBoundingClientRect: () => ({ left: 40 }),
  firstElementChild: { getBoundingClientRect: () => ({ left: 40 - box.gone - box.place }) },
};
global.fetch = (url) => { asked.push(url); return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(answer) }); };      // no request leaves
global.setInterval = (run, every) => { page.timer = { run, every }; return 7; };
global.clearInterval = (timer) => { page.cleared = timer; };
const { NewsLine } = load(src("components", "layout", "news-line.tsx"), {
  react: {
    ...React,
    useState: (first) => { const i = page.at++; if (!(i in page.states)) page.states[i] = typeof first === "function" ? first() : first; return [page.states[i], (v) => { page.states[i] = v; }]; },
    useEffect: (run, deps) => { assert.deepStrictEqual(deps, []); if (!page.ran) { page.ran = true; page.effect = run; } },
    useRef: () => ({ current: page.html === undefined ? null : box }),
  },
  "react-dom": { flushSync: (run) => { run(); draw(); } },
  "react/jsx-runtime": { ...kit.runtime, jsx: keyed(kit.runtime.jsx), jsxs: keyed(kit.runtime.jsxs) },
  "@tanstack/react-query": { useQuery: (given) => { page.query = given; return { data: page.data }; } },
});
const news = load(src("lib", "news-line.ts"));
const draw = () => { page.at = 0; page.keys = []; page.own = []; page.html = kit.draw(React.createElement(NewsLine)).replace(/\u202f/g, " "); return page.html; };
/** A page opened: drawn once without an answer, its effect run, and drawn again with this one. */
const open = (data = answer, { stored = {}, lessMotion = false, blocked = false } = {}) => {
  clock = MORNING;
  Object.keys(kept).forEach((k) => delete kept[k]);
  Object.assign(kept, stored);
  const storage = { getItem: (k) => kept[k] ?? null, setItem: (k, v) => { kept[k] = v; } };
  global.window = {
    get localStorage() { if (blocked) throw new Error("blocked"); return storage; },
    matchMedia: (q) => { assert.strictEqual(q, "(prefers-reduced-motion: reduce)"); return { matches: lessMotion }; },
  };
  Object.assign(page, { states: {}, data: undefined, ran: false, timer: null, cleared: null });
  Object.assign(box, { place: 0, gone: 0 });
  page.first = draw();
  page.end = page.effect();
  page.data = data;
  return draw();
};
const copies = () => [...page.html.matchAll(/<ul([^>]*)>(.*?)<\/ul>/gs)].map(([, tag, inside]) => ({ tag, items: [...inside.matchAll(/<li[^>]*>(.*?)<\/li>/gs)].map((m) => m[1]) }));
const lines = () => copies()[0].items.map(plain);
const made = (name) => kit.made.filter((p) => p[name]);
const press = () => { const [button, ...more] = made("onClick"); assert.ok(button && !more.length); button.onClick(); return draw(); };
const leave = () => { made("onBlur").forEach((p) => p.onBlur({ currentTarget: box })); return box.scrollLeft; };       // the keyboard, or a page opened from it
const turnEnds = (how = "onAnimationIteration") => { made(how)[0][how](); return draw(); };
const moving = () => copies().length === 2;
const item = (title, at, more = {}) => ({ kind: "date", title, day: at && at.slice(0, 10), at, url: null, source: null, ...more });

let n = 0;
const check = async (name, fn) => { try { await fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

(async () => {
  await check("it asks for the news every five minutes, sooner while the server is still reading them or is not up, and for nothing else", async () => {
    open();
    assert.deepStrictEqual(await page.query.queryFn(), answer);
    assert.deepStrictEqual(asked, ["https://api.test/market/news-line"]);
    assert.strictEqual(answer.reading, false);
    const reading = { ...answer, reading: true }, again = (status, data) => page.query.refetchInterval({ state: { status, data } }) / 1000;
    assert.deepStrictEqual([again("success", answer), again("success", reading), again("error"), again("error", answer), again("error", reading), again("pending")],
      [300, 15, 60, 60, 60, 300]);
  });
  await check("without an answer its place is kept, so that the page does not jump, and nothing stands in it", () => {
    open();
    for (const html of [page.first, open({ items: [] })]) {
      assert.strictEqual(plain(html), "");
      assert.ok(/^<section aria-label="Market news" class="[^"]*\bmin-h-7\b[^"]*"><\/section>$/.test(html), html);
    }
  });
  await check("the server's items in its order, in the viewer's own time", () => {
    open();
    assert.deepStrictEqual(lines(), [
      "Today, 1:00 PM CST Fed minutes of the December 8-9 meeting", "Fri, Jan 1 US stock market closed",
      "Fri, Jan 8, 7:30 AM CST Jobs report for December", "Wed, Jan 13, 7:30 AM CST Inflation report (CPI) for December",
      "CNBC 8:41 AM Stocks seesaw as traders brace for Fed minutes: Live updates", "MarketWatch Tue 8:41 PM Oil & bitcoin: the S&P 500's <week>",
    ]);
    assert.deepStrictEqual(kit.unseen(), []);
  });
  await check("today's date stands out, a headline does not", () => {
    open();
    assert.deepStrictEqual(copies()[0].items.map((i) => [...i.matchAll(/text-(amber|cyan|zinc)-(\d+)/g)].map((m) => m[1] + m[2])),
      [["amber400", "zinc100"], ["cyan400", "zinc100"], ["cyan400", "zinc100"], ["cyan400", "zinc100"], ["zinc500", "zinc300"], ["zinc500", "zinc300"]]);
  });
  await check("each leads to its page, in a tab of its own", () => {
    open();
    const links = copies()[0].items.map((i) => /<a href="([^"]*)"([^>]*)>/.exec(i));
    assert.deepStrictEqual(links.map((a) => a && a[1].replace(/&amp;/g, "&")), answer.items.map((i) => i.url));
    assert.strictEqual(links.filter(Boolean).length, 5);
    assert.ok(links.filter(Boolean).every((a) => a[2].includes('target="_blank"') && a[2].includes('rel="noopener noreferrer"') && !a[2].includes("tabindex")));
  });
  await check("two of the same run, the second for the eye only", () => {
    open();
    const [first, second, ...more] = copies();
    assert.deepStrictEqual(more, []);
    assert.deepStrictEqual(second.items.map(plain), first.items.map(plain));
    assert.ok(!first.tag.includes("aria-hidden") && second.tag.includes('aria-hidden="true"'));
    assert.ok(second.items.filter((i) => i.includes("<a ")).every((i) => i.includes('tabindex="-1"')));
    for (const { tag } of [first, second]) {
      for (const c of ["min-w-full", "shrink-0", "animate-news-line", "group-has-[:focus-visible]:animate-none", "[@media(hover:hover)]:group-hover:paused"]) {
        assert.ok(tag.replace(/&amp;/g, "&").split(/[" ]/).includes(c), `${c} in ${tag}`);
      }
      assert.ok(tag.includes(`style="animation-duration:${news.turnSeconds(answer.items)}s;animation-delay:3s"`), tag);
    }
    // What holds it is the pointer or the keyboard on the news, not on the button: that would not seem to start it.
    assert.ok(/<div class="group [^"]*\boverflow-hidden\b/.test(page.html) && page.html.match(/[" ]group[" ]/g).length === 1);
  });
  await check("one row whatever is in it: nothing wraps, and its button keeps its place at the end", () => {
    open();
    for (const change of [() => page.html, press]) {
      change();
      const classes = (tag) => [...page.html.matchAll(new RegExp(`<${tag}[^>]* class="([^"]*)"`, "g"))].map((m) => m[1].split(" "));
      assert.ok(classes("li").length >= 6 && classes("li").every((c) => c.includes("whitespace-nowrap") && c.includes("shrink-0")));
      assert.ok(classes("section")[0].includes("flex") && classes("div")[0].includes("flex-1") && classes("button")[0].includes("shrink-0"));
      assert.ok(page.html.includes(moving() ? "lucide-pause" : "lucide-play") && !page.html.includes(moving() ? "lucide-play" : "lucide-pause"));
    }
    assert.ok(!moving());
  });
  await check("stopped: one, standing still, moved by hand, and so on the next visit", () => {
    open();
    assert.ok(moving() && page.html.includes('aria-label="Stop the news"'));
    press();
    assert.ok(!moving() && !page.html.includes("animat") && /<div class="[^"]*\boverflow-x-auto\b/.test(page.html) && page.html.includes('aria-label="Let the news run"'));
    assert.deepStrictEqual([lines().length, kept], [6, { "mse-news-line": "still" }]);
    open(answer, { stored: { ...kept } });
    assert.ok(!moving());
    press();
    assert.ok(moving());
    assert.deepStrictEqual(kept, { "mse-news-line": "moving" });
  });
  await check("stopped, it goes on showing what it showed, and stays where it is moved to; started again, it begins at its beginning", () => {
    for (const [gone, place] of [[0, 0], [1234, 1234], [2600, 2600], [3100, 2600], [3101, 0], [3599, 0]]) {              // past 3100 it was mostly the second list
      open();
      box.gone = gone;
      press();
      box.gone = 0;                                             // nothing runs any more
      assert.deepStrictEqual([moving(), box.scrollLeft], [false, place], String(gone));
    }
    box.scrollLeft = 500;
    assert.strictEqual(leave(), 500);                           // a headline was opened
    press();
    assert.deepStrictEqual([moving(), box.scrollLeft], [true, 0]);
  });
  await check("standing still, news that comes in leaves the rest in place: a link that has the keyboard keeps it", () => {
    open(answer, { stored: { "mse-news-line": "still" } });
    const before = { keys: page.keys, own: page.own };
    page.data = { items: [answer.items[0], item("Fed holds", "2026-12-30T14:00:00-05:00"), ...answer.items.slice(1)] };
    draw();
    assert.deepStrictEqual([page.keys, page.own.filter((_, i) => i !== 1)], [before.keys, before.own]);
    assert.strictEqual(new Set(page.own).size, 7);
  });
  await check("less motion asked for: still, unless it was started by hand; storage blocked: it runs, and can be stopped", () => {
    open(answer, { lessMotion: true });
    assert.ok(!moving());
    open(answer, { lessMotion: true, stored: { "mse-news-line": "moving" } });
    assert.ok(moving());
    open(answer, { blocked: true, lessMotion: true });
    assert.ok(!moving());
    open(answer, { blocked: true });
    assert.ok(moving());
    press();
    assert.ok(!moving());
  });
  await check("news that comes in waits for the next turn; standing still, it is there at once", () => {
    const later = { items: [item("Fed holds", "2026-12-30T14:00:00-05:00")] }, was = () => lines().length;
    open();
    turnEnds("onAnimationStart");
    page.data = later;
    draw();
    assert.strictEqual(was(), 6);
    const before = page.keys;
    clock += 60000;
    draw();
    assert.deepStrictEqual([page.keys, new Set(before).size], [before, 2]);      // the same lists a minute later: they run on
    turnEnds();
    assert.deepStrictEqual(lines(), ["Today, 1:00 PM CST Fed holds"]);
    assert.ok(page.keys.every((k) => !before.includes(k)), "a turn of another length would jump: its lists have to be new ones");
    page.data = answer;
    draw();
    assert.strictEqual(was(), 1);
    press();
    assert.deepStrictEqual([moving(), was()], [false, 6]);
    page.data = later;
    draw();
    assert.strictEqual(was(), 1);
    press();
    assert.deepStrictEqual([moving(), was()], [true, 1]);
    turnEnds("onAnimationStart");
    page.data = { items: [] };
    draw();
    assert.strictEqual(was(), 1);
    turnEnds();
    assert.strictEqual(plain(page.html), "");
    page.data = answer;                                         // no turn ends while nothing runs: it must not wait for one
    draw();
    assert.strictEqual(was(), 6);
  });
  await check("today ends at midnight, also in a page left open", () => {
    open();
    assert.strictEqual(page.timer.every, 60000);
    for (const [now, first, headline] of [["2026-12-30T23:59:00-06:00", "Today, 1:00 PM CST", "CNBC 8:41 AM"], ["2026-12-31T00:00:00-06:00", "Wed, Dec 30, 1:00 PM CST", "CNBC Wed 8:41 AM"]]) {
      clock = Date.parse(now);
      page.timer.run();
      draw();
      assert.ok(lines()[0].startsWith(`${first} Fed minutes`) && lines()[4].startsWith(`${headline} Stocks`), lines().join("\n"));
    }
    page.end();
    assert.strictEqual(page.cleared, 7);
  });
  await check("a link reached with the keyboard is brought into view, and the line goes back when it is left", () => {
    open();
    box.scrollLeft = 400;                                       // by the browser
    assert.strictEqual(leave(), 0);
  });
  await check("when: today, tomorrow, a date, by the viewer's days; over a change of the clocks", () => {
    const when = (it, now) => news.whenText(it, Date.parse(now)).replace(/\u202f/g, " ");
    const cpi = item("CPI", "2027-03-10T08:30:00-05:00"), fed = item("Fed", "2027-03-17T14:00:00-04:00"), closed = { ...item("closed", null), day: "2027-01-01" };
    assert.deepStrictEqual(["2027-03-08T23:59:00-06:00", "2027-03-09T00:00:00-06:00", "2027-03-10T00:00:00-06:00", "2027-03-10T23:00:00-06:00"].map((t) => when(cpi, t)),
      ["Wed, Mar 10, 7:30 AM CST", "Tomorrow, 7:30 AM CST", "Today, 7:30 AM CST", "Today, 7:30 AM CST"]);
    assert.strictEqual(when(fed, "2027-03-12T09:00:00-06:00"), "Wed, Mar 17, 1:00 PM CDT");                        // summer time from the 14th
    const sunday = item("x", "2027-03-15T00:30:00-05:00");
    assert.deepStrictEqual(["2027-03-13T23:30:00-06:00", "2027-03-14T00:30:00-06:00", "2027-03-14T23:30:00-05:00"].map((t) => when(sunday, t)),
      ["Mon, Mar 15, 12:30 AM CDT", "Tomorrow, 12:30 AM CDT", "Tomorrow, 12:30 AM CDT"]);                          // the 14th has 23 hours
    const autumn = item("x", "2027-11-08T00:30:00-06:00");
    assert.deepStrictEqual(["2027-11-06T00:30:00-05:00", "2027-11-07T00:30:00-05:00", "2027-11-07T23:30:00-06:00"].map((t) => when(autumn, t)),
      ["Mon, Nov 8, 12:30 AM CST", "Tomorrow, 12:30 AM CST", "Tomorrow, 12:30 AM CST"]);                           // the 7th has 25
    // At 11 PM on Wednesday it is Thursday in New York, but the day without a session is not "tomorrow" yet.
    assert.deepStrictEqual(["2026-12-30T23:30:00-06:00", "2026-12-31T00:00:00-06:00", "2026-12-31T23:59:00-06:00", "2027-01-01T00:00:00-06:00", "2027-01-01T22:59:00-06:00"].map((t) => when(closed, t)),
      ["Fri, Jan 1", "Tomorrow", "Tomorrow", "Today", "Today"]);
    process.env.TZ = "Asia/Tokyo";
    try {
      assert.deepStrictEqual(["2026-12-30T23:59:00+09:00", "2026-12-31T00:00:00+09:00", "2027-01-01T00:00:00+09:00", "2027-01-02T09:00:00+09:00"].map((t) => when(closed, t)),
        ["Fri, Jan 1", "Tomorrow", "Today", "Fri, Jan 1"]);     // on Saturday morning there it is still Friday in New York
      assert.strictEqual(when(fed, "2027-03-17T09:00:00+09:00"), "Tomorrow, 3:00 AM GMT+9");
    } finally {
      process.env.TZ = "America/Chicago";
    }
    assert.strictEqual(when(fed, "2027-03-17T09:00:00-05:00"), "Today, 1:00 PM CDT");
    assert.strictEqual(when({ ...item("note", null), kind: "note" }, "2027-12-01T09:00:00-06:00"), "");
  });
  await check("a note stands without a time, and a short line takes its half minute", () => {
    open({ items: [{ ...item("Fed and report dates after December 31, 2027 are not in the app yet", null), kind: "note" }] });
    assert.deepStrictEqual(lines(), ["Fed and report dates after December 31, 2027 are not in the app yet"]);
    assert.strictEqual(news.turnSeconds([]), 30);
    assert.strictEqual(news.turnSeconds(Array(8).fill(item("x".repeat(80), null))), 100);
    assert.strictEqual(news.turnSeconds(Array(8).fill(item("x".repeat(70), null, { source: "0123456789" }))), 100);
  });
  await check("the styles of its movement are made: a turn takes it out by its own width, and the pointer stops it", () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "news-line-"));
    try {
      fs.writeFileSync(path.join(dir, "in.css"), "@tailwind utilities;");
      const r = spawnSync(process.execPath, [fromFrontend.resolve("tailwindcss/lib/cli.js"), "-i", path.join(dir, "in.css"),
        "--content", src("components", "layout", "news-line.tsx"), "-o", path.join(dir, "out.css")], { cwd: frontend, encoding: "utf8" });
      assert.strictEqual(r.status, 0, r.stderr);
      const css = fs.readFileSync(path.join(dir, "out.css"), "utf8").replace(/\\/g, "").replace(/\s+/g, " ");
      for (const part of ["@keyframes news-line { to { transform: translateX(-100%) } }", ".animate-news-line { animation: news-line linear infinite }",
        "@media(hover:hover) { .group:hover .[@media(hover:hover)]:group-hover:paused { animation-play-state: paused } }",
        ".group:has(:focus-visible) .group-has-[:focus-visible]:animate-none { animation: none }", ".min-h-7 {",
        ".[scrollbar-width:none] { scrollbar-width: none }"]) {                        // it would lie over the text
        assert.ok(css.includes(part), `${part} is missing in ${css.slice(0, 3000)}`);
      }
    } finally {
      fs.rmSync(dir, { recursive: true });
    }
  });
  console.log(`${n} checks passed`);
})().catch((e) => { console.error(e); process.exit(1); });
