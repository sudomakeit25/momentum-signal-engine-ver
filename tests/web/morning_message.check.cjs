// Checks the Notifications page's Morning message card without a browser.
//   node morning_message.check.cjs <frontend dir> <answer.json>    (written by tests/test_web_morning_message.py)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, src } = require("./load.cjs")(process.argv[2]);
const answer = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const { renderToStaticMarkup } = fromFrontend("react-dom/server");
const card = { result: null };
const again = [];
const { MorningMessageCard } = load(src("components", "notifications", "morning-message-card.tsx"), {
  "@/hooks/use-morning-message": { useMorningMessage: () => card.result },
});
const draw = (result) => { card.result = result; return renderToStaticMarkup(React.createElement(MorningMessageCard)); };
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };

check("the message is shown as it is sent, line for line", () => {
  const html = draw({ data: answer });
  const pre = /<pre class="([^"]*)">([\s\S]*?)<\/pre>/.exec(html);
  assert.ok(pre[1].split(" ").includes("whitespace-pre-wrap"));
  assert.strictEqual(pre[2].replace(/&amp;/g, "&").replace(/&#x27;/g, "'"), answer.text);
  assert.ok(plain(html).includes("Goes to Telegram at 08:30 New York time on trading days, or up to 12 minutes later while something in it is not known. Only while auto alerts are on. None sent yet."));
  assert.ok(plain(draw({ data: { ...answer, wait_minutes: null } })).includes("on trading days. Only while auto alerts are on."));
});
check("when the last one went, and being switched off, are said", () => {
  assert.ok(plain(draw({ data: { ...answer, last_sent: "2026-12-28" } })).includes("Last sent 2026-12-28."));
  const off = plain(draw({ data: { ...answer, enabled: false } }));
  assert.ok(off.includes("Switched off on the server") && !off.includes("Goes to Telegram"));
});
check("what holds it back, and a last one that could not be read, are said", () => {
  const off = plain(draw({ data: { ...answer, held_back: "auto alerts are off", last_sent_known: false } }));
  assert.ok(off.includes("Only while auto alerts are on. It would not go now: auto alerts are off. When the last one went could not be read. This is how"));
  assert.ok(!off.includes("None sent yet"));
  assert.ok(!plain(draw({ data: answer })).includes("would not go now"));
  assert.ok(!plain(draw({ data: { ...answer, enabled: false, held_back: "auto alerts are off" } })).includes("would not go now")); // one reason is enough
});
check("while the server puts it together the page says that, not that it failed", () => {
  const { text, missing, ...rest } = answer;
  const busy = plain(draw({ data: { ...rest, ok: false, note: "The message is being put together. It shows here." } }));
  assert.ok(busy.includes("is being put together. It shows here. Try again") && !busy.includes("could not"));
  assert.ok(plain(draw({ isError: true, data: { note: "old" } })).includes("could not be put together just now"));
});
check("a failure, no text and loading", () => {
  for (const result of [{ isError: true }, { data: {} }, { data: { text: 5 } }, { data: undefined }]) {
    assert.ok(plain(draw(result)).includes("could not be put together just now"));
  }
  assert.ok(!draw({ isLoading: true }).includes("could not"));
});
check("the button asks again", () => {
  card.result = { isError: true, refetch: () => again.push(1) };
  const find = (node) => (Array.isArray(node) ? node.flatMap(find) : !node?.props ? [] : [...(node.type === "button" ? [node] : []), ...find(node.props.children)]);
  const buttons = find(MorningMessageCard());
  assert.strictEqual(plain(renderToStaticMarkup(buttons[0])), "Try again");
  buttons[0].props.onClick();
  assert.deepStrictEqual([buttons.length, again], [1, [1]]);
});
check("the hook's address, and the card is on the page", () => {
  const hook = load(src("hooks", "use-morning-message.ts"), {
    "@tanstack/react-query": { useQuery: (o) => o }, "@/lib/api": { apiFetch: (address) => address },
  }).useMorningMessage();
  assert.strictEqual(hook.queryFn(), "/morning-message");
  assert.strictEqual(hook.staleTime, 300000); // the server keeps one that long
  const next = (data) => hook.refetchInterval({ state: { data } });
  assert.deepStrictEqual([next({ ok: false }), next({ ok: true }), next(undefined), next({})], [15000, false, false, false]); // asks again only while one is being made
  assert.strictEqual(fs.readFileSync(src("app", "notifications", "page.tsx"), "utf8").split("<MorningMessageCard />").length, 2);
});
console.log(`${n} checks passed`);
