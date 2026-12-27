// Checks what the web makes of the trades in a broker's file (frontend/src/lib/my-trades.ts and the card on the Journal page) without a browser.
//   node my_trades.check.cjs <frontend dir>    (run by tests/test_web_my_trades.py)
// In the card, React's state, memory and effects are stood in for, so that it can be used step by step: a file chosen, kept, a second one added, all forgotten.
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, plain, src } = require("./load.cjs")(process.argv[2]);
const React = fromFrontend("react");
const { renderToStaticMarkup } = fromFrontend("react-dom/server");
const { Button } = load(src("components", "ui", "button.tsx"));
const { readBrokerFile } = load(src("lib", "broker-file.ts"));
const mt = load(src("lib", "my-trades.ts"));
const CARD = src("components", "journal", "my-trades-card.tsx");
const NY = "America/New_York";
let n = 0;
const failed = (name) => (e) => { console.error(`FAILED: ${name}`); throw e; };
const check = (name, fn) => { try { fn(); } catch (e) { failed(name)(e); } n += 1; };
const cents = (x) => (x === null ? null : Math.round(x * 100) / 100);
const fill = (at, symbol, side, shares, price, more) => ({ at, symbol, side, opens: null, shares, price, fees: 0, account: "a", ...more });
/** The trades in short: stock, direction, shares, price in, shares closed, price out, result. */
const paired = (...fills) => mt.pair(fills).trades.map((t) => [t.symbol, t.direction, t.shares, cents(t.entry), t.closed, cents(t.exit), cents(t.pnl)]);
const T = (time) => `2026-12-21T${time}.000Z`;                                  // 14:30 is the open in New York

// ---- purchases and sales into trades
check("first in, first out, with the fees of the part that was sold and what is left open", () => {
  const { trades, notOpened, aside } = mt.pair([fill("2026-12-01", "A", "buy", 100, 10, { fees: 1 }), fill("2026-12-02", "A", "buy", 100, 20, { fees: 8 }), fill("2026-12-03", "A", "sell", 150, 25, { fees: 3 })]);
  assert.deepStrictEqual(trades.map((t) => [t.at, t.shares, t.closed, t.exit, t.closedAt, t.pnl, cents(t.pct), t.feesKnown, t.aside]),
    [["2026-12-01", 100, 100, 25, "2026-12-03", 1497, 149.7, true, false], ["2026-12-02", 100, 50, 25, "2026-12-03", 245, 24.5, true, false]]);
  assert.deepStrictEqual([notOpened, aside], [{}, {}]);
});
check("the order of the list does not matter, days decide", () => {
  const f = [fill("2026-12-01", "A", "buy", 100, 10), fill("2026-12-02", "A", "sell", 100, 12), fill("2026-12-03", "A", "buy", 50, 11), fill("2026-12-04", "A", "sell", 50, 10)];
  assert.deepStrictEqual(paired(...f), [["A", "up", 100, 10, 100, 12, 200], ["A", "up", 50, 11, 50, 10, -50]]);
  for (const order of [f.slice().reverse(), [f[2], f[0], f[3], f[1]]]) assert.deepStrictEqual(mt.pair(order), mt.pair(f));
  assert.deepStrictEqual(mt.pair([]), { trades: [], notOpened: {}, aside: {} });
});
check("an order filled in parts is one trade: within a minute, or on the day where the file gives only days", () => {
  assert.deepStrictEqual(paired(fill(T("14:35:01"), "A", "buy", 60, 10), fill(T("14:36:01"), "A", "buy", 40, 11), fill(T("14:35:30"), "B", "buy", 5, 1)), [["A", "up", 100, 10.4, 0, null, 0], ["B", "up", 5, 1, 0, null, 0]]);
  assert.deepStrictEqual(paired(fill(T("14:35:01"), "A", "buy", 60, 10), fill(T("14:36:02"), "A", "buy", 40, 11)).length, 2);
  assert.deepStrictEqual(paired(fill("2026-12-21", "A", "buy", 60, 10), fill("2026-12-21", "A", "buy", 40, 11), fill("2026-12-22", "A", "buy", 1, 12)).map((t) => t[2]), [100, 1]);
  assert.deepStrictEqual(paired(fill("2026-12-21", "A", "buy", 60, 10), fill(T("14:35:01"), "A", "buy", 40, 11)).length, 2);                                                // a day is not a time
});
check("a purchase does not join one that was already sold in part, one of another account, or a short sale", () => {
  assert.deepStrictEqual(paired(fill(T("14:35:01"), "A", "buy", 60, 10), fill(T("14:35:20"), "A", "sell", 10, 11), fill(T("14:35:40"), "A", "buy", 40, 11)).map((t) => [t[2], t[4]]), [[60, 10], [40, 0]]);
  const two = mt.pair([fill(T("14:35:01"), "A", "buy", 60, 10, { account: "x" }), fill(T("14:35:01"), "A", "buy", 40, 10, { account: "y" })]).trades;
  assert.deepStrictEqual([two.length, new Set(two.map((t) => t.key)).size], [2, 2]);                                                         // each with a key of its own
  assert.deepStrictEqual(paired(fill(T("14:35:01"), "A", "sell", 60, 10, { opens: true }), fill(T("14:35:02"), "A", "buy", 70, 10)).map((t) => [t[1], t[2], t[4]]), [["down", 60, 60], ["up", 10, 0]]);
});
check("a sale of shares the files do not show being bought is not a short sale", () => {
  const p = mt.pair([fill("2026-12-01", "A", "sell", 100, 10), fill("2026-12-02", "A", "buy", 100, 9), fill("2026-12-03", "B", "buy", 7, 9, { opens: false })]);
  assert.deepStrictEqual([p.trades.length, p.trades[0].direction, p.trades[0].closed, p.notOpened], [1, "up", 0, { A: 100, B: 7 }]);
});
check("a short sale that loses, and one larger than what was held", () => {
  assert.deepStrictEqual(paired(fill("2026-12-01", "A", "sell", 100, 10, { opens: true, fees: 2 }), fill("2026-12-02", "A", "buy", 100, 12, { fees: 1 })), [["A", "down", 100, 10, 100, 12, -203]]);
  assert.deepStrictEqual(paired(fill("2026-12-01", "A", "buy", 10, 10), fill("2026-12-02", "A", "sell", 30, 11, { opens: true })), [["A", "up", 10, 10, 10, 11, 10], ["A", "down", 20, 11, 0, null, 0]]);
});
check("two accounts do not close each other's shares, nor are the shares of one looked at for a split in the other", () => {
  const [bought, sold] = [fill("2026-12-21", "A", "buy", 100, 12, { account: "x" }), fill("2026-12-22", "A", "sell", 100, 13, { account: "y" })];
  assert.deepStrictEqual([mt.pair([bought, sold]).trades[0].closed, mt.pair([bought, sold]).notOpened, mt.pair([bought, { ...sold, account: "x" }]).trades[0].closed], [0, { A: 100 }, 100]);
  const far = mt.pair([bought, fill("2026-12-21", "A", "buy", 100, 48, { account: "y" }), { ...sold, price: 50 }]);                                    // four times what x paid, not what y did
  assert.deepStrictEqual([far.trades.map((t) => [t.entry, t.closed, t.pnl]), far.aside], [[[12, 0, 0], [48, 100, 200]], {}]);
});
check("fees that a file does not give are said to be missing, from either side of a trade", () => {
  const known = (a, b) => mt.pair([fill("2026-12-21", "A", "buy", 100, 12, { fees: a }), fill("2026-12-22", "A", "sell", 100, 13, { fees: b })]).trades.map((t) => [t.feesKnown, t.pnl])[0];
  assert.deepStrictEqual([known(1, 2), known(null, 2), known(1, null)], [[true, 97], [false, 98], [false, 99]]);
  assert.deepStrictEqual(mt.pair([fill("2026-12-21", "A", "buy", 1, 12), fill("2026-12-21", "A", "buy", 1, 12, { fees: null })]).trades[0].feesKnown, false);     // one part of the order
});

// ---- shares held through a split
const split = (at, symbol) => fill(at, symbol, "split", 0, 0, { account: "" });
check("shares held through a split are set aside, in every account; what was sold before it counts, and so does what comes after", () => {
  const p = mt.pair([fill("2026-12-01", "A", "buy", 100, 100, { account: "x" }), fill("2026-12-02", "A", "sell", 40, 110, { account: "x" }), fill("2026-12-03", "A", "buy", 5, 100, { account: "y" }), fill("2026-12-03", "B", "buy", 7, 1),
    split("2026-12-10", "A"), fill("2026-12-11", "A", "sell", 600, 11, { account: "x" }), fill("2026-12-14", "A", "buy", 10, 12), fill("2026-12-15", "A", "sell", 10, 13)]);
  assert.deepStrictEqual(p.trades.map((t) => [t.symbol, t.shares, t.closed, t.aside, cents(t.pnl)]), [["A", 100, 40, true, 400], ["A", 5, 0, true, 0], ["B", 7, 0, false, 0], ["A", 10, 10, false, 10]]);
  assert.deepStrictEqual([p.aside, p.notOpened], [{ A: 65 }, {}]);
});
check("a split that no file shows is told by a price no stock reaches in that time", () => {
  const aside = (bought, from, sold, to) => Object.keys(mt.pair([fill(from, "A", "buy", 100, bought), fill(to, "A", "sell", 100, sold)]).aside).length > 0;
  assert.deepStrictEqual([aside(10, "2026-12-01", 35, "2026-12-21"), aside(35, "2026-12-01", 10, "2026-12-21"), aside(0.5, "2026-12-01", 40, "2026-12-18"), aside(10, "2026-12-01", 30.1, "2026-12-21")], [true, true, true, true]);
  assert.deepStrictEqual([aside(10, "2026-12-01", 29, "2026-12-02"), aside(10, "2026-12-21", 35, "2026-12-21"), aside(10, "2026-10-21", 31, "2026-12-21"), aside(10, "2025-12-01", 160, "2026-12-01"), aside(10, "2025-12-01", 180, "2026-12-01")],
    [false, false, false, false, true]);                                        // below three times; a wild day; two months; 16 and 18 times in a year
  assert.strictEqual(aside(10, T("14:35:00"), 35, T("20:00:00")), false);
});
check("a trade that is closed is left alone, however far the stock goes after it", () => {
  const p = mt.pair([fill("2026-12-01", "A", "buy", 100, 10), fill("2026-12-02", "A", "sell", 100, 11), fill("2026-12-03", "A", "buy", 100, 40), fill("2026-12-04", "A", "sell", 100, 41)]);
  assert.deepStrictEqual([p.trades.map((t) => [t.pnl, t.aside]), p.aside], [[[100, false], [100, false]], {}]);
});
check("or by several times the shares sold at that part of the price", () => {
  const sold = (shares, price, day = "2026-12-18") => { const p = mt.pair([fill("2026-12-01", "A", "buy", 60, 100), fill("2026-12-02", "A", "buy", 40, 100), fill(day, "A", "sell", shares, price)]); return [p.aside.A ?? 0, p.notOpened.A ?? 0]; };
  assert.deepStrictEqual([sold(200, 51), sold(150, 66), sold(250, 41), sold(200, 62)], [[100, 0], [100, 0], [100, 0], [100, 0]]);
  assert.deepStrictEqual([sold(200, 100), sold(130, 77), sold(170, 59), sold(200, 34), sold(100, 51), sold(200, 51, "2026-12-02")], [[0, 100], [0, 30], [0, 70], [0, 100], [0, 0], [0, 100]]);     // shares from elsewhere; not a split's number; the same day
});
check("a price that fell by a third or rose by half overnight is counted, and pointed out", () => {
  const may = (bought, sold, to = "2026-12-02") => mt.pair([fill("2026-12-01", "A", "buy", 1, bought), fill(to, "A", "sell", 1, sold)]).trades.map(mt.maySplit)[0];
  assert.deepStrictEqual([may(100, 50), may(50, 100), may(100, 66.7), may(100, 150), may(100, 68), may(100, 149), may(100, 50, "2026-12-01")], [true, true, true, true, false, false, false]);
  assert.strictEqual(mt.maySplit(mt.pair([fill("2026-12-01", "A", "buy", 1, 10)]).trades[0]), false);
});

// ---- a second file
/** What is kept after a file is added; `from`: the account the user says it is from. */
const put = (kept, file, from) => mt.add(kept, file, from).joined;
const count = ({ fresh, known, alike }) => [fresh.length, known.length, alike.map((a) => [a.old.length, a.now.length])];
/** Closed trades, those that made money, the result, shares still open. */
const outcome = (fills) => { const { trades } = mt.pair(fills), s = mt.summary(trades, {}).all; return [s.closed, s.won, cents(s.pnl), trades.reduce((sum, t) => sum + t.shares - t.closed, 0)]; };
const on = (account, ...fills) => fills.map((f) => (f.side === "split" ? f : { ...f, account }));
check("the same file twice adds nothing; two like purchases in one file are two", () => {
  const f = [fill("2026-12-01", "A", "buy", 100, 10), fill("2026-12-01", "A", "buy", 100, 10), split("2026-12-02", "A"), fill("2026-12-03", "A", "sell", 200, 11)];
  const [first, again] = [mt.add([], f), mt.add(f, f)];
  assert.deepStrictEqual([count(first), first.joined, first.news, first.account, first.another], [[4, 0, []], f, true, "a", "a"]);
  assert.deepStrictEqual([count(again), again.joined, again.news, again.account, again.another, again.elsewhere], [[0, 4, []], f, false, "a", "a+", 0]);
  assert.deepStrictEqual([count(mt.add(f.slice(0, 1), f.slice(0, 2))), put(f.slice(0, 1), f.slice(0, 2)).length, mt.add(f.slice(0, 1), f.slice(0, 2)).elsewhere], [[1, 1, []], 2, 0]);        // one kept, two in the new file
  const more = [f[3], fill("2026-11-30", "A", "buy", 1, 9)];
  assert.deepStrictEqual([count(mt.add(f, more)), put(f, more).map((x) => x.at)], [[1, 1, []], ["2026-11-30", ...f.map((x) => x.at)]]);
  const none = mt.add(f, []);
  assert.deepStrictEqual([count(none), none.joined, none.news, none.account], [[0, 0, []], f, false, null]);
  assert.deepStrictEqual([mt.add([], []).joined, mt.add([], []).news], [[], false]);
});
check("a day's trades keep the order the file gives them, however many files bring them and in whatever order these are added", () => {
  const day = (d, ...rows) => rows.map(([side, shares, price]) => fill(`2026-12-${d}`, "CLSK", side, shares, price));
  const [w1, w2, w3] = [day(21, ["buy", 100, 10]), day(22, ["sell", 100, 11], ["buy", 100, 12], ["sell", 100, 13]), day(23, ["buy", 100, 8], ["sell", 100, 9])];
  const all = [...w1, ...w2, ...w3], other = [fill("2026-12-22", "MARA", "buy", 5, 20)], trades = mt.pair(all).trades;
  assert.deepStrictEqual(outcome(all), [3, 3, 300, 0]);
  const ways = { "at once": [all], "twice": [all, all], "a week at a time": [w1, w2, w3], "the last first": [w3, w2, w1], "all, then a part": [all, [...w2, ...w3]], "a part, then all": [[...w1, ...w2], all],
    "exported at noon, then in the evening": [[...w1, ...w2.slice(0, 2)], all], "the evening's, then the one of noon": [all, [...w1, ...w2.slice(0, 2)]], "with another stock's": [[...w1, ...other, ...w2], all, other] };
  for (const [way, files] of Object.entries(ways)) assert.deepStrictEqual(mt.pair(files.reduce((kept, f) => put(kept, f), [])).trades.filter((t) => t.symbol === "CLSK"), trades, way);
  assert.deepStrictEqual(outcome(put([], [...day(22, ["buy", 100, 10], ["sell", 100, 11], ["buy", 300, 14]), ...day(23, ["sell", 100, 13])])), [2, 1, 0, 200]);
  assert.deepStrictEqual([outcome(put(day(22, ["buy", 100, 10]), day(22, ["sell", 100, 11]), "a")), outcome(put(day(22, ["sell", 100, 11]), day(22, ["buy", 100, 10]), "a"))], [[1, 1, 100, 0], [0, 0, 0, 100]]);        // of a day that no file holds whole: what was here first
  assert.deepStrictEqual(put(day(22, ["buy", 1, 10], ["sell", 1, 11], ["buy", 3, 12]), day(22, ["buy", 3, 12], ["sell", 1, 11], ["sell", 3, 13]), "a").map((f) => f.price), [10, 11, 12, 13]);        // each has what the other has not: as it stood, the new ones last
  // The user may turn a day round by adding the file again in the other order; how two stocks lie among each other is no news.
  const turned = [...w1, ...w2.slice().reverse(), ...w3], again = mt.add(all, turned);
  assert.deepStrictEqual([again.news, again.joined.map((f) => f.price), count(again)], [true, [10, 13, 12, 11, 8, 9], [0, 6, []]]);
  assert.strictEqual(mt.add([...w1, ...w2, ...other, ...w3], w2).news, false);
  for (const [kept, file] of [[[...w1, ...w2, ...other, ...w3], turned], [all, w2.slice().reverse()]]) {                                                      // though another stock's or another day's are not in it
    assert.deepStrictEqual(mt.add(kept, file).joined.filter((f) => f.at === "2026-12-22" && f.symbol === "CLSK").map((f) => f.price), [13, 12, 11]);
  }
});
const [day, timed] = [fill("2026-12-21", "A", "buy", 100, 12, { fees: 0.5 }), fill(T("14:35:01"), "A", "buy", 100, 12, { fees: null })];
check("the same trade from another export counts once: the one with its time stays, with what only the other says", () => {
  assert.deepStrictEqual([count(mt.add([day], [timed])), put([day], [timed])], [[0, 0, [[1, 1]]], [{ ...timed, fees: 0.5 }]]);
  assert.deepStrictEqual([count(mt.add([timed], [day])), put([timed], [day])], [[0, 0, [[1, 1]]], [{ ...timed, fees: 0.5 }]]);
  assert.deepStrictEqual(put([day], [{ ...timed, fees: 0.7 }]), [{ ...timed, fees: 0.7 }]);
  assert.deepStrictEqual([count(mt.add([day, { ...day }], [day, timed])), put([day, { ...day }], [day, timed]).length], [[0, 1, [[1, 1]]], 2]);          // one of two like ones to the letter, the other alike
  const short = { ...timed, side: "sell", opens: true }, marked = { ...day, side: "sell" };
  for (const joined of [put([marked], [short]), put([short], [marked])]) assert.deepStrictEqual(joined, [{ ...short, fees: 0.5 }]);                        // a short sale stays one
  assert.deepStrictEqual([put([timed], [{ ...timed, fees: 0.5 }]), mt.add([timed], [{ ...timed, fees: 0.5 }]).news], [[{ ...timed, fees: 0.5 }], true]);    // the same to the letter, but for the fees
  assert.deepStrictEqual([mt.add([{ ...short, opens: null }], [short]).news, mt.add([short], [{ ...short, opens: null }]).news], [true, false]);              // or for the mark of a short sale
});
check("times that differ: read in the wrong zone, over midnight too, or the order's time in the one export and the sale's in the other; also where one rounds the price to cents", () => {
  for (const more of [0, 0.004]) {
    const at = (iso) => ({ ...timed, at: iso }), was = (iso) => ({ ...at(iso), price: timed.price + more });
    assert.deepStrictEqual(put([was(T("13:35:01"))], [timed]), [timed]);            // read again with the right zone
    assert.deepStrictEqual(put([was("2026-12-22T06:30:00.000Z")], [at("2026-12-22T01:30:00.000Z")]), [at("2026-12-22T01:30:00.000Z")]);                        // half past one in New York was half past eight the evening before
    assert.strictEqual(put([was("2026-12-22T06:30:30.000Z")], [at("2026-12-22T01:31:00.000Z")]).length, 1);                                                   // and half a minute less than whole hours
    assert.strictEqual(put([was("2026-12-22T06:30:00.000Z")], [at("2026-12-22T01:47:00.000Z")]).length, 2);                                                   // another day and no whole hours apart
    assert.strictEqual(put([was("2026-12-22T14:35:01.000Z")], [timed]).length, 2);  // a day apart
    assert.deepStrictEqual([put([was("2026-12-22T01:30:00.000Z")], [at("2026-12-22T09:30:00.000Z")]).length, put([was("2026-12-22T01:30:00.000Z")], [at("2026-12-22T10:30:00.000Z")]).length], [1, 2]);      // UTC and Los Angeles are eight hours apart, nothing here is nine
    assert.deepStrictEqual(put([was(T("14:33:00"))], [timed]), [timed]);            // the order's time
    assert.deepStrictEqual(count(mt.add([was(T("14:33:00"))], [timed, fill(T("15:00:00"), "A", "buy", 50, 13)])), [1, 0, [[1, 1]]]);                           // also with another purchase that day
    const [morning, afternoon] = [at(T("14:35:00")), at(T("19:00:00"))];
    const got = mt.add([was(T("19:00:00"))], [morning, afternoon].map((f) => at(new Date(Date.parse(f.at) - 30_000).toISOString())));
    assert.deepStrictEqual([count(got), got.alike[0].now[0].at, got.joined.length], [[1, 0, [[1, 1]]], T("18:59:30"), 2]);                                       // like trades: the one of the same moment
  }
});
check("what differs is another trade: day, stock, side, more than a thousandth of the shares, more than a cent's rounding of the price", () => {
  const joined = (other) => put([day], [{ ...timed, ...other }], "a").length;
  assert.deepStrictEqual([joined({ at: "2026-12-22T14:35:01.000Z" }), joined({ symbol: "B" }), joined({ side: "sell" }), joined({ shares: 101 }), joined({ price: 12.02 }), joined({ price: 12.01 }), joined({ shares: 100.1 })], [2, 2, 2, 2, 2, 1, 1]);
  const cheap = (price) => put([{ ...day, price: 0.4321 }], [{ ...timed, price }], "a").length;
  assert.deepStrictEqual([cheap(0.43), cheap(0.42), cheap(0.44)], [1, 2, 2]);    // one export rounds to cents
});
check("an order in one export, its parts in the other, also one of several that day", () => {
  const parts = [fill(T("14:35:01"), "A", "buy", 60, 11.99, { fees: null }), fill(T("14:35:02"), "A", "buy", 40, 12.015, { fees: null })];
  const shared = [{ ...parts[0], fees: 0.3 }, { ...parts[1], fees: 0.2 }];       // the order's fees, by shares
  assert.deepStrictEqual([count(mt.add([day], parts)), put([day], parts)], [[0, 0, [[1, 2]]], shared]);
  assert.deepStrictEqual([count(mt.add(parts, [day])), put(parts, [day])], [[0, 0, [[2, 1]]], shared]);
  assert.deepStrictEqual(put([{ ...day, side: "sell", opens: true }], parts.map((f) => ({ ...f, side: "sell" }))).map((f) => f.opens), [true, true]);
  assert.deepStrictEqual(put([day], [parts[0], { ...parts[1], at: "2026-12-21" }]), [day]);                                                                    // one part without its time
  assert.deepStrictEqual(count(mt.add([day], [fill(T("14:35:00"), "A", "buy", 7, 11), ...parts, fill(T("15:00:00"), "A", "buy", 9, 13)])), [2, 0, [[1, 2]]]);    // among other purchases
  const apart = (...two) => put([day], two, "a").length;
  assert.strictEqual(apart(parts[0], { ...parts[1], shares: 30 }), 3);           // not all of it
  assert.strictEqual(apart(parts[0], { ...parts[1], price: 13 }), 3);
  assert.strictEqual(apart({ ...parts[0], price: 10 }, { ...parts[1], shares: 30, price: 20 }), 3);                                                        // as much money, fewer shares
  const second = fill("2026-12-21", "A", "buy", 50, 14, { fees: 0 }), file = [...parts, fill(T("15:00:00"), "A", "buy", 20, 14), fill(T("15:00:01"), "A", "buy", 30, 14)];
  for (const got of [mt.add([day, second], file), mt.add([second, day], file)]) assert.deepStrictEqual([count(got)[2].sort(), got.joined.length], [[[1, 2], [1, 2]], 4]);
  assert.deepStrictEqual(count(mt.add(file, [day, second])), [0, 0, [[2, 1], [2, 1]]]);
  const mixed = [parts[0], file[2], parts[1], file[3]].map((f, i) => ({ ...f, at: T(`14:35:0${i}`), fees: null }));                                         // two orders filled in turn
  for (const got of [put([day, second], mixed), put(mixed, [day, second])]) assert.deepStrictEqual([got.length, ...outcome([...got, fill("2026-12-22", "A", "sell", 150, 15)])], [4, 1, 1, 349.5, 0]);
});

check("a day of which one file gives the times and the other only the day: in the order of the file that has it all, whichever comes first", () => {
  const d = (n, side, shares, price) => fill(`2026-12-${n}`, "CLSK", side, shares, price), at = (time, side, shares, price) => fill(T(time), "CLSK", side, shares, price, { fees: null });
  const noon = [at("14:35:00", "buy", 100, 12)], ways = (some, all) => [outcome(put(some, all, "a")), outcome(put(all, some, "a"))];
  assert.deepStrictEqual(ways(noon, [d(21, "buy", 100, 12), d(21, "buy", 100, 11), d(22, "sell", 100, 11.5)]), Array(2).fill([1, 0, -50, 100]));       // the 100 at 12 were the first
  assert.deepStrictEqual(ways(noon, [d(21, "buy", 100, 12), d(21, "sell", 100, 13)]), Array(2).fill([1, 1, 100, 0]));                                  // not sold before they were bought
  const lost = [...noon, at("15:35:00", "sell", 100, 11)], day = [d(21, "buy", 100, 12), d(21, "sell", 100, 11), d(21, "buy", 100, 9), d(21, "sell", 100, 10)];
  for (const some of [lost, lost.slice().reverse()]) assert.deepStrictEqual(ways(some, day), Array(2).fill([2, 1, 0, 0]));
  const held = [d(18, "buy", 100, 9)];                                          // with shares from the day before
  assert.deepStrictEqual(ways([...held, ...noon], [...held, ...day.slice(0, 2), d(22, "sell", 100, 20)]), Array(2).fill([2, 2, 1000, 0]));
});
check("a file a day: the noon export with times, that day's file, then the next day's", () => {
  const read = (...rows) => readBrokerFile(["Date,Symbol,Side,Quantity,Price", ...rows].join("\n"), NY);
  const files = [read("12/21/2026 09:35:00,CLSK,Buy,100,12"), read("12/21/2026,CLSK,Buy,100,11", "12/21/2026,CLSK,Buy,100,12"), read("12/22/2026,CLSK,Sell,100,11.5")];
  assert.deepStrictEqual(outcome(files.reduce((kept, f) => mt.fit(kept, f, kept[0]?.account ?? null, false).adding.joined, [])), [1, 0, -50, 100]);      // the 100 at 12 were the first
});
check("purchases a cent apart: each finds the one at its own price, not the first that is near", () => {
  const prices = [12.02, 12.01, 12], days = prices.map((p) => fill("2026-12-21", "A", "buy", 100, p)), times = prices.map((p, i) => fill(T(`1${7 - i}:00:00`), "A", "buy", 100, p));
  for (const [some, all] of [[days, times], [times, days], [days.slice().reverse(), times], [times, days.slice().reverse()]]) {
    const { fresh, alike } = mt.add(some, all, "a");
    assert.deepStrictEqual([fresh.length, alike.map((t) => [t.old.length, t.now.length, cents(t.old[0].price - t.now[0].price)])], [0, Array(3).fill([1, 1, 0])]);
  }
  const at = (time, price) => fill(T(time), "A", "buy", 100, price), off = (f, hours) => ({ ...f, at: new Date(Date.parse(f.at) + hours * 3_600_000).toISOString() });
  const three = [at("15:00:00", 12.02), at("15:00:20", 12.01), at("15:00:40", 12)];                                                              // also within one minute, with the order's times in one file and the fills' in the other, and in the wrong zone
  for (const hours of [0, 1 / 6, 1]) assert.strictEqual(mt.add(three, three.map((f) => off({ ...f, fees: null }, hours)).reverse(), "a").fresh.length, 0);
});
check("an order that one export lists by its prices and the other by every sale counts once, also where a part could be another's", () => {
  const byPrice = [fill("2026-12-21", "A", "buy", 200, 12.67), fill("2026-12-21", "A", "buy", 500, 12.72)];
  const every = [[13, 100, 12.67], [14, 400, 12.72], [15, 100, 12.67], [16, 100, 12.72]].map(([s, shares, price]) => fill(T(`15:00:${s}`), "A", "buy", shares, price, { fees: null }));
  const sold = fill("2026-12-23", "A", "sell", 700, 13.2);
  for (const [some, all] of [[byPrice, [...every, sold]], [every, [...byPrice, sold]], [byPrice.slice().reverse(), [...every, sold]]]) {
    assert.deepStrictEqual(outcome(put(some, all, "a")), [1, 1, 346, 0]);
    assert.strictEqual(mt.add(some, all, "a").fresh.length, 1);
  }
  const whole = [fill("2026-12-21", "A", "buy", 1000, 5)], split3 = [500, 499.5, 0.5].map((shares, i) => fill(T(`15:00:1${i}`), "A", "buy", shares, 5));      // a fraction of a share is left over: it stays, and nothing falls over
  for (const joined of [put(whole, split3, "a"), put(split3, whole, "a")]) assert.ok(Math.abs(joined.reduce((sum, f) => sum + f.shares, 0) - 1000) <= 1);
  const less = every.map((f, i) => (i === 3 ? { ...f, shares: 90 } : f)), dearer = every.map((f) => ({ ...f, price: f.price + 0.05 }));
  for (const other of [less, dearer]) assert.ok(mt.add(byPrice, other, "a").fresh.length > 0);                                                       // not as many shares, or not at that price: not the same
});
check("fees of which a part is not known are not known", () => {
  const parts = [fill("2026-12-21", "A", "buy", 50, 12, { fees: 1 }), fill("2026-12-21", "A", "buy", 60, 12, { fees: null })], order = fill(T("14:35:00"), "A", "buy", 110, 12, { fees: null });
  assert.deepStrictEqual([put(parts, [order], "a"), put(parts.map((f) => ({ ...f, fees: 1 })), [order], "a")], [[order], [{ ...order, fees: 2 }]]);
});
check("where both files have purchases, or sales, of a stock on one day that the other lacks, that day is pointed out", () => {
  const d = (n, symbol, side, shares, more) => fill(`2026-12-${n}`, symbol, side, shares, 12, more), named = (kept, file, from = "a") => mt.add(kept, file, from).doubtful.map((f) => `${f.symbol} ${f.at.slice(8, 10)}`);
  const held = d(18, "A", "buy", 300);
  assert.deepStrictEqual(named([held, d(21, "A", "sell", 40)], [held, d(21, "A", "sell", 100)]), ["A 21"]);                                          // 40 of 100 were sold when the first file was made
  assert.deepStrictEqual(named([d(21, "A", "buy", 40)], [fill(T("15:00:00"), "A", "buy", 100, 12)]), ["A 21"]);
  assert.deepStrictEqual(named([d(21, "A", "buy", 40), d(21, "A", "sell", 40), d(22, "B", "buy", 1)], [d(22, "B", "buy", 2), d(21, "A", "sell", 100), d(21, "A", "buy", 100), d(21, "A", "buy", 7)]), ["B 22", "A 21"]);      // a day once
  assert.deepStrictEqual(named([d(21, "A", "buy", 1), d(22, "A", "buy", 1)], [d(21, "A", "buy", 2), d(22, "A", "buy", 2)]), ["A 21", "A 22"]);
  const none = { "only the file has more": [[held], [held, d(18, "A", "buy", 5)]], "only the trades here": [[held, d(18, "A", "buy", 5)], [held, d(19, "A", "buy", 5)]], "the one bought, the other sold": [[d(21, "A", "buy", 40)], [d(21, "A", "sell", 100)]],
    "another day": [[d(21, "A", "buy", 40)], [d(22, "A", "buy", 100)]], "another stock": [[d(21, "A", "buy", 40)], [d(21, "B", "buy", 100)]], "a split": [[split("2026-12-21", "A"), d(20, "A", "buy", 1)], [split("2026-12-21", "A"), d(21, "A", "buy", 100)]],
    "nothing here": [[], [held]], "the same": [[held], [held]] };
  for (const [why, [kept, file]] of Object.entries(none)) assert.deepStrictEqual(named(kept, file), [], why);
  assert.deepStrictEqual(named([d(21, "A", "buy", 40)], [d(21, "A", "buy", 100)], "b"), []);                                                          // another account
});

// ---- several accounts
check("a file from another account does not close the shares of the first", () => {
  const held = on("r", fill("2026-12-21", "CLSK", "buy", 100, 12)), elsewhere = on("s", fill("2026-12-22", "CLSK", "buy", 100, 17), fill("2026-12-23", "CLSK", "sell", 100, 18));
  assert.deepStrictEqual([outcome(put(held, elsewhere)), outcome(put(elsewhere, held))], [[1, 1, 100, 100], [1, 1, 100, 100]]);
  const mara = [on("r", fill("2026-12-01", "MARA", "buy", 50, 20)), on("s", fill("2026-12-10", "MARA", "buy", 50, 25), fill("2026-12-11", "MARA", "sell", 50, 26))];
  assert.deepStrictEqual(outcome(put(...mara)), [1, 1, 50, 50]);
  assert.deepStrictEqual(outcome(put(...mara, "r")), [1, 1, 300, 50]);           // unless the user says it is the same account
});
check("whose a file is: the same number, else the same trades on the days that both have, else the same headings", () => {
  const [mon, tue, wed] = [21, 22, 23].map((d) => fill(`2026-12-${d}`, "CLSK", "buy", d, 12));
  const other = [fill("2026-12-21", "MARA", "buy", 5, 20), fill("2026-12-22", "MARA", "buy", 6, 20)];
  const to = (kept, ...file) => { const a = mt.add(kept, file); return [a.account, a.another, a.fresh.length, a.elsewhere]; };
  assert.deepStrictEqual(to(on("#1", mon), ...on("#1", ...other)), ["#1", "#1+", 2, 0]);
  assert.deepStrictEqual(to(on("#1", mon, tue), ...on("#2", mon, tue)), ["#2", "#2", 2, 2]);                                                               // two numbers are two accounts, though all is alike
  assert.deepStrictEqual(to(on("a", mon, tue), ...on("b", mon, tue, wed)), ["a", "b", 1, 0]);
  assert.deepStrictEqual(to(on("#1", mon, tue), ...on("b", mon, tue)), ["#1", "b", 0, 0]);                                                                 // an export that gives no number
  assert.deepStrictEqual(to(on("a", mon), ...on("b", tue)), ["b", "b", 1, 0]);   // no day in common, other headings
  assert.deepStrictEqual(to(on("a", mon), ...on("a", tue)), ["a", "a+", 1, 0]);  // the next week's file
  assert.deepStrictEqual(to(on("a", mon, tue), ...on("a", ...other)), ["a+", "a+", 2, 0]);                                                                 // the same broker, other trades on the same days
  assert.deepStrictEqual(to(on("a", mon, tue), ...on("a", mon, other[1])), ["a+", "a+", 2, 1]);                                                            // half of them alike is not more than half
  assert.deepStrictEqual(to(on("a", mon, tue, wed), ...on("b", mon, tue, other[1])), ["a", "b", 1, 0]);
  assert.deepStrictEqual(to(on("a", mon, tue, other[0]), ...on("b", mon, tue, other[1])), ["a", "b", 1, 0]);                                               // two of three on either side
  assert.deepStrictEqual(to(on("a", mon), ...on("b", mon, ...other)), ["a", "b", 2, 0]);                                                                   // exported at noon: all that was there is in the new file
  assert.deepStrictEqual(to(on("a", mon, ...other), ...on("b", mon)), ["a", "b", 0, 0]);                                                                   // and the other way round
  const two = [...on("a", mon, tue), ...on("a+", ...other)];
  assert.deepStrictEqual([to(two, ...on("a", ...other, wed)), to(two, ...on("a", mon, wed))], [["a+", "a++", 1, 0], ["a", "a++", 1, 0]]);                      // the second account at one broker is found again by its trades
  assert.deepStrictEqual(to(on("a+", mon), ...on("a", wed)), ["a+", "a", 1, 0]);
  assert.deepStrictEqual(to([...on("a", mon), ...on("a+", tue, other[1])], ...on("a", tue, other[1], wed)), ["a+", "a++", 1, 0]);                             // the same trades say more than the same headings
  assert.deepStrictEqual(to([...on("#1", mon), ...on("#2", mon)], ...on("#1", mon)), ["#1", "#1+", 0, 0]);                                                  // what is here already is not looked for in the other account
  const later = (symbol) => to(two, ...on("a", fill("2026-12-28", symbol, "buy", 1, 1)))[0];
  assert.deepStrictEqual([later("CLSK"), later("MARA"), later("NVDA")], ["a", "a+", "a"]);                                                                 // no day in common with either: the one that trades this stock
  assert.deepStrictEqual(to([split("2026-12-21", "CLSK")], ...on("a", mon)), ["a", "a", 1, 0]);                                                            // a split is of no account
});
check("the user's word on the account comes before all of that", () => {
  const f = [fill("2026-12-21", "CLSK", "buy", 1, 12), split("2026-12-22", "CLSK")];
  const [same, other] = [mt.add(f, f), mt.add(f, f, "a+")];
  assert.deepStrictEqual([same.joined, same.news, same.elsewhere], [f, false, 0]);
  assert.deepStrictEqual([other.account, count(other), other.elsewhere, other.news, other.joined], ["a+", [1, 1, []], 1, true, [f[0], { ...f[0], account: "a+" }, f[1]]]);
  assert.deepStrictEqual(mt.add(f, on("#9", fill("2026-12-28", "MARA", "buy", 1, 1)), "a").joined.map((x) => x.account), ["a", "", "a"]);
});
check("a file of several accounts: each goes to its own, and two of them never to one", () => {
  const [mon, tue] = [21, 22].map((d) => fill(`2026-12-${d}`, "CLSK", "buy", d, 12));
  const file = [...on("#1", mon), ...on("#2", mon, tue)], got = mt.add(on("a", mon, tue), file, "a");
  assert.deepStrictEqual([got.account, got.fills.map((f) => f.account), got.elsewhere], [null, ["a", "#2", "#2"], 2]);                                       // whom the user names is not asked for here
  assert.deepStrictEqual(mt.add([], file).fills.map((f) => f.account), ["#1", "#2", "#2"]);
  assert.strictEqual(mt.add(on("#9", mon), [...on("#1", mon), ...on("#2", tue)]).elsewhere, 1);                                                            // each row looked for once
  assert.deepStrictEqual(mt.add(file, file).news, false);
});
check("the order of a file that starts in the middle of a position: told by the shares that are here, else by the way its days run", () => {
  const CSV = (...rows) => readBrokerFile(["Date,Symbol,Side,Quantity,Price", ...rows].join("\n"), NY);
  const row = (d, side, shares, price) => `12/${d}/2026,CLSK,${side},${shares},${price}`;
  const way = (kept, file, from = null, turned = false) => { const { adding, other } = mt.fit(kept, file, from, turned); return [adding.fills, other].map((f) => f && f.filter((x) => x.at === "2026-12-22").map((x) => x.shares)); };
  const held = (shares) => CSV(row(20, "Buy", shares, 10)).fills;
  // Sold what was held, then bought anew. Alone it looks as if the purchase came first; with the 100 here, the days' way holds.
  const later = [row(22, "Sell", 100, 11), row(22, "Buy", 50, 12), row(23, "Buy", 1, 12)], [down, up] = [CSV(...later), CSV(...later.slice().reverse())];
  for (const file of [down, up]) {
    assert.deepStrictEqual([file.against, way([], file), way(held(100), file), way(held(100), file, null, true)], [true, [[50, 100], [100, 50]], [[100, 50], [50, 100]], [[50, 100], [100, 50]]]);
    assert.deepStrictEqual([way(held(60), file)[0], way(held(100), file, "b")[0]], [[50, 100], [50, 100]]);                                                    // 60 are not enough for the sale; the shares of another account are no help
  }
  // Bought and sold on a day, and the shares that are here say it was the other way round.
  const turned = CSV(row(22, "Buy", 100, 12), row(22, "Sell", 100, 11), row(23, "Buy", 1, 12), row(23, "Sell", 101, 13));
  assert.deepStrictEqual([turned.against, way([], turned), way(held(100), turned)], [false, [[100, 100], null], [[100, 100], null]]);
  const once = CSV("12/22/2026,CLSK,Sell,100,11", "12/22/2026,CLSK,Buy,50,12"), sure = CSV(row(21, "Buy", 1, 1), row(22, "Buy", 2, 1), row(22, "Sell", 3, 2));
  assert.deepStrictEqual([once.against, way([], once)[0], way(held(100), once)[0]], [false, [50, 100], [50, 100]]);                                          // one day has no way to run: asked
  assert.deepStrictEqual([sure.other, mt.fit([], sure, null, true).other, mt.fit([], sure, null, true).adding.fills.map((f) => f.shares)], [null, null, [1, 2, 3]]);
});
check("the accounts, by the stocks traded most, how many rows and since when", () => {
  const f = [...on("x", fill("2026-12-22", "B", "buy", 1, 1), fill("2026-12-21", "B", "buy", 1, 1), fill("2026-12-23", "D", "buy", 1, 1), fill("2026-12-23", "A", "buy", 1, 1), fill("2026-12-23", "C", "buy", 1, 1)), ...on("y", fill(T("14:35:00"), "Z", "buy", 1, 1)), split("2026-12-01", "Z")];
  assert.deepStrictEqual([mt.accounts(f), mt.accounts([])], [[{ code: "x", rows: 5, since: "2026-12-21", stocks: "B, A, C and 1 more" }, { code: "y", rows: 1, since: "2026-12-21", stocks: "Z" }], []]);
});

// ---- the alerts
const S = (iso) => Date.parse(iso) / 1000;
const alerts = [["CLSK", "v_bottom", 1, S("2026-12-01T15:00:00Z"), 9], ["CLSK", "breakout", 1, S(T("14:31:00")), 11.9], ["CLSK", "v_reversal", 1, S(T("14:33:00")), 11.95],
  ["CLSK", "v_reversal", 1, S(T("16:00:00")), 12.5], ["CLSK", "breakdown", 0, S(T("14:34:00")), 11.8], ["MARA", "breakout", 1, S(T("14:00:00")), 20],
  ["CLSK", "breakout", 1, S("2026-12-22T00:30:00Z"), 13]];
const trade = (at, symbol = "CLSK", direction = "up") => ({ key: `${symbol}|${direction}|${at}`, symbol, direction, at });
check("the alert before a trade: the last one that day, same stock, same direction, never one after it", () => {
  const m = (t) => mt.matchAlerts([t], alerts)[t.key];
  assert.deepStrictEqual(m(trade(T("14:35:00"))), { kind: "v_reversal", at: S(T("14:33:00")), price: 11.95 });
  assert.deepStrictEqual([m(trade(T("14:33:00"))).kind, m(trade(T("14:32:59"))).kind, m(trade(T("14:35:00"), "CLSK", "down")).kind], ["v_reversal", "breakout", "breakdown"]);
  assert.deepStrictEqual([m(trade(T("14:30:59"))), m(trade(T("14:35:00"), "RIOT")), m(trade("2026-12-22T15:00:00.000Z"))], [null, null, null]);
  assert.strictEqual(m(trade("2026-12-22T00:45:00.000Z")).price, 13);            // still the 21st in New York
  assert.deepStrictEqual(m(trade("2026-12-21")), { kind: "breakout", at: S(T("14:31:00")), price: 11.9 });   // a day only: the day's first
  assert.deepStrictEqual([m(trade("2026-12-01T16:00:00.000Z")), m(trade("2026-11-20"))], [undefined, undefined]);  // the first day on record may be cut short
  assert.deepStrictEqual(mt.matchAlerts([trade(T("14:35:00"))], []), {});
  assert.deepStrictEqual(mt.matchAlerts([trade(T("14:35:00"))], alerts.slice().reverse()), mt.matchAlerts([trade(T("14:35:00"))], alerts));
});
check("what was matched stays when the server has forgotten the alert, and goes with its trade", () => {
  const fills = [fill(T("14:35:00"), "CLSK", "buy", 100, 12)], key = `CLSK|up|${T("14:35:00")}`;
  const then = mt.rematch(fills, {}, alerts), later = [["CLSK", "breakout", 1, S("2027-02-01T15:00:00Z"), 20]];
  assert.deepStrictEqual(then, { [key]: { kind: "v_reversal", at: S(T("14:33:00")), price: 11.95 } });
  assert.deepStrictEqual([mt.rematch(fills, then, later), mt.rematch(fills, then, []), mt.rematch(fills, then, undefined), mt.rematch([], then, alerts)], [then, then, then, {}]);
  assert.deepStrictEqual(mt.rematch(fills, { [key]: null }, alerts), then);      // the alerts as they are now come first
  assert.deepStrictEqual(mt.rematch(fills, { [key]: null }, later), { [key]: null });
});
check("the summary splits the trades once each", () => {
  const of = (key, pnl, pct) => ({ key, pnl, pct });
  const s = mt.summary([of("a", 10, 1), of("b", -30, -3), of("c", 5, 2), of("d", 0, null), of("e", 7, 7), of("f", 0, 0)], { a: { kind: "x" }, b: { kind: "x" }, c: null, d: { kind: "y" }, f: { kind: "w" } });
  const g = (x) => [x.name, x.trades, x.closed, x.won, x.pnl, x.pct];
  assert.deepStrictEqual([s.all, s.after, s.without, s.older, ...s.kinds].map(g), [["All trades", 6, 5, 3, -8, 1.4], ["With an alert", 4, 3, 1, -20, -2 / 3], ["Without one", 1, 1, 1, 5, 2],
    ["Before the alerts on record", 1, 1, 1, 7, 7], ["x", 2, 2, 1, -20, -1], ["w", 1, 1, 0, 0, 0], ["y", 1, 0, 0, 0, null]]);
});

// ---- what the browser keeps
const store = {};
const listening = {};
const storage = { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = v; }, removeItem: (k) => { delete store[k]; } };
const browser = { localStorage: storage, addEventListener: (what, fn) => { listening[what] = fn; }, removeEventListener: (what, fn) => { if (listening[what] === fn) delete listening[what]; } };
const nothing = { fills: [], matches: {} };
check("what the browser keeps, spoils or refuses", () => {
  global.window = browser;
  const f = [fill("2026-12-01", "A", "buy", 1, 2), fill("2026-12-02", "A", "sell", 1, 2, { fees: null }), split("2026-12-03", "A")], m = { k: null, l: { kind: "breakout", at: 5, price: 2 } };
  assert.deepStrictEqual(mt.load(), nothing);
  assert.deepStrictEqual([mt.keep({ fills: f, matches: m }), Object.keys(store)], [true, [mt.KEPT]]);
  assert.deepStrictEqual(mt.load(), { fills: f, matches: m });
  const bad = [null, 5, {}, { ...f[0], at: "x" }, { ...f[0], at: 5 }, { ...f[0], symbol: null }, { ...f[0], account: undefined }, { ...f[0], side: "hold" }, { ...f[0], shares: null }, { ...f[0], price: "2" }, { ...f[0], fees: "1" }, { ...f[0], fees: undefined }];
  store[mt.KEPT] = JSON.stringify({ fills: [...bad, f[1]], matches: { ...m, a: 5, b: true, c: { at: 1, price: 1 }, d: { kind: "breakout", at: 1 }, e: { kind: "breakout", at: "1", price: 1 }, g: { kind: 5, at: 1, price: 1 } } });
  assert.deepStrictEqual(mt.load(), { fills: [f[1]], matches: m });
  for (const spoiled of ["{", "5", "null", '"x"', '{"fills": 3, "matches": 4}', '{"fills": {}, "matches": null}']) {
    store[mt.KEPT] = spoiled;
    assert.deepStrictEqual(mt.load(), nothing, spoiled);
  }
  assert.deepStrictEqual([mt.keep(nothing), store], [true, {}]);
  global.window = { get localStorage() { throw new Error("blocked"); } };
  assert.deepStrictEqual([mt.load(), mt.keep({ fills: f, matches: {} })], [nothing, false]);
});

// ---- the card's two parts, drawn
const still = load(CARD, { "@/hooks/use-journal": { useAlertTimes: () => ({}) } });
const show = (c, props) => renderToStaticMarkup(React.createElement(c, props));
const rows = (html, part) => [...html.matchAll(new RegExp(`<tr[^>]*data-part="${part}"[^>]*>(.*?)</tr>`, "gs"))].map((m) => plain(m[1]));
const part = (html, name) => { const m = new RegExp(`<(p|div|label)[^>]*data-part="${name}"[^>]*>(.*?)</\\1>`, "s").exec(html); return m && plain(m[2]); };
const CSV = (...lines) => ["Date,Symbol,Side,Quantity,Price", ...lines].join("\n");
const preview = (text, { kept = [], from = null, turned = false } = {}) => {
  const file = readBrokerFile(text, NY);
  return show(still.Preview, { name: "history.csv", file, kept, ...mt.fit(kept, file, from, turned), zone: NY, onZone() {}, onTurn() {}, onAccount() {}, onKeep() {}, onCancel() {} });
};
const TIMED = CSV("12/21/2026 09:35:00,CLSK,Buy,1500,12", "12/21/2026 14:00:00,CLSK,Sell,1500,0.4321", "12/22/2026 10:00:00,MARA,Sell Short,50,20", "01/04/2027 10:00:00,MARA,Buy to Cover,50,19.5");
check("the preview says what was read, in New York's time, and asks in which zone the file's times are", () => {
  const html = preview(TIMED);
  assert.ok(plain(html).startsWith("history.csv 2 purchases and 2 sales of 2 stocks, 2026-12-21 to 2027-01-04. The times in this file are New York Chicago Denver Los Angeles UTC time The first rows as read."), plain(html));
  assert.deepStrictEqual(rows(html, "row"), ["Dec 21, 2026, 9:35 AM CLSK bought 1,500 $12.00", "Dec 21, 2026, 2:00 PM CLSK sold 1,500 $0.4321", "Dec 22, 2026, 10:00 AM MARA sold 50 $20.00", "Jan 4, 10:00 AM MARA bought 50 $19.50"]);
  assert.ok(plain(html).includes("Check that bought and sold are right, and that shares and price are not the wrong way round:") && plain(html).endsWith("Keep these trades Cancel"));
  assert.ok(!preview(TIMED.replace(/:00,/g, ":00 EST,")).includes("<select") && !/Left out|gives days without times|already here|which of a day/.test(plain(html)));
  assert.deepStrictEqual([rows(preview(CSV(...Array.from({ length: 9 }, (_, i) => `12/2${i}/2026,CLSK,Buy,1,1${i}`))), "row").length, plain(preview(CSV("12/21/2026,CLSK,Buy,1,12"))).includes("1 purchase and 0 sales of 1 stock,")], [5, true]);
});
check("a file of days says what that means, and what was left out is named and counted", () => {
  const html = plain(preview(CSV("12/21/2026,CLSK,Buy,1,12", "12/22/2026,CLSK,Dividend,1,12", "12/22/2026,CLSK 01/15/2027 15.00 C,Buy,1,12", "12/22/2026,BTC/USD,Buy,1,12", "12/22/2026,CLSK,Buy,one,12", "12/22/2026,CLSK,Buy,2,twelve")));
  assert.ok(html.includes("The file gives days without times, so an alert from the same day counts even if it came after your trade."));
  assert.ok(html.includes("Left out: rows that are not a purchase or sale (dividends, transfers, splits) (1), options (1), rows that are not a US stock (1), rows whose date, shares or price could not be read (2)."), html);
  const split = preview(CSV("12/01/2026,NVDA,Buy,10,1200", "12/10/2026,NVDA,Stock Split,90,"));
  assert.ok(plain(split).startsWith("history.csv 1 purchase and 0 sales of 1 stock, 2026-12-01 to 2026-12-01.") && plain(split).includes("(dividends, transfers, splits) (1).") && rows(split, "row").length === 1);
  assert.ok(plain(preview("Date,Symbol,Side,Quantity,Price,Amount,Status\n12/21/2026,CLSK,Buy,1,12,-12,\n12/21/2026,CLSK,Buy,1,12,-50,\n12/21/2026,CLSK,Buy,1,12,,Cancelled")).includes("Left out: rows whose shares times price is not their own total (1), orders not filled (1)."));
});
check("a file that cannot be read says why, and offers nothing to keep", () => {
  for (const [text, why] of [["nonsense", "No row of headings"], ["Date,Symbol,Quantity,Price\n12/21/2026,CLSK,1,12", "The file does not say which rows are purchases and which are sales."]]) {
    const html = preview(text);
    assert.ok(html.includes('role="alert"') && plain(html).includes(why) && plain(html).endsWith("Close") && !/Keep these|The first rows|gives days/.test(plain(html)));
  }
});
check("what is kept already: some of it, all of it, or alike from another export", () => {
  const both = CSV("12/21/2026,CLSK,Buy,100,12", "12/22/2026,CLSK,Sell,100,13"), kept = readBrokerFile(both, NY).fills;
  const words = (...a) => plain(preview(...a)), offered = (...a) => preview(...a).includes("Keep these trades");
  assert.ok(words(both, { kept: kept.slice(0, 1) }).includes("1 of them are already here and are not counted twice.") && offered(both, { kept: kept.slice(0, 1) }));
  assert.ok(words(both, { kept }).includes("All of them are already here.") && !words(both, { kept }).includes("still adds") && words(both, { kept }).endsWith("Close") && !offered(both, { kept }));
  const parted = CSV("12/21/2026,CLSK,Buy,100,12", "12/22/2026,CLSK,Stock Split,9,", "12/28/2026,CLSK,Sell,100,13");
  assert.ok(words(parted, { kept: readBrokerFile(parted, NY).fills.slice(0, 2) }).includes("1 of them are already here"));                                    // a split is not one of them
  const again = CSV("12/21/2026 09:35:00,CLSK,Buy,100,12", "12/22/2026 10:00:00,CLSK,Sell,100,13");
  assert.strictEqual(part(preview(again, { kept }), "alike"), "2 look like trades already here from another export: the same day, stock, shares and price. Counted once.");
  assert.ok(offered(again, { kept }) && !/already here and are|All of them/.test(words(again, { kept })));
  assert.ok(part(preview(again, { kept: kept.slice(0, 1) }), "alike").startsWith("One looks like a trade already here"));
  assert.ok(part(preview(CSV("12/21/2026 09:35:00,CLSK,Buy,60,12", "12/21/2026 09:35:01,CLSK,Buy,40,12"), { kept: kept.slice(0, 1) }), "alike").startsWith("2 look like trades already here"));      // the rows of this file
  assert.deepStrictEqual([part(preview(again), "alike"), part(preview(again), "elsewhere"), part(preview(again), "account")], [null, null, null]);
  // All of its trades are here, and yet it adds something.
  const fees = both.replace(/Price/, "Price,Commission").replace(/(12|13)$/gm, "$1,0.5"), withSplit = `${both}\n12/28/2026,CLSK,Stock Split,90,`;
  for (const more of [fees, withSplit]) assert.ok(words(more, { kept }).includes("All of them are already here. The file still adds a split, fees or another order of a day's trades.") && offered(more, { kept }), more);
});
check("the account a file is from: asked when trades are here, with what is likely chosen, and what that means for trades that are alike", () => {
  const text = CSV("12/21/2026,CLSK,Buy,100,12", "12/22/2026,CLSK,Sell,100,13"), kept = readBrokerFile(text, NY).fills, [{ account }] = kept;
  const chosen = (html) => plain(/<option[^>]* selected=""[^>]*>(.*?)<\/option>/.exec(html)[1]);
  const html = preview(text, { kept });
  assert.deepStrictEqual([part(html, "account"), chosen(html), part(html, "elsewhere")], ["This file is from the account already here another account . A sale closes only shares of its own account.", "the account already here", null]);
  const other = preview(text, { kept, from: `${account}+` });
  assert.deepStrictEqual([chosen(other), part(other, "elsewhere"), part(other, "alike"), other.includes("Keep these trades")],
    ["another account", "2 are like trades already here from another account: the same day, stock, shares and price. Counted as well. If they are the same trades, choose that account above, or, if an earlier file was kept under the wrong one, forget the trades and add the files again.", null, true]);
  assert.strictEqual(part(preview(text, { kept: kept.slice(0, 1), from: `${account}+` }), "elsewhere"),
    "One is like a trade already here from another account: the same day, stock, shares and price. Counted as well. If it is the same trade, choose that account above, or, if an earlier file was kept under the wrong one, forget the trades and add the files again.");
  const two = [...kept, ...["CLSK", "MARA", "RIOT", "WULF"].map((s) => fill("2026-12-01", s, "buy", 1, 1, { account: "z" }))], third = CSV("12/28/2026,NVDA,Buy,1,100");
  assert.strictEqual(part(preview(third, { kept: two }), "account"), "This file is from the account with CLSK (2 rows since 2026-12-21) the account with CLSK, MARA, RIOT and 1 more (4 rows since 2026-12-01) another account . A sale closes only shares of its own account.");
  assert.strictEqual(chosen(preview(third, { kept: two })), "the account with CLSK (2 rows since 2026-12-21)");
  const several = "Date,Account Number,Symbol,Side,Quantity,Price\n12/21/2026,X1234,CLSK,Buy,100,12\n12/21/2026,X5678,MARA,Buy,1,20";
  for (const here of [[], kept]) assert.strictEqual(part(preview(several, { kept: here }), "account"), "The file holds 2 accounts. They are kept apart: a sale closes only shares of its own account.");
  const mine = [fill("2026-12-21", "CLSK", "buy", 100, 12, { account: "#1" }), fill("2026-12-21", "CLSK", "buy", 5, 12, { account: "#1" })];
  assert.strictEqual(part(preview(several, { kept: mine }), "elsewhere"), "One is like a trade already here from another account: the same day, stock, shares and price. Counted as well. If it is the same trade, forget the trades and add this file first.");      // there is no account to choose
});
check("the days to look at, where the file and the trades here each have what the other lacks: three of them by name", () => {
  const row = (d, symbol, shares) => `12/${d}/2026,${symbol},Buy,${shares},12`, names = ["CLSK", "MARA", "RIOT", "WULF", "NVDA"];
  const said = (some) => { const list = some.slice().reverse(), kept = readBrokerFile(CSV(...list.map((s) => row(21, s, 40))), NY).fills; return part(preview(CSV(...list.map((s) => row(21, s, 100))), { kept, from: kept[0].account }), "doubtful"); };
  const why = ": the file and the trades already here each have purchases, or sales, that the other lacks. If they are the same ones, as when a file was exported while an order was still being filled, they count twice: forget the trades and add files exported after that day that go back as far.";
  assert.deepStrictEqual([1, 3, 4, 5].map((k) => said(names.slice(0, k))), ["CLSK on 2026-12-21", "CLSK on 2026-12-21, MARA on 2026-12-21, RIOT on 2026-12-21",
    "CLSK on 2026-12-21, MARA on 2026-12-21, RIOT on 2026-12-21 and 1 more", "CLSK on 2026-12-21, MARA on 2026-12-21, RIOT on 2026-12-21 and 2 more"].map((which) => `Check ${which}${why}`));
  const kept = readBrokerFile(CSV(row(21, "CLSK", 40)), NY).fills;
  assert.deepStrictEqual([preview(CSV(row(21, "CLSK", 40), row(21, "CLSK", 100)), { kept }), preview(CSV(row(21, "CLSK", 100)))].map((html) => part(html, "doubtful")), [null, null]);
  assert.strictEqual(part(preview(CSV("12/21/2026 20:30:00,CLSK,Buy,100,12"), { kept, from: kept[0].account }), "doubtful"), `Check CLSK on 2026-12-21${why}`);      // the day in New York
});
check("the order of a day is asked about where it changes the result, with what each would give", () => {
  const turn = CSV("12/22/2026,CLSK,Buy,100,20", "12/22/2026,CLSK,Sell,100,19", "12/21/2026,CLSK,Buy,100,10", "12/21/2026,CLSK,Sell,100,11");
  assert.strictEqual(part(preview(turn), "order"), "The file does not say which of a day's trades came first, and it matters here. In the order used, 2 closed trades made +$0.00; in the other order, 1 closed trade made +$900.00. Use the other order");
  assert.ok(part(preview(turn, { turned: true }), "order").includes("In the order used, 1 closed trade made +$900.00; in the other order, 2 closed trades made +$0.00."));       // turned: the first way is offered again
  assert.ok(part(preview(CSV("12/21/2026,CLSK,Buy,1,12", "12/21/2026,CLSK,Sell,1,13")), "order").includes("in the other order, no trade is closed."));
  assert.strictEqual(part(preview(CSV("12/21/2026,CLSK,Buy,1,12", "12/21/2026,CLSK,Buy,2,12")), "order"), null);                                                                        // it changes nothing
  // As much money by other trades: 100 at 10 sold at 11 and then at 9, or 200 bought first.
  assert.ok(part(preview(CSV("12/21/2026,CLSK,Buy,100,10", "12/21/2026,CLSK,Sell,100,10", "12/21/2026,CLSK,Buy,100,10", "12/21/2026,CLSK,Sell,100,10")), "order").includes("2 closed trades made +$0.00; in the other order, 1 closed trade made +$0.00."));
});
check("and it is asked with the trades that are here, which may be what the day's sales closed", () => {
  const day = CSV("12/22/2026,CLSK,Buy,100,20", "12/22/2026,CLSK,Sell,100,19"), kept = readBrokerFile(CSV("12/21/2026,CLSK,Buy,100,10"), NY).fills;
  assert.ok(part(preview(day), "order").includes("In the order used, 1 closed trade made -$100.00; in the other order, no trade is closed."));
  assert.strictEqual(part(preview(day, { kept }), "order"), null);               // the shares of the day before are sold either way
  const more = CSV("12/22/2026,CLSK,Buy,100,20", "12/22/2026,CLSK,Sell,200,19");
  assert.strictEqual(part(preview(more, { kept }), "order"), "The file does not say which of a day's trades came first, and it matters here. Together with the trades already here: in the order used, 2 closed trades made +$800.00; in the other order, 1 closed trade made +$900.00. Use the other order");
  assert.strictEqual(part(preview(day, { kept: readBrokerFile(day, NY).fills }), "order"), part(preview(day), "order").replace("In the order", "Together with the trades already here: in the order"));      // the same file again may turn the day round
});
const RESULTS = [fill(T("14:35:00"), "CLSK", "buy", 100, 12), fill(T("19:00:00"), "CLSK", "sell", 60, 13), fill("2026-12-22T15:00:00.000Z", "MARA", "buy", 10, 20),
  fill("2026-12-22T16:00:00.000Z", "MARA", "sell", 15, 19), fill("2025-11-20", "RIOT", "sell", 5, 10, { opens: true })];
const results = (fills, more = {}) => show(still.Results, { fills, matches: mt.matchAlerts(mt.pair(fills).trades, alerts), alerts: "read", ...more });
check("the results: groups, kinds, trades with their alert, and what could not be counted", () => {
  const html = results(RESULTS);
  assert.deepStrictEqual(rows(html, "group"), ["All trades 3 1 of 2 +1.7% +$50.00", "With an alert 1 1 of 1 +8.3% +$60.00", "Without one 1 0 of 1 -5.0% -$10.00", "Before the alerts on record 1 none closed", "Alert: v reversal 1 1 of 1 +8.3% +$60.00"]);
  assert.deepStrictEqual(rows(html, "trade"), ["Dec 22, 10:00 AM MARA -$10.00 (-5.0%) 10 $20.00 $19.00 none", "Dec 21, 9:35 AM CLSK +$60.00 (+8.3%) 100 $12.00 $13.00 (40 left) v reversal at $11.95, 2 min before", "Nov 20, 2025 RIOT short 5 $10.00 open not known"]);
  assert.strictEqual(part(html, "missing"), "Closed without the files showing them being opened, so not counted: MARA (5 shares). They may be from before the file, from a transfer, from a dividend put back into shares, or sold short where the file does not say so: the purchase that covered them is then taken for a new trade.");
  assert.strictEqual(part(html, "few"), "In a row with fewer than 30 closed trades, chance decides most of the average.");
  assert.deepStrictEqual(["split", "doubled", "fees", "accounts"].map((x) => part(html, x)), [null, null, null, null]);
  assert.ok(plain(html).includes("An alert counts when it came earlier the same New York day, for the same stock and direction: one from after the close, such as a V bottom of the day, does not count for the next day. Where your file gives only the day, an alert from any time of that day counts, also one after your trade. It does not show that the alert was your reason."));
  assert.ok(plain(html).includes("Daily scan signals, setup watches, CLSK moves, filings, halts and price levels are not matched"));
});
check("a trade known by its day only is not said to have come minutes after the alert", () => {
  const days = results([fill("2026-12-21", "CLSK", "buy", 100, 12)]);
  assert.ok(rows(days, "trade")[0].endsWith("breakout at $11.90, same day") && !plain(days).includes("earlier the same New York day") && plain(days).includes("Where your file gives only the day"));
  assert.ok(!plain(results(RESULTS.slice(0, 2))).includes("Where your file gives only the day"));
});
check("30 closed trades are not called few, 29 are, also in one row of the table only", () => {
  const many = (closed) => Array.from({ length: closed }, (_, i) => [fill(`2026-11-${String(1 + (i % 28)).padStart(2, "0")}T15:00:00.000Z`, `S${String.fromCharCode(65 + i)}`.slice(0, 5), "buy", 1, 10), fill("2026-12-01T15:00:00.000Z", `S${String.fromCharCode(65 + i)}`.slice(0, 5), "sell", 1, 11)]).flat();
  assert.deepStrictEqual([30, 29].map((k) => part(results(many(k)), "few") === null), [true, false]);
  const first = mt.pair(many(30)).trades[0].key;
  assert.ok(part(results(many(30), { matches: { [first]: { kind: "breakout", at: 1, price: 1 } } }), "few"));
});
check("splits, prices that halved, and fees the file does not give", () => {
  const html = results([fill("2026-12-01", "NVDA", "buy", 10, 1200), split("2026-12-10", "NVDA"), fill("2026-12-01", "A", "buy", 100, 10, { fees: null }), fill("2026-12-02", "A", "sell", 100, 5), fill("2026-12-03", "B", "buy", 1, 10), fill("2026-12-04", "B", "sell", 1, 11)]);
  assert.strictEqual(part(html, "split"), "Held through a stock split, or through a change of price or shares that looks like one, so not counted: NVDA (10 shares). Sales after it are matched with purchases after it, though some may have been of these shares.");
  assert.strictEqual(part(html, "doubled"), "Check for a stock split: the price of A fell by a third or rose by half, or more, while held overnight. Counted as it stands.");
  assert.strictEqual(part(html, "fees"), "Results are before fees for trades from a file that lists none.");
  assert.ok(rows(html, "trade").some((x) => x.startsWith("Dec 1 NVDA 10 $1,200.00 not followed: split")));
  assert.strictEqual(part(results([fill("2026-12-03", "B", "buy", 1, 10, { fees: null }), fill("2026-12-04", "B", "sell", 1, 11)]), "fees"), "Results are before fees: your file lists none.");
  const sold = rows(results([fill("2026-12-01", "A", "buy", 100, 10), fill("2026-12-02", "A", "sell", 40, 11), split("2026-12-10", "A")]), "trade")[0];
  assert.ok(sold.includes("$11.00 (60 through a split)"), sold);
});
check("trades from two accounts: that they are kept apart, and what to do if they are one", () => {
  const html = results([fill("2026-12-01", "A", "buy", 100, 10), fill("2026-12-02", "A", "sell", 100, 11, { account: "b" })]);
  assert.strictEqual(part(html, "accounts"), 'These are from 2 accounts, and a sale closes only shares of its own. If two of them are one account, forget the trades and add the files again: first a file that holds several accounts, then the others one by one, saying for each which account it is from.');
  assert.ok(part(html, "missing").includes("A (100 shares)"));
});
check("while the alerts are read only the trades are shown; when they cannot be read, what was matched before", () => {
  const waiting = results(RESULTS, { matches: {}, alerts: "reading" });
  assert.deepStrictEqual([waiting, results(RESULTS, { alerts: "reading" })].map((html) => rows(html, "group")), Array(2).fill(["All trades 3 1 of 2 +1.7% +$50.00"]));      // what was matched before is not all of it yet
  assert.ok(waiting.includes('role="status"') && plain(waiting).includes("Reading the app's alerts. This can take a minute when the server was asleep.") && !plain(waiting).includes("not known"));
  const failedRead = results(RESULTS, { alerts: "failed" });
  assert.ok(plain(failedRead).startsWith("The app's alerts could not be read just now. Trades matched before still show their alert.") && failedRead.includes('role="alert"'));
  assert.deepStrictEqual(rows(failedRead, "group").map((g) => g.split(" 1 ")[0]), ["All trades 3", "With an alert", "Without one", "Alert: v reversal"]);
  assert.ok(!/could not be read|Reading the app/.test(plain(results(RESULTS))));
});
check("the last 50 trades are listed, all of them counted", () => {
  const html = results(Array.from({ length: 51 }, (_, i) => fill(new Date(Date.UTC(2026, 9, 1 + i)).toISOString().slice(0, 10), "A", "buy", i + 1, 10)));
  assert.deepStrictEqual([rows(html, "trade").length, rows(html, "group")[0].startsWith("All trades 51 "), rows(html, "trade")[0].startsWith("Nov 20 A 51 ")], [50, true, true]);
  assert.ok(plain(html).endsWith("The last 50 of 51 trades are listed; the figures above count all of them.") && !plain(results(RESULTS)).includes("are listed;"));
});

// ---- the card in use
/** The card with React stood in for: draws again whenever its state changed, as React does. `answer` is what the reading of the alerts gave. */
function use(answer = {}) {
  const page = { answer, states: [], refs: [], memos: [], effects: [], asked: [] };
  const at = {};
  const changed = (before, deps) => !before || deps.some((d, i) => !Object.is(d, before[i]));
  const mod = load(CARD, {
    react: { ...React,
      useState: (first) => { const i = at.state++; if (!(i in page.states)) page.states[i] = first; return [page.states[i], (v) => { if (!Object.is(page.states[i], v)) { page.states[i] = v; at.again = true; } }]; },
      useRef: (first) => (page.refs[at.ref++] ??= { current: first }),
      useMemo: (make, deps) => { const i = at.memo++; if (changed(page.memos[i]?.deps, deps)) page.memos[i] = { deps, value: make() }; return page.memos[i].value; },
      useEffect: (run, deps) => { const i = at.effect++; if (changed(page.effects[i]?.deps, deps)) at.run.push(() => { page.effects[i]?.end?.(); page.effects[i] = { deps, end: run() }; }); } },
    "@/hooks/use-journal": { useAlertTimes: (on) => { page.asked.push(on); return page.answer; } },
  });
  const draw = () => {
    do {
      Object.assign(at, { state: 0, ref: 0, memo: 0, effect: 0, run: [], again: false });
      page.tree = mod.MyTradesCard({});
      at.run.forEach((run) => run());
    } while (at.again);
  };
  const find = (wanted, el = page.tree) => {
    if (Array.isArray(el)) return el.flatMap((x) => find(wanted, x));
    if (!el || typeof el !== "object") return [];
    return [...(wanted(el) ? [el] : []), ...find(wanted, el.props?.children ?? null)];
  };
  const whole = (el) => (Array.isArray(el) ? el.map(whole) : !el || typeof el !== "object" ? el
    : typeof el.type === "function" ? whole(el.type(el.props)) : { ...el, props: { ...el.props, children: whole(el.props?.children ?? null) } });      // with what the card's parts draw
  const button = (words) => find((el) => el.type === Button || el.type === "button", whole(page.tree)).find((el) => plain(renderToStaticMarkup(el)) === words);
  draw();
  return {
    page, draw,
    text: () => plain(renderToStaticMarkup(page.tree)),
    html: () => renderToStaticMarkup(page.tree),
    note: () => { const p = find((el) => el.type === "p" && el.props.role === "status")[0]; return p ? p.props.children : null; },
    preview: () => find((el) => el.type === mod.Preview)[0]?.props ?? null,
    results: () => find((el) => el.type === mod.Results)[0]?.props ?? null,
    press: (words) => { button(words).props.onClick(); draw(); },
    has: (words) => !!button(words),
    /** Chooses `value` in the list that offers it. */
    pick: (value) => {
      const offers = (el) => find((o) => o.type === "option", el).some((o) => o.props.value === value);
      find((el) => el.type === "select", whole(page.tree)).find(offers).props.onChange({ target: { value } });
      draw();
    },
    act: (fn) => { fn(); draw(); },
    async choose(text, more) {
      const chosen = text === undefined ? [] : [{ name: "history.csv", size: 100, text: async () => text, ...more }];
      const event = { target: { files: chosen, value: "history.csv" } };
      find((el) => el.type === "input" && el.props.type === "file")[0].props.onChange(event);
      await new Promise(setImmediate);
      draw();
      return event.target.value;
    },
  };
}
const kept = () => JSON.parse(store[mt.KEPT] ?? "null");
const fresh = (...a) => { Object.keys(store).forEach((k) => delete store[k]); Object.keys(listening).forEach((k) => delete listening[k]); global.window = browser; return use(...a); };
const FIRST = CSV("12/21/2026 09:35:00,CLSK,Buy,100,12", "12/21/2026 14:00:00,CLSK,Sell,100,13");
const SECOND = CSV("12/21/2026 14:00:00,CLSK,Sell,100,13", "12/22/2026 10:00:00,MARA,Buy,10,20");
const KEY = `CLSK|up|${T("14:35:00")}`;
const steps = {
  "before any trade is kept: what it does, nothing to forget, and the server is not asked for alerts": async () => {
    const card = fresh();
    assert.ok(card.text().startsWith("Your real trades, against the app's alerts Choose your broker's file Export your history") && card.text().includes("nothing in it is sent to the app's server."));
    assert.deepStrictEqual([card.has("Forget my trades"), card.results(), card.preview(), card.page.asked.includes(true)], [false, null, null, false]);
  },
  "a file is looked at first and kept only when the user says so; cancelled, nothing is kept": async () => {
    const card = fresh();
    assert.strictEqual(await card.choose(FIRST), "");                            // the picker is emptied, so that the same file can be chosen again
    assert.deepStrictEqual([card.preview().name, card.preview().adding.fills.length, kept(), card.results()], ["history.csv", 2, null, null]);
    card.press("Cancel");
    assert.deepStrictEqual([card.preview(), kept()], [null, null]);
    await card.choose(FIRST);
    card.press("Keep these trades");
    assert.deepStrictEqual([card.preview(), kept().fills.length, card.results().alerts, card.page.asked.at(-1), card.note()], [null, 2, "reading", true, null]);
    assert.ok(card.has("Add another file") && card.has("Forget my trades"));
  },
  "the alerts arrive after the trades: matched, shown and kept with them, also when the server later forgets them": async () => {
    const card = fresh();
    await card.choose(FIRST);
    card.act(card.preview().onKeep);
    assert.deepStrictEqual(kept().matches, {});
    card.act(() => { card.page.answer = { data: { alerts } }; });
    assert.deepStrictEqual([card.results().alerts, card.results().matches[KEY].kind, kept().matches[KEY].kind], ["read", "v_reversal", "v_reversal"]);
    const later = use({ data: { alerts: [["CLSK", "breakout", 1, S("2027-02-01T15:00:00Z"), 20]] } });             // the page opened again weeks later
    assert.deepStrictEqual([later.results().matches[KEY].kind, kept().matches[KEY].kind], ["v_reversal", "v_reversal"]);
    const cut = use({ isError: true });
    assert.deepStrictEqual([cut.results().alerts, cut.results().matches[KEY].kind], ["failed", "v_reversal"]);
  },
  "a second file is added to the first, what both hold counts once, and the same file again adds nothing": async () => {
    const card = fresh({ data: { alerts } });
    await card.choose(FIRST);
    card.act(card.preview().onKeep);
    await card.choose(SECOND);
    assert.deepStrictEqual([card.preview().adding.known.length, card.preview().adding.fresh.length], [1, 1]);
    card.act(card.preview().onKeep);
    assert.deepStrictEqual([kept().fills.map((f) => f.symbol), card.results().fills.length, kept().matches[KEY].kind], [["CLSK", "CLSK", "MARA"], 3, "v_reversal"]);
    await card.choose(FIRST);
    assert.ok(card.text().includes("All of them are already here.") && !card.has("Keep these trades"));
    card.press("Close");
    assert.deepStrictEqual([card.preview(), kept().fills.length], [null, 3]);
  },
  "the zone, the order and the account are the user's to say, and the next file starts afresh": async () => {
    const card = fresh();
    await card.choose(FIRST);
    card.pick("America/Chicago");
    assert.deepStrictEqual([card.preview().zone, card.preview().adding.fills[0].at], ["America/Chicago", T("15:35:00")]);
    card.pick(NY);
    card.act(card.preview().onKeep);
    await card.choose(CSV("12/21/2026,CLSK,Buy,100,12"));
    const { account, another } = card.preview().adding;
    assert.deepStrictEqual([account, card.preview().adding.alike.length], [kept().fills[0].account, 1]);
    card.pick(another);
    assert.deepStrictEqual([card.preview().adding.account, card.preview().adding.elsewhere], [another, 1]);
    card.act(card.preview().onKeep);
    assert.deepStrictEqual(kept().fills.map((f) => [f.at, f.account]), [["2026-12-21", another], [T("14:35:00"), account], [T("19:00:00"), account]]);
    const [bought, turn] = [CSV("12/28/2026,MARA,Buy,5,12"), CSV("12/28/2026,CLSK,Buy,5,12", "12/28/2026,CLSK,Sell,5,13")];
    const sides = (fills) => fills.filter((f) => f.at === "2026-12-28").map((f) => f.side);
    const said = () => { const { adding, other } = card.preview(); return [adding.fills, adding.joined, other].map(sides); };
    await card.choose(turn);
    assert.deepStrictEqual([card.preview().adding.account, said()], [account, [["buy", "sell"], ["buy", "sell"], ["sell", "buy"]]]);
    card.press("Use the other order");
    assert.deepStrictEqual(said(), [["sell", "buy"], ["sell", "buy"], ["buy", "sell"]]);
    card.act(card.preview().onTurn);
    assert.deepStrictEqual(said()[0], ["buy", "sell"]);
    card.act(card.preview().onTurn);
    card.act(() => card.preview().onAccount(another));
    assert.deepStrictEqual([card.preview().other, card.preview().adding.joined].map((f) => f.filter((x) => x.at === "2026-12-28").every((x) => x.account === another)), [true, true]);       // both orders under the account that was chosen
    await card.choose(bought);
    assert.deepStrictEqual(card.preview().adding.fills.map((f) => f.symbol), ["MARA"]);
    await card.choose(turn);
    assert.deepStrictEqual(said()[0], ["buy", "sell"]);
    card.act(card.preview().onTurn);
    card.act(card.preview().onKeep);
    assert.deepStrictEqual(kept().fills.slice(-2).map((f) => f.side), ["sell", "buy"]);        // kept as it was turned
  },
  "all is forgotten at the second press, not the first": async () => {
    const card = fresh();
    await card.choose(FIRST);
    card.act(card.preview().onKeep);
    card.press("Forget my trades");
    assert.deepStrictEqual([kept().fills.length, card.has("Forget my trades")], [2, false]);
    card.press("Yes, forget them all");
    assert.deepStrictEqual([kept(), card.results(), card.has("Choose your broker's file")], [null, null, true]);
    await card.choose(FIRST);
    card.act(card.preview().onKeep);
    assert.ok(card.has("Forget my trades"));                                     // it asks again next time
  },
  "a file too large, one that cannot be opened, none chosen, and a browser that keeps nothing": async () => {
    const card = fresh();
    await card.choose(FIRST, { size: 10 * 1024 * 1024 + 1 });
    assert.deepStrictEqual([card.note(), card.preview()], ["That file is larger than 10 MB. Export a shorter period.", null]);
    await card.choose(FIRST, { size: 10 * 1024 * 1024 });
    assert.deepStrictEqual([card.note(), card.preview() !== null], [null, true]);
    card.act(card.preview().onCancel);
    await card.choose(FIRST, { text: async () => { throw new Error("gone"); } });
    assert.deepStrictEqual([card.note(), card.preview()], ["The file could not be opened.", null]);
    await card.choose(undefined);
    assert.deepStrictEqual([card.note(), card.preview()], [null, null]);
    global.window = { ...browser, localStorage: { ...storage, setItem: () => { throw new Error("full"); } } };
    await card.choose(FIRST);
    card.act(card.preview().onKeep);
    assert.deepStrictEqual([card.note(), card.results().fills.length], ["This browser would not keep them, so they go when the page is closed.", 2]);
  },
  "a file that is looked at while another tab keeps trades is compared with those too": async () => {
    const card = fresh();
    await card.choose(SECOND);
    assert.deepStrictEqual([card.preview().adding.known.length, card.preview().adding.joined.length], [0, 2]);
    mt.keep({ fills: readBrokerFile(FIRST, NY).fills, matches: {} });
    card.act(() => listening.storage({ key: mt.KEPT }));
    assert.deepStrictEqual([card.preview().adding.known.length, card.preview().adding.joined.length], [1, 3]);
  },
  "another tab's trades are shown here, and not overwritten when the alerts arrive": async () => {
    const card = fresh();
    await card.choose(FIRST);
    card.act(card.preview().onKeep);
    const both = put(kept().fills, readBrokerFile(SECOND, NY).fills);
    mt.keep({ fills: both, matches: {} });                                       // the other tab adds a file; this one has not heard of it
    card.act(() => { card.page.answer = { data: { alerts } }; });
    assert.deepStrictEqual([kept().fills.length, kept().matches[KEY].kind], [3, "v_reversal"]);
    card.act(() => listening.storage({ key: "something else" }));
    assert.strictEqual(card.results().fills.length, 2);
    card.act(() => listening.storage({ key: mt.KEPT }));
    assert.strictEqual(card.results().fills.length, 3);
    mt.keep(nothing);
    card.act(() => listening.storage({ key: null }));                            // everything cleared
    assert.deepStrictEqual([card.results(), kept()], [null, null]);
    card.page.effects.forEach((e) => e.end?.());
    assert.deepStrictEqual(listening, {});
  },
  "the alerts arrive after the other tab forgot the trades: they stay forgotten": async () => {
    const card = fresh();
    await card.choose(FIRST);
    card.act(card.preview().onKeep);
    mt.keep(nothing);
    card.act(() => { card.page.answer = { data: { alerts } }; });
    assert.strictEqual(kept(), null);
  },
};
check("it stands on the Journal page, asks the server for nothing but the alerts and sends it nothing", () => {
  const calls = [];
  const hooks = load(src("hooks", "use-journal.ts"), { "@tanstack/react-query": { useQuery: (o) => o, useMutation: () => {}, useQueryClient: () => {} }, "@/lib/api": { apiFetch: (...a) => calls.push(a), apiPost: (...a) => calls.push(a) } });
  hooks.useAlertTimes(true).queryFn();
  assert.deepStrictEqual([calls, hooks.useAlertTimes(true).enabled, hooks.useAlertTimes(false).enabled], [[["/scorecard/alerts"]], true, false]);
  const page = fs.readFileSync(src("app", "journal", "page.tsx"), "utf8");
  assert.ok(page.includes("<MyTradesCard />") && !/alpaca/i.test(page));
  for (const f of [src("lib", "broker-file.ts"), src("lib", "my-trades.ts"), CARD]) assert.ok(!/fetch\(|apiPost|apiFetch|XMLHttpRequest|sendBeacon|WebSocket/.test(fs.readFileSync(f, "utf8")), `${f} sends something`);
});
(async () => {
  for (const [name, fn] of Object.entries(steps)) {
    await fn().catch(failed(name));
    n += 1;
  }
  console.log(`${n} checks passed`);
})().catch((e) => { console.error(e); process.exit(1); });
