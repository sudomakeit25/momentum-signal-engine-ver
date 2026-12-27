// Checks the web's arithmetic for sold condors (frontend/src/lib/condor.ts) against the server's own, the exchanges' examples and sums done by hand,
// and what the two parts of the Options Builder that show it say. The chart library is stood in for: what it is given is checked, not what it draws.
//   node condor.check.cjs <frontend dir> <answers.json>    (written by tests/test_web_condor.py)
const fs = require("fs");
const assert = require("assert");
const { fromFrontend, load, noting, plain, src } = require("./load.cjs")(process.argv[2]);
const answers = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const React = fromFrontend("react");
const { chance, compare, condorOf, isTyped, NOTHING_TYPED, outcome, plan: planOf, premium, result, strangleMoney, typedFrom } = load(src("lib", "condor.ts"));
const on = (t, price, days, volatility) => ({ ...t, price: String(price), days: String(days), volatility: String(volatility) });
const plan = (t, ...today) => planOf(on(t, ...today));
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };
const near = (a, b, by) => assert.ok(Math.abs(a - b) <= by, `${a} is not within ${by} of ${b}`);

// ------------------------------------------------------------------------------------------------------------ the arithmetic
check("an option costs what the server says it does, to the cent", () => {
  const wrong = answers.premiums.filter(([type, strike, price, days, volatility, cost]) => premium(type, strike, price, days, volatility) !== cost);
  assert.deepStrictEqual([answers.premiums.length, wrong.slice(0, 5)], [4536, []]);
});
check("what a trade makes, its limits and where it breaks even are the server's", () => {
  assert.strictEqual(answers.trades.length, 600);
  for (const { legs, credit, most, least, even, made } of answers.trades) {
    const o = outcome(legs, credit), say = JSON.stringify([legs, credit, o]);
    assert.ok(o.most === most && o.least === least && o.even.length === even.length, say);
    even.forEach((at, i) => assert.ok(Math.abs(o.even[i] - at) < 0.00501, say));                      // the server's are not rounded yet
    assert.ok(o.even.every((at) => String(at) === String(Number(at.toFixed(2)))), say);
    made.forEach(([at, sum]) => assert.ok(Math.abs(result(legs, credit, at) - sum) < 0.0051, say));
  }
  assert.ok(answers.trades.some((t) => t.most === null) && answers.trades.some((t) => t.least === null) && answers.trades.some((t) => t.even.length === 0));
});
const QQQ = { putBuy: 580, putSell: 645, callSell: 715, callBuy: 785 };
const CLSK = { putBuy: 4.5, putSell: 5, callSell: 5.5, callBuy: 6 };
const WINGS = { putBuy: 90, putSell: 95, callSell: 110, callBuy: 130 };
check("a condor that brings in what its narrow wing is wide: nothing is made or lost below it", () => {
  assert.deepStrictEqual(outcome(condorOf(WINGS), 5), { most: 500, least: -1500, even: [90, 115] });
});
/** What `f` of the stock's price at expiration is on average, for a stock that drifts nowhere: the middles of 40,000 slices of a normal distribution. */
const average = (f, price, days, volatility) => {
  const move = (volatility / 100) * Math.sqrt(days / 365);
  let [sum, all] = [0, 0];
  for (let i = 0; i < 40000; i++) {
    const z = -8 + ((i + 0.5) * 16) / 40000, weight = Math.exp((-z * z) / 2);
    [sum, all] = [sum + weight * f(price * Math.exp(move * z - (move * move) / 2)), all + weight];
  }
  return sum / all;
};
check("the chance of a profit is how often the stock ends where the trade makes one", () => {
  const [putLeg, sold] = [condorOf(QQQ)[1], condorOf(QQQ).slice(1, 3)];
  for (const [legs, credit, price, days, volatility] of [
    [condorOf(QQQ), 17.27, 680.84, 45, 24], [condorOf(QQQ), 17.27, 708, 20, 24], [condorOf(CLSK), 0.39, 5.26, 45, 96], [sold, 19.01, 680.84, 45, 24],
    [condorOf(WINGS), 5, 92, 30, 30], [sold, 700, 680.84, 1100, 90], [[putLeg], 9, 600, 45, 24], [[{ ...putLeg, side: "buy" }], -9, 600, 45, 24], [condorOf(CLSK), 0.51, 5, 20, 90], [condorOf(CLSK), -0.1, 5, 20, 90],
  ]) near(chance(legs, credit, price, days, volatility), average((at) => (result(legs, credit, at) > 0 ? 1 : 0), price, days, volatility), 5e-4);
});
/** A condor with these strikes and premiums, as the server sends one. */
const sent = (price, strikes, premiums, days = 30, volatility = 30) => ({ stock_price: price, days, volatility, legs: condorOf(strikes).map((l, i) => ({ ...l, premium: premiums[i] })) });
check("the money that a strangle ties up is what the exchanges' own examples say", () => {
  // Cboe, Margin Requirement Examples (stock at $127.83) and Margin Manual, "Short Put and Short Call" (stock, fund on a broad index, index)
  for (const [price, [put, atPut], [call, atCall], part, money] of [
    [127.83, [125, 6.33], [135, 4.75], 20, 2273.6], [127.83, [130, 8.94], [130, 6.65], 20, 2556.6], [92.63, [90, 3.7], [90, 7], 20, 1852.6],
    [433.35, [435, 7.2], [435, 5.5], 15, 6500.25], [43.34, [45, 2.85], [45, 1.35], 15, 650.1],
  ]) near(compare(sent(price, { putBuy: put - 10, putSell: put, callSell: call, callBuy: call + 10 }, [0, atPut, atCall, 0]), part).strangle.money, money, 0.005);
});
check("far from the stock it is still 10% of its price or of the put's strike, and the dearer side decides with its premium", () => {
  assert.deepStrictEqual([
    strangleMoney(100, 70, 140, 0.1, 0.05, 20, 0.15),   // 10% of $100 for the call: more than 10% of $70 for the put
    strangleMoney(100, 90, 140, 4, 0.05, 20, 4.05),     // the put: 20 - 10 = 10, and 4 for it; the call: 10, and 0.05
    strangleMoney(100, 95, 103, 6, 3, 20, 9),           // the put: 15 + 6 = 21, against 17 + 3 for the call
    strangleMoney(100, 95, 103, 6, 3, 20, 4),           // 5 less received: 5 more to bring
    strangleMoney(50, 80, 120, 31, 0.05, 20, 31.05),    // a put in the money: 20% of $50, no more
    strangleMoney(100, 75, 130, 4, 0.5, 20, 4.5),       // the put: 10% of $75, and 4; the call: 10, and 0.50
  ].map((v) => Math.round(v * 100) / 100), [1000, 1000, 1500, 2000, 1000, 750]);
});
check("the money that a condor ties up: the most that it can lose, by the exchanges' examples", () => {
  for (const [price, [putBuy, putSell, callSell, callBuy], premiums, money] of [
    [127.83, [115, 125, 130, 140], [2.83, 6.33, 6.65, 3.38], 323], [127.83, [120, 125, 130, 135], [4.3, 6.33, 6.65, 4.75], 107], [1062, [1000, 1025, 1150, 1175], [32, 35.1, 9.4, 6.3], 1880],
  ]) {
    const { condor } = compare(sent(price, { putBuy, putSell, callSell, callBuy }, premiums), 20);
    assert.deepStrictEqual([condor.money, condor.jumped, condor.least], [money, money, -money]);
  }
  const { condor } = compare(answers.wild, 20);                                                            // brings in a cent more than its wings are wide
  assert.deepStrictEqual([condor.credit, condor.least, condor.money], [0.51, 1, 0]);
});
check("or what its sold options need by themselves, where that is less: far from the stock, with wide wings", () => {
  const wide = sent(100, { putBuy: 60, putSell: 90, callSell: 110, callBuy: 140 }, [0.02, 0.1, 0.1, 0.01], 3, 20), { condor, strangle } = compare(wide, 20);
  const up = premium("put", 90, 110, 3, 20) + premium("call", 110, 110, 3, 20);                            // at $110 the call is no longer out of the money: 20% of $110
  [[strangle.money, 1000], [condor.money, 1003], [condor.least, -2983], [strangle.jumped, 100 * (up - 0.2) + 2200], [condor.jumped, strangle.jumped + 3]].forEach(([a, b]) => near(a, b, 0.001));
  const wild = compare({ ...wide, volatility: 200 }, 20);                                                  // after the jump its options cost so much that what it can lose is less
  assert.ok(wild.condor.jumped === 2983 && wild.strangle.jumped > 2983 && Math.abs(wild.condor.money - 1003) < 0.001);
});
check("a condor on QQQ beside its strangle", () => {
  const { moves, condor, strangle } = compare(answers.qqq, 20), round = (x) => Math.round(x * 100) / 100, up = answers.jumped;
  assert.deepStrictEqual(moves, [-20, -10, -5, 5, 10, 20]);
  assert.deepStrictEqual([condor.credit, condor.most, condor.least, condor.even, condor.money], [17.27, 1727, -5273, [627.73, 732.27], 5273]);
  assert.deepStrictEqual([strangle.credit, strangle.most, strangle.least, strangle.even, strangle.legs.map((l) => [l.side, l.type, l.strike])],
    [19.01, 1901, null, [625.99, 734.01], [["sell", "put", 645], ["sell", "call", 715]]]);
  near(strangle.money, 100 * (0.2 * 680.84 - (715 - 680.84)), 0.01);                                       // $10,200.80; the premiums are what was received
  near(compare(answers.qqq, 15).strangle.money, 100 * 0.1 * 680.84, 0.01);                                 // 15% less 34.16 would be under the least of 10%
  near(strangle.jumped, 100 * (up["up put"] + up["up call"] - 19.01 + 0.2 * 748.924), 0.01);               // the call is in the money: nothing is taken off
  assert.deepStrictEqual([condor.ends, strangle.ends].map((ends) => ends.map(round)), [
    [-4773, -1497.4, 1727, 1727, -1665.4, -5273], [-8131.8, -1323.4, 1901, 1901, -1491.4, -8299.8]]);      // 544.672: 100.328 under the put, less 19.01
});
check("after a jump the worse of the two directions counts", () => {
  const near95 = sent(100, { putBuy: 80, putSell: 99, callSell: 130, callBuy: 150 }, [0.1, 3, 0.05, 0.01]);
  const { strangle } = compare(near95, 20), [p, c] = [premium("put", 99, 90, 30, 30), premium("call", 130, 90, 30, 30)];
  near(strangle.jumped, 100 * (p + c - 3.05 + 18), 0.01);                                                  // at $90 the put is in the money: 20% of $90
});
check("how far the larger move goes: twice the usual one, on steps of 5, from 20% to 95%", () => {
  const large = (days, volatility) => compare({ ...answers.qqq, days, volatility }, 20).moves;
  assert.deepStrictEqual([[45, 24], [45, 30], [45, 32.5], [45, 96], [1100, 24], [1100, 90]].map((a) => large(...a)[5]), [20, 20, 25, 65, 85, 95]);
  assert.deepStrictEqual(large(45, 96), [-65, -10, -5, 5, 10, 65]);
});

// ----------------------------------------------------------------------------------------------------------------- defending
const typed = (k, credit, more = {}) => ({ ...NOTHING_TYPED, ...Object.fromEntries(Object.entries(k).map(([name, v]) => [name, String(v)])), credit: String(credit), ...more });
const SOLD = typed(QQQ, 17.27);
const flat = (w) => [w.now, w.most, w.least, ...w.even];
/** The same condor with the broker's prices typed for all that the page asks for. */
const priced = (t, price, days, volatility, all) => {
  const first = plan(t, price, days, volatility), prices = { [first.puts.key]: all.puts, [first.calls.key]: all.calls };
  if (first.move) prices[first.move.brings.key] = all.move;
  if (first.roll.brings) prices[first.roll.brings.key] = all.later;
  return plan({ ...t, prices }, price, days, volatility);
};
check("with a broker's prices, by hand: 0.80 and 12.00 to buy back, 4.50 for the puts at 680/615, 22.00 for the condor 60 days out", () => {
  const p = priced({ ...SOLD, puts: "680", later: "60" }, 708, 20, 24, { puts: "0.80", calls: "12", move: "4.5", later: "22" });
  assert.deepStrictEqual([p.hold, p.move.way, p.roll.way].map(flat), [
    [0, 1727, -5273, 627.73, 732.27],                   // 17.27; 17.27 - 70; 645 - 17.27; 715 + 17.27
    [370, 2097, -4903, 659.03, 735.97],                 // 4.50 - 0.80 = 3.70: 20.97 in all; 680 - 20.97; 715 + 20.97
    [920, 2647, -4353, 618.53, 741.47]]);               // 22.00 - 12.80 = 9.20: 26.47 in all
  assert.deepStrictEqual([p.close, p.move.sold, p.move.bought, p.roll.days, p.roll.way.days, p.move.way.days], [{ now: -1280, result: 447 }, 680, 615, 60, 60, 20]);
  assert.deepStrictEqual([p.move.way.legs, p.roll.way.legs].map((legs) => legs.map((l) => l.strike)), [[615, 680, 715, 785], [580, 645, 715, 785]]);
  near(p.roll.way.chance, chance(condorOf(QQQ), 26.47, 708, 60, 24), 1e-12);
});
check("while no price is typed, the estimate for the day and the price of the stock counts", () => {
  const p = plan(SOLD, 708, 20, 24), costs = (type, a, b, days) => Math.round(100 * (premium(type, a, 708, days, 24) - premium(type, b, 708, days, 24))) / 100;
  const [puts, calls, moved, later] = [costs("put", 645, 580, 20), costs("call", 715, 785, 20), costs("put", 675, 610, 20), costs("put", 645, 580, 50) + costs("call", 715, 785, 50)];
  assert.deepStrictEqual([p.puts, p.calls, p.move.brings, p.roll.brings].map((x) => [x.estimate, x.used, x.typed, x.most, x.fits]),
    [[puts, puts, "", 65, true], [calls, calls, "", 70, true], [moved, moved, "", 65, true], [later, later, "", 70, true]]);
  assert.deepStrictEqual([p.close, flat(p.move.way), p.roll.way.now], [{ now: -1291, result: 436 }, [346, 2073, -4927, 654.27, 735.73], 925]);
  const { brings } = plan(typed(CLSK, 0.39), 5.26, 1070, 250).roll;                                        // rounded to the cent it would cost 0.51 between strikes 0.50 apart
  assert.deepStrictEqual([brings.estimate, brings.fits], [0.5, true]);
});
check("a condor closed at the prices it was opened at makes nothing", () => {
  for (const c of [answers.qqq, answers.clsk]) {
    const t = typedFrom(c), p = planOf(t);
    assert.deepStrictEqual([t.price, t.days, t.volatility, t.credit, t.estimate], [String(c.stock_price), "45", String(c.volatility), "", (c.net_premium / 100).toFixed(2)]);
    assert.ok(p.close.result === 0 && p.close.now === -c.net_premium && p.hold.most === c.max_profit && p.hold.least === c.max_loss, JSON.stringify(p));
    assert.deepStrictEqual(p.hold.even, c.breakevens);
    assert.strictEqual(planOf({ ...t, credit: "0.25" }).hold.most, 25);                                     // a typed premium goes before the page's own
    assert.deepStrictEqual(planOf({ ...t, credit: " " }), p);
  }
});
check("with fair prices all four ways make the same on average", () => {
  for (const [t, price, days, volatility] of [[SOLD, 708, 20, 24], [SOLD, 640, 30, 28], [typed({ putBuy: 80, putSell: 90, callSell: 110, callBuy: 125 }, 3.1), 118, 40, 45]]) {
    const p = plan(t, price, days, volatility), mean = (w) => average((at) => result(w.legs, w.credit, at), price, w.days, volatility);
    [p.hold, p.move.way, p.roll.way].forEach((w) => near(mean(w), p.close.result, 4));                       // up to eight premiums, each to the cent
    assert.ok(new Set([p.hold, p.move.way, p.roll.way].map((w) => Math.round(100 * w.chance))).size > 1);
  }
});
check("the side the stock is not near moves: the puts up when it has risen, the calls down when it has fallen", () => {
  const k = { putBuy: 90, putSell: 100, callSell: 110, callBuy: 120 }, prices = { puts: "0.5", calls: "3", move: "1.2", later: "4" };
  const risen = priced(typed(k, 3), 108, 20, 30, prices), fallen = priced(typed(k, 3), 102, 20, 30, { ...prices, puts: "3", calls: "0.5" });
  assert.deepStrictEqual([risen, fallen].map((p) => [p.nearer, p.strike, p.move.side, p.move.from, p.move.limit, p.move.sold, p.move.bought]),
    [["calls", 110, "puts", 100, 110, 105, 95], ["puts", 100, "calls", 110, 100, 105, 115]]);
  near(risen.gap, 200 / 108, 1e-9); near(fallen.gap, 200 / 102, 1e-9);
  const mirrored = ([now, most, least, a, b]) => [now, most, least, 210 - b, 210 - a];                       // around 105, the middle
  assert.deepStrictEqual([risen.move.way, risen.roll.way, risen.hold].map(flat), [fallen.move.way, fallen.roll.way, fallen.hold].map(flat).map(mirrored));
  assert.deepStrictEqual([flat(risen.move.way), risen.close, fallen.close], [[70, 370, -630, 101.3, 113.7], { now: -350, result: -50 }, { now: -350, result: -50 }]);
  const wide = priced(typed({ ...k, putBuy: 95, callBuy: 130 }, 3), 102, 20, 30, prices);                    // each side keeps its own width
  assert.deepStrictEqual([wide.puts.most, wide.calls.most, wide.move.brings.most, wide.roll.brings.most, wide.move.bought], [5, 20, 20, 20, 125]);
  assert.strictEqual(plan(typed({ ...k, putBuy: 85 }, 3), 102, 20, 30).roll.brings.most, 15);                // the later condor: as much as its wider side
});
check("a stock past a sold strike, at one, in the middle, and two sold strikes that are the same", () => {
  const k = { putBuy: 90, putSell: 100, callSell: 110, callBuy: 120 }, at = (price, strikes = k) => { const p = plan(typed(strikes, 3), price, 20, 30); return [p.nearer, Math.round(100 * p.gap) / 100, p.move && p.move.side]; };
  assert.deepStrictEqual([at(130), at(110), at(105), at(95), at(100)], [["calls", -15.38, "puts"], ["calls", 0, "puts"], [null, 4.76, null], ["puts", -5.26, "calls"], ["puts", 0, "calls"]]);
  assert.deepStrictEqual([at(104.9), at(105.1)], [["puts", 4.67, "calls"], ["calls", 4.66, "puts"]]);        // nearer in dollars, though not in percent of the strikes
  const same = { ...k, callSell: 100 };
  assert.deepStrictEqual([at(103, same), at(100, same), at(97, same)], [["calls", -2.91, null], [null, 0, null], ["puts", -3.09, null]]);
});
check("the suggested strike: about halfway to the stock, on steps the condor stands on, never past the other sold one", () => {
  const to = (price, ...strikes) => { const [putBuy, putSell, callSell, callBuy] = strikes; return plan(typed({ putBuy, putSell, callSell, callBuy }, 0.1), price, 20, 40).move.suggested; };
  assert.deepStrictEqual([
    to(708, 580, 645, 715, 785), to(650, 580, 645, 715, 785), to(900, 580, 645, 715, 785), to(300, 580, 645, 715, 785),
    to(108, 90, 100, 110, 120), to(101, 90, 100, 110, 120), to(102, 95, 97.5, 102.5, 105), to(101.9, 100, 101, 102, 103),
    to(100.9, 100, 100.5, 101, 101.5), to(4.2, 4.5, 5, 5.5, 6), to(5, 4.5, 5, 5.5, 6), to(2.4, 1, 1.5, 2.5, 3), to(25, 22.22, 23.22, 25.22, 26.22), to(5.3, 4.25, 4.75, 5.25, 5.75), to(1.5, 1.1, 1.3, 1.6, 1.9),
  ], [675, 685, 715, 645, 105, 105, 100, 101.5, 101, 5, 5, 2, 24.11, 5, 1.4]);
  const odd = plan(typed({ putBuy: 1.00001, putSell: 2.00001, callSell: 3.00001, callBuy: 4.00001 }, 0.4), 2.9, 20, 40);   // no step: nothing is suggested
  assert.deepStrictEqual([odd.move.suggested, odd.move.brings, odd.move.way, odd.hold.most], [null, null, null, 40]);
  const fine = plan(typed({ putBuy: 1, putSell: 1.0625, callSell: 1.1875, callBuy: 1.25 }, 0.02), 1.17, 20, 40).move;   // strikes finer than a cent stay whole
  assert.deepStrictEqual([fine.suggested, fine.bought], [1.1175, 1.055]);
});
check("a new sold strike: past the old one and up to the other; with it the same width, without floating dust", () => {
  const to = (puts, price = 708) => { const { move } = plan({ ...SOLD, puts, calls: puts }, price, 20, 24); return [!!move.brings, !!move.way, move.bought]; };
  assert.deepStrictEqual(["646", "715", "715.01", "645", "600", "abc"].map((s) => to(s).slice(0, 2)), [[true, true], [true, true], [false, false], [false, false], [false, false], [false, false]]);
  assert.deepStrictEqual(["714", "645", "644.99", "715", "800"].map((s) => to(s, 650).slice(0, 2)), [[true, true], [true, true], [false, false], [false, false], [false, false]]);
  assert.deepStrictEqual([to("700")[2], to("700", 650)[2]], [635, 770]);
  assert.strictEqual(plan(typed({ putBuy: 1.1, putSell: 1.4, callSell: 1.9, callBuy: 2.2 }, 0.1, { puts: "1.5" }), 1.8, 20, 60).move.bought, 1.2);
});
check("a condor that has cost more than it brought in: what was paid counts in every way of handling it", () => {
  const p = priced({ ...SOLD, credit: "-5" }, 708, 20, 24, { puts: "0.80", calls: "12", move: "4.2", later: "22" });
  assert.deepStrictEqual([p.hold, p.move.way, p.roll.way].map(flat), [
    [0, -500, -7500], [340, -160, -7160], [920, 420, -6580, 640.8, 719.2]]);                                // -5; 4.20 - 0.80 = 3.40: -1.60; 22.00 - 12.80 = 9.20: 4.20
  assert.deepStrictEqual([p.close, p.hold.chance], [{ now: -1280, result: -1780 }, 0]);
});
check("a strike typed for one side is kept for that side", () => {
  const t = { ...SOLD, puts: "690" };
  assert.deepStrictEqual([708, 650, 709].map((price) => { const { move } = plan(t, price, 20, 24); return [move.side, move.sold]; }), [["puts", 690], ["calls", 685], ["puts", 690]]);
});
check("a typed price counts only for what it was typed for: not with another strike, day or price of the stock", () => {
  const { puts, calls, move, roll } = plan(SOLD, 708, 20, 24), t = { ...SOLD, prices: { [puts.key]: "1", [calls.key]: "13", [move.brings.key]: "5", [roll.brings.key]: "23" } };
  const seen = (more = {}, price = 708, days = 20, volatility = 24) => { const p = plan({ ...t, ...more }, price, days, volatility); return [p.puts, p.calls, p.move.brings, p.roll.brings].map((x) => x.typed); };
  assert.deepStrictEqual([seen(), seen({}, 708, 20, 30), seen({ credit: "16" })], Array(3).fill(["1", "13", "5", "23"]));      // the broker's price does not hang on these
  assert.deepStrictEqual([seen({}, 708.01), seen({}, 708, 19)], Array(2).fill(["", "", "", ""]));
  assert.deepStrictEqual([seen({ puts: "680" }), seen({ later: "60" }), seen({ putBuy: "585" }), seen({ callBuy: "780" })], [["1", "13", "", "23"], ["1", "13", "5", ""], ["", "13", "", ""], ["1", "", "5", ""]]);
  assert.deepStrictEqual([{ putSell: "646" }, { callSell: "714" }].map((more) => seen(more)[3]), ["", ""]);     // the later condor has all four strikes
});
check("a price that cannot be: no result where it counts, and the rest goes on", () => {
  const { puts, calls, move, roll } = plan(SOLD, 708, 20, 24);
  const there = (prices) => { const p = plan({ ...SOLD, prices }, 708, 20, 24); return [p.puts.fits, p.calls.fits, !!p.close, !!p.move.way, !!p.roll.way, p.hold.most]; };
  assert.deepStrictEqual(["80", "-1", "1200", "x"].map((v) => there({ [calls.key]: v })), Array(4).fill([true, false, false, true, false, 1727]));
  assert.deepStrictEqual([there({ [puts.key]: "65.01" }), there({ [move.brings.key]: "66" }), there({ [roll.brings.key]: "70.01" })],
    [[false, true, false, false, false, 1727], [true, true, true, false, true, 1727], [true, true, true, true, false, 1727]]);
  assert.deepStrictEqual(there({ [calls.key]: "70", [puts.key]: "0" }), [true, true, true, true, true, 1727]);
  const tenths = typed({ putBuy: 1.1, putSell: 1.4, callSell: 1.9, callBuy: 2.2 }, 0.1), { key } = plan(tenths, 1.8, 20, 60).puts;
  assert.deepStrictEqual(["0.3", "0.31"].map((v) => plan({ ...tenths, prices: { [key]: v } }, 1.8, 20, 60).puts.fits), [true, false]);   // 1.4 - 1.1 is a hair less than 0.3
  assert.deepStrictEqual(plan({ ...SOLD, prices: { [calls.key]: " " } }, 708, 20, 24).close, plan(SOLD, 708, 20, 24).close);
});
check("a later expiration: whole days, after this one, ten years at most; 30 days more while none is typed", () => {
  const to = (later) => { const { roll } = plan({ ...SOLD, later }, 708, 20, 24); return [roll.days, !!roll.brings, !!roll.way]; };
  assert.deepStrictEqual(["", "21", "3650", "20", "19", "45.5", "3651", "-1"].map(to),
    [[50, true, true], [21, true, true], [3650, true, true], [20, false, false], [19, false, false], [45.5, false, false], [3651, false, false], [-1, false, false]]);
});
check("nothing is said before all of it is typed; then what cannot be right is named", () => {
  assert.deepStrictEqual([planOf(NOTHING_TYPED), isTyped(NOTHING_TYPED), isTyped(SOLD), isTyped(on(SOLD, 708, 20, 24))], [null, { today: false, condor: false }, { today: false, condor: true }, { today: true, condor: true }]);
  for (const empty of ["", "  "]) {
    for (const name of ["putBuy", "putSell", "callSell", "callBuy", "credit"]) {
      const t = { ...on(SOLD, 708, 20, 24), [name]: empty };
      assert.deepStrictEqual([isTyped(t), planOf(t)], [{ today: true, condor: false }, null]);
    }
    for (const name of ["price", "days", "volatility"]) {
      const t = { ...on(SOLD, 708, 20, 24), [name]: empty };
      assert.deepStrictEqual([isTyped(t), planOf(t)], [{ today: false, condor: true }, null]);
    }
  }
  const ORDER = "The strikes must rise in this order: bought put, sold put, sold call, bought call. Only the two sold ones may be the same.";
  const strikes = (...s) => plan(typed({ putBuy: s[0], putSell: s[1], callSell: s[2], callBuy: s[3] }, 5), 708, 20, 24);
  assert.deepStrictEqual([[785, 715, 645, 580], [645, 580, 785, 715], [580, 715, 645, 785], [580, 580, 715, 785], [580, 645, 785, 785], [0, 645, 715, 785], [-580, 645, 715, 785], ["x", 645, 715, 785], [580, 645, 715, 1e9]]
    .map((s) => strikes(...s)), Array(9).fill(ORDER));
  assert.ok(typeof strikes(580, 700, 700, 785) === "object");
  const PREMIUM = (most) => `Type the premium per share, as your broker lists it: 1.50, not 150. With these strikes this page takes from -${most} to ${most}.`;
  assert.deepStrictEqual(["350.01", "1727", "-350.01", "x"].map((credit) => plan({ ...SOLD, credit }, 708, 20, 24)), Array(4).fill(PREMIUM("$350.00")));
  assert.deepStrictEqual(["39", "2.51"].map((credit) => plan(typed(CLSK, credit), 5.1, 5, 95)), Array(2).fill(PREMIUM("$2.50")));
  assert.strictEqual(typeof plan(typed({ putBuy: 1.1, putSell: 1.4, callSell: 1.6, callBuy: 1.9 }, 1.5), 1.5, 20, 60), "object");   // five times 1.4 - 1.1 is a hair less than 1.5
});
check("a condor that was rolled again and again can be typed with all that it has brought in, though that is more than its wings are wide", () => {
  let [credit, days] = [0.39, 5];
  for (let i = 0; i < 4; i++) {
    const { roll } = plan(typed(CLSK, credit), 5.1, days, 95), next = plan(typed(CLSK, roll.way.credit), 5.1, roll.days, 95);
    assert.deepStrictEqual([next.hold.most, next.hold.least, next.hold.even], [roll.way.most, roll.way.least, roll.way.even]);
    credit = roll.way.credit;                                                                                 // and rolled again when it has five days left
  }
  assert.ok(credit > 1, String(credit));
});
check("a premium that a condor sold once cannot have brought is right only for one that was changed, and it says so", () => {
  const remark = (credit, more = {}) => plan({ ...SOLD, credit, ...more }, 708, 20, 24).remark;
  const ONLY = "Sold once, a condor with these strikes brings more than $0 and less than $70.00: this premium is right only if you have changed it since.";
  assert.deepStrictEqual(["70", "100", "350", "0", "-5", "-350"].map((credit) => remark(credit)), Array(6).fill(ONLY));
  assert.deepStrictEqual([remark("0.01"), remark("17.27"), remark("69.99"), planOf(typedFrom(answers.wild)).remark], [null, null, null, null]);   // the last: the page's own estimate, a cent too high
  assert.ok(answers.wild.net_premium === 51 && remark("65", { callBuy: "775" }).includes("less than $65.00"));
});

// --------------------------------------------------------------------------------------------------------- what the page says
const notes = noting(["CartesianGrid", "Line", "LineChart", "ReferenceLine", "ResponsiveContainer", "Tooltip", "XAxis", "YAxis"]);
const { given, made, texts, box, unseen } = notes;
const payoff = load(src("components", "market", "payoff-chart.tsx"), { recharts: {} });
const chart = { "react/jsx-runtime": notes.runtime, "@/components/market/payoff-chart": payoff };
const lines = load(src("components", "market", "outcome-lines.tsx"), { ...chart, recharts: notes.library });
const { CondorOrStrangle } = load(src("components", "market", "condor-or-strangle.tsx"), { ...chart, "@/components/market/outcome-lines": lines });
const { DefendCondor, EXAMPLE } = load(src("components", "market", "defend-condor.tsx"), { ...chart, "@/components/market/outcome-lines": lines });
const said = [];
const show = (t, fits = true) => { said.length = 0; return notes.draw(React.createElement(DefendCondor, { typed: t, fits, onType: (v) => said.push(v) })); };
const defend = (t = SOLD, price = 708, days = 20, volatility = 24) => show(t === NOTHING_TYPED ? t : on(t, price, days, volatility));
check("a price of the stock: whole dollars without cents, others with them, and strikes finer than a cent", () => {
  assert.deepStrictEqual([645, 4.5, 0.625, 1.0625, 627.73, 12345].map(payoff.stockPrice), ["$645", "$4.50", "$0.625", "$1.0625", "$627.73", "$12,345"]);
});
check("an estimated chance is never said to be certain", () => {
  assert.deepStrictEqual([1, 0.9999, 0.995, 0.9949, 0.64, 0.005, 0.0049, 1e-9, 0].map(payoff.chanceOf), ["over\u00a099%", "over\u00a099%", "over\u00a099%", "99%", "64%", "1%", "under\u00a01%", "under\u00a01%", "0%"]);
});
const ticked = [];
const beside = (condor, fund = false) => { ticked.length = 0; return notes.draw(React.createElement(CondorOrStrangle, { condor, fund, onFund: (v) => ticked.push(v) })); };
check("the strangle beside the condor, in words", () => {
  const text = plain(beside(answers.qqq));
  assert.ok(text.startsWith("Compared with a strangle A strangle is this condor without the two options you buy for protection: you only sell the $645 put and the $715 call. Iron condor Strangle Premium"), text);
  assert.deepStrictEqual(texts("figure"), [
    "Premium you receive $1,727 $1,901", "Money it ties up $5,273 $10,201", "The same after a sudden 10% move $5,273 $17,685", "Most you can lose -$5,273 No limit",
    "Breaks even at $627.73 $732.27 $625.99 $734.01", "Estimated chance of a profit 64% 66%"]);
  assert.deepStrictEqual(texts("end"), [
    "20% lower ($544.67) -$4,773 -91% -$8,132 -80%", "10% lower ($612.76) -$1,497 -28% -$1,323 -13%", "5% lower ($646.80) $1,727 33% $1,901 19%",
    "5% higher ($714.88) $1,727 33% $1,901 19%", "10% higher ($748.92) -$1,665 -32% -$1,491 -15%", "20% higher ($817.01) -$5,273 -100% -$8,300 -81%"]);
  assert.ok(text.endsWith("The small percentages are of the money tied up. A strangle usually ties up more, so a smaller percentage can still be more dollars. Iron condor Strangle " +
    "It is a fund on a broad index, such as SPY, and not one that multiplies it, such as TQQQ: the exchanges then ask for 15% of its price instead of 20%. " +
    "Money tied up is the least that the exchanges ask of a margin account, besides the premium you receive. For a fund that multiplies an index or a stock they ask two or three times as large " +
    "a part of its price, so more than is shown here. The account itself must hold at least $2,000, and brokers want well more than that " +
    "before they let you sell a strangle. They may ask for more on volatile stocks too. A condor never needs more than it can lose. What a strangle needs is worked out anew every day: it grows " +
    "when the stock moves against you, and the broker can then call for more money. On a stock or a fund, a sold option that ends in the money makes you buy or deliver 100 shares."), text);
  assert.deepStrictEqual(made.filter((p) => /text-(emerald|red)-400/.test(p.className || "")).map((p) => [/emerald/.test(p.className), plain(notes.draw(React.createElement("p", null, p.children)))[0] !== "-"]).filter(([green, plus]) => green !== plus), []);
});
check("a fund on a broad index needs less for its strangle, and the condor as much", () => {
  beside(answers.qqq);
  const tick = made.find((p) => p.type === "checkbox");
  assert.strictEqual(tick.checked, false);
  [true, false].forEach((checked) => tick.onChange({ target: { checked } }));
  assert.deepStrictEqual(ticked, [true, false]);
  beside(answers.qqq, true);
  assert.deepStrictEqual([texts("figure")[1], texts("figure")[2], texts("end")[0], made.find((p) => p.type === "checkbox").checked],
    ["Money it ties up, as an index fund $5,273 $6,808", "The same after a sudden 10% move $5,273 $13,941", "20% lower ($544.67) -$4,773 -91% -$8,132 -119%", true]);
});
check("the comparison of a cheap stock, of a single day, and of one that brings in all that its wings are wide", () => {
  const said = (c) => { const text = plain(beside(c)); return [/more dollars\. ?(.*?)Iron condor/.exec(text)[1].trim(), texts("figure")[1], texts("figure")[3], texts("end")[0]]; };
  assert.deepStrictEqual(said(answers.clsk), ["65% is about twice what a stock with this volatility usually moves in 45 days.", "Money it ties up $11 $81", "Most you can lose -$11 No limit", "65% lower ($1.84) -$11 -100% -$199 -245%"]);
  assert.ok(plain(beside(answers.clsk)).includes("you only sell the $5 put and the $5.50 call."));
  assert.strictEqual(said(answers.day)[0], "30% is about twice what a stock with this volatility usually moves in 1 day.");
  beside({ ...answers.qqq, days: 3 });
  assert.strictEqual(texts("figure")[5], "Estimated chance of a profit over 99% over 99%");
  assert.deepStrictEqual(said(answers.wild), ["", "Money it ties up $0 $81", "Most you can lose nothing, before fees No limit", "95% lower ($0.26) $1 $521 642%"]);
});
const drawn = () => { const [x] = given.XAxis, [y] = given.YAxis, [tip] = given.Tooltip; return { x, y, tip, data: given.LineChart[0].data, lines: given.Line, refs: given.ReferenceLine }; };
check("its drawing: both results for every price of the stock, with each strike and break-even among them", () => {
  beside(answers.qqq);
  const { x, y, tip, data, lines: both, refs } = drawn(), at = data.map((d) => d.at), { condor, strangle } = compare(answers.qqq, 20);
  assert.deepStrictEqual(both.map((l) => [l.dataKey, l.name, l.stroke, l.type, l.dot]), [["trade0", "Iron condor", "#338ced", "linear", false], ["trade1", "Strangle", "#e76624", "linear", false]]);
  assert.ok([580, 645, 715, 785, 627.73, 732.27, 625.99, 734.01, 680.84].every((p) => at.includes(p)) && at.every((p, i) => i === 0 || p > at[i - 1]) && data.length > 60);
  data.forEach((d) => assert.deepStrictEqual([d.trade0, d.trade1], [condor, strangle].map((s) => result(s.legs, s.credit, d.at))));
  [x.domain[0], at[0]].forEach((v) => near(v, 544.672, 1e-9)); [x.domain[1], at[at.length - 1]].forEach((v) => near(v, 817.008, 1e-9));
  assert.deepStrictEqual([x.type, x.dataKey, x.ticks.map(x.tickFormatter), y.tickFormatter(-9000), tip.labelFormatter(645), tip.formatter(-1323.4, "Strangle")],
    ["number", "at", ["$580", "$645", "$715", "$785"], "-$9,000", "Stock at $645", ["-$1,323", "Strangle"]]);
  assert.deepStrictEqual([refs.map((l) => [l.x, l.y, l.label?.value]), texts("legend")], [[[undefined, 0, undefined], [680.84, undefined, "price now"]], ["Iron condor", "Strangle"]]);
  const [frame] = given.ResponsiveContainer;
  assert.ok(frame.width === "100%" && frame.height >= 200 && frame.height <= 400);
  notes.draw(React.createElement(lines.OutcomeLines, { trades: [{ name: "a", color: "#fff", legs: condorOf(WINGS), credit: 3 }], price: 100, from: 94, to: 112 }));
  const within = given.LineChart[0].data.map((d) => d.at);                                                 // strikes and break-evens on both sides of what is drawn
  assert.deepStrictEqual([within[0], within[within.length - 1], [92, 95, 110, 113].map((at) => within.includes(at))], [94, 112, [false, true, true, false]]);
  beside(answers.clsk);
  given.XAxis[0].domain.forEach((v, i) => near(v, 5.26 * [0.35, 1.65][i], 1e-9));                           // as far as its larger move
});
check("both parts can be read: on the dark ground, one below the other on a phone, with lines, a scale and what a point says", () => {
  const seen = () => [given.Line.every((l) => l.strokeWidth === 2), given.YAxis[0].hide, given.YAxis[0].width, given.XAxis[0].hide, given.Tooltip[0].contentStyle.backgroundColor, given.Tooltip[0].itemStyle.color];
  const rows = () => made.map((p) => p.className || "").filter((c) => /(^| )grid( |$)/.test(c)).map((c) => c.split(" ").filter((x) => /grid-cols/.test(x)).join(" "));
  beside(answers.qqq);
  assert.deepStrictEqual([seen(), rows(), unseen()], [[true, undefined, 60, undefined, "#18181b", "#e4e4e7"], [], []]);
  defend({ ...SOLD, puts: "800" });
  assert.deepStrictEqual([seen(), rows().sort(), unseen()], [[true, undefined, 60, undefined, "#18181b", "#e4e4e7"], ["grid-cols-2", "grid-cols-2 sm:grid-cols-5", "sm:grid-cols-2 xl:grid-cols-4"], []]);
  defend(NOTHING_TYPED);
  assert.deepStrictEqual(unseen(), []);
  assert.ok(["Premium, a share", "Bought put"].every((label) => { const b = box(label); return b.type === "number" && b.step === "any" && b.inputMode === undefined && b.min === undefined; }));   // a point, and a minus, on a phone's keys too
});
const alerts = (html) => [...html.matchAll(/role="alert"[^>]*>(.*?)<\/p>/gs)].map((m) => plain(m[1]));
check("defending the example, in words", () => {
  assert.deepStrictEqual(EXAMPLE, on(SOLD, 708, 20, 24));
  const text = plain(show(EXAMPLE));
  assert.ok(!/<p[^>]*><\/p>/.test(show(EXAMPLE)));                                                         // no paragraph left without words
  assert.ok(text.includes(" a share From here down, numbers in grey are suggestions and estimates for a stock at $708, 20 days and a volatility of 24%, not quotes. Type your broker's prices over them, always the sold option's price less the " +
    "bought one's: then only the chance of a profit is still an estimate. A price you type counts until you change the stock's price, the days or its strikes. Hold"), text);
  assert.deepStrictEqual(texts("condor"), ["The condor you sold Bought put Sold put Sold call Bought call Premium, a share Clear"]);
  assert.deepStrictEqual(texts("now").map((t) => t.split(" From here down")[0]), ["The stock is 1.0% below the sold call ($715), the nearer of the two. To buy back both puts, a share To buy back both calls, a share"]);
  assert.deepStrictEqual(texts("way"), [
    "Hold Do nothing until expiration. If a stock or a fund then ends between a sold strike and the bought one next to it, you have to buy or deliver 100 shares, and the bought option no longer protects you. " +
      "Closing before that day avoids it. Now nothing Most you can make $1,727 Most you can lose -$5,273 Breaks even at $627.73, $732.27 Estimated chance of a profit 72%",
    "Move the puts up Buy back the puts and sell the same spread nearer to the stock, with the same expiration. New sold strike The 675/610 puts together bring, a share Now you receive $346 Most you can make $2,073 Most you can lose -$4,927 Breaks even at $654.27, $735.73 Estimated chance of a profit 68%",
    "Roll to a later expiration Buy back all four options and sell the same strikes with more time. Days to the new expiration The later condor brings, a share Now you receive $925 Most you can make $2,652 Most you can lose -$4,348 Breaks even at $618.48, $741.52 Estimated chance of a profit 64%",
    "Close now Buy back all four options. The trade is over. Now you pay $1,291 Result $436"]);
  assert.ok(text.endsWith("Result by the stock's price at expiration, for the roll at its later one Hold Move the puts to $675 Roll to 50 days All results are for one contract (100 shares) and count the trade from its start. " +
    "With fair prices all four ways make the same on average, what closing now makes: they differ in how often you win and in how much you can lose. Fees and the gap between the prices to buy and to sell at come on top, " +
    "for four options when you move a side or close, and for eight when you roll."), text);
  assert.ok(plain(defend(SOLD, 707.5, 1, 24.5)).includes("for a stock at $707.50, 1 day and a volatility of 24.5%, not quotes") && plain(defend(SOLD, 708, 1100)).includes("at $708, 1,100 days and"));
  defend(SOLD, 730);                                                                                          // closed at a loss
  assert.ok(texts("way")[3].endsWith(" Now you pay $2,300 Result -$573"), texts("way")[3]);
});
check("in grey what counts while a box is empty, and each box sets its own", () => {
  defend();
  const boxes = ["Bought put", "Sold put", "Sold call", "Bought call", "Premium, a share", "New sold strike", "Days to the new expiration"];
  assert.deepStrictEqual(boxes.map((b) => [box(b).value, box(b).placeholder]), [["580", undefined], ["645", undefined], ["715", undefined], ["785", undefined], ["17.27", undefined], ["", "675"], ["", "50"]]);
  assert.ok([...boxes, "To buy back both calls, a share"].every((b) => /(^| )text-zinc-100 placeholder:text-zinc-500$/.test(box(b).className)));   // else a typed price is as grey as an estimate
  show({ ...EXAMPLE, credit: "", estimate: "17.27" });
  assert.deepStrictEqual([box("Premium, a share").value, box("Premium, a share").placeholder, texts("way").length], ["", "17.27", 4]);
  const OWN = "The premium in grey is this page's estimate for the day it suggested this condor. If you have sold it, type what you received then, not what it costs now.";
  assert.deepStrictEqual([texts("condor"), plain(show({ ...EXAMPLE, estimate: "17.27" })).includes(OWN), plain(show(NOTHING_TYPED)).includes(OWN)], [[`The condor you sold Bought put Sold put Sold call Bought call Premium, a share ${OWN} Clear`], false, false]);
  show({ ...EXAMPLE, credit: "", estimate: "17.27" });
  boxes.forEach((b, i) => box(b).onChange({ target: { value: `v${i}` } }));
  assert.deepStrictEqual(said, ["putBuy", "putSell", "callSell", "callBuy", "credit", "puts", "later"].map((name, i) => ({ ...EXAMPLE, credit: "", estimate: i < 4 ? "" : "17.27", [name]: `v${i}` })));   // the page's own premium is for its own strikes
  defend({ ...SOLD, prices: { other: "9" } });
  const { puts, calls, move, roll } = plan(SOLD, 708, 20, 24), prices = ["To buy back both puts, a share", "To buy back both calls, a share", "The 675/610 puts together bring, a share", "The later condor brings, a share"];
  assert.deepStrictEqual(prices.map((b) => [box(b).value, box(b).placeholder]), [["", "0.76"], ["", "12.15"], ["", "4.22"], ["", "22.16"]]);
  prices.forEach((b, i) => box(b).onChange({ target: { value: String(i) } }));
  assert.deepStrictEqual(said.map((t) => t.prices), [puts, calls, move.brings, roll.brings].map((x, i) => ({ other: "9", [x.key]: String(i) })));
  show(said[1]);
  assert.strictEqual(box(prices[1]).value, "1");
  defend(SOLD, 707);
  assert.strictEqual(box(prices[0]).placeholder, "0.80");
  defend(SOLD, 650);
  box("New sold strike").onChange({ target: { value: "690" } });
  assert.deepStrictEqual([box("New sold strike").placeholder, said], ["685", [{ ...on(SOLD, 650, 20, 24), calls: "690" }]]);
});
check("where the stock stands", () => {
  const k = typed({ putBuy: 90, putSell: 100, callSell: 110, callBuy: 120 }, 3), same = { ...k, callSell: "100" };
  const at = (price, t = k) => { defend(t, price, 20, 30); return [texts("now")[0].split(" To buy back both puts")[0], texts("way")[1].split(" Buy back")[0]]; };
  assert.deepStrictEqual([at(102), at(110), at(105)], [
    ["The stock is 2.0% above the sold put ($100), the nearer of the two.", "Move the calls down"],
    ["The stock stands at the sold call ($110), the nearer of the two.", "Move the puts up"],
    ["The stock stands in the middle between the two sold strikes, so neither side is under pressure.", "Move a side Neither side is under pressure now."]]);
  assert.deepStrictEqual([at(121)[0], at(95)[0]], [
    "The stock is 9.1% above the sold call ($110). On a stock or a fund, the buyer of that option can exercise it any day: you would then have to deliver 100 shares at $110.",
    "The stock is 5.3% below the sold put ($100). On a stock or a fund, the buyer of that option can exercise it any day: you would then have to buy 100 shares at $100."]);
  assert.deepStrictEqual([at(100, same), at(103, same)[1]], [
    ["The stock stands at the strike of both sold options, where the condor makes the most.", "Move a side Neither side is under pressure now."],
    "Move a side The two sold strikes are the same already, so there is no side left to move."]);
});
check("a new strike that the stock is past already: the option sold there can be exercised at once, and it says so", () => {
  const PAST = "The stock is past this strike already: on a stock or a fund, the buyer of the option you sell can exercise it any day.";
  const warned = (t, price) => { defend(t, price); return texts("way").map((w) => w.includes(PAST)); };
  assert.deepStrictEqual([708, 708.01, 720].map((puts) => warned({ ...SOLD, puts: String(puts) }, 708)), [[false, false, false, false], [false, true, false, false], [false, false, false, false]]);   // at it, past it, and one that cannot be
  assert.deepStrictEqual([650, 649.99].map((calls) => warned({ ...SOLD, calls: String(calls) }, 650)[1]), [false, true]);
  assert.deepStrictEqual([warned(typed(CLSK, 0.39), 5.1)[1], box("New sold strike").placeholder], [true, "5"]);   // the page's own suggestion too: no other strike is left
});
check("what is typed and cannot be is said beside its box, and what hangs on it waits", () => {
  const { calls } = plan(SOLD, 708, 20, 24), WAITS = "Worked out as soon as the price above fits.";
  const html = defend({ ...SOLD, puts: "800", later: "20", prices: { [calls.key]: "80" } });
  assert.deepStrictEqual(alerts(html), ["Use a price from $0 to $70.00 a share: a spread is never worth more than the distance between its strikes.", "Use a strike above $645 and up to $715.", "Use whole days, more than 20 and up to 3,650."]);
  assert.deepStrictEqual(texts("way").map((t) => t.includes(WAITS)), [false, false, false, true]);
  assert.deepStrictEqual([texts("legend"), plain(html).includes("at expiration Hold")], [["Hold"], true]);
  defend({ ...SOLD, prices: { [calls.key]: "80" } });
  assert.deepStrictEqual(texts("way").map((t) => t.includes(WAITS)), [false, false, true, true]);
  defend({ ...SOLD, prices: { [plan(SOLD, 708, 20, 24).puts.key]: "80" } });
  assert.deepStrictEqual(texts("way").map((t) => t.includes(WAITS)), [false, true, true, true]);
  assert.deepStrictEqual([alerts(defend({ ...SOLD, calls: "800" }, 650)), alerts(defend(SOLD)), alerts(defend({ ...SOLD, later: "1100" }, 708, 1100))],
    [["Use a strike below $715 and down to $645."], [], ["Use whole days, more than 1,100 and up to 3,650."]]);
  assert.deepStrictEqual([alerts(defend({ ...SOLD, credit: "1727" })), texts("way")], [["Type the premium per share, as your broker lists it: 1.50, not 150. With these strikes this page takes from -$350.00 to $350.00."], []]);
  assert.deepStrictEqual([alerts(defend({ ...SOLD, credit: "70" })), texts("condor"), texts("way")[0].split(" avoids it. ")[1]], [[],
    ["The condor you sold Bought put Sold put Sold call Bought call Premium, a share Sold once, a condor with these strikes brings more than $0 and less than $70.00: this premium is right only if you have changed it since. Clear"],
    "Now nothing Most you can make $7,000 Most you can lose nothing, at these prices and before fees Breaks even at $785 Estimated chance of a profit 97%"]);                                   // above $785 it makes just nothing
});
check("before a condor is typed it says what to type, and offers an example; nothing is worked out for numbers that do not fit", () => {
  const buttons = () => made.filter((p) => p.onClick && p.variant).map((p) => [p.children, p.onClick]);
  const [FIRST, ALSO] = ["Type its four strikes and the premium you received for it. If you have changed it since, type all that you received less all that you paid.", "Above, type the stock's price now, the days that are left and the volatility."];
  const empty = plain(defend(NOTHING_TYPED));
  assert.ok(empty.endsWith(`Premium, a share ${FIRST} ${ALSO} Show an example`), empty);
  buttons().forEach(([, press]) => press());
  assert.deepStrictEqual([texts("way"), said], [[], [EXAMPLE]]);
  assert.ok(plain(show({ ...NOTHING_TYPED, putBuy: "580" })).endsWith(`Premium, a share ${FIRST} ${ALSO} Show an example Clear`));
  assert.ok(plain(show(SOLD)).endsWith(`Premium, a share ${ALSO} Show an example Clear`));
  assert.ok(plain(defend({ ...SOLD, credit: "" })).endsWith(`Premium, a share ${FIRST} Show an example Clear`));
  defend();
  assert.deepStrictEqual(buttons().map(([name]) => name), ["Clear"]);
  buttons()[0][1]();
  assert.ok(said.length === 1 && said[0] === NOTHING_TYPED);
  assert.deepStrictEqual([alerts(show(on(SOLD, 0, 20, 24), false)), texts("way"), alerts(show(on(typed({ putBuy: 9, putSell: 8, callSell: 7, callBuy: 6 }, 1), 0, 20, 24), false))], [[], [], []]);
});
check("a way that can no longer lose, one that can no longer win, and one that costs something now", () => {
  const { puts, calls, roll } = plan(SOLD, 708, 20, 24), way = (prices, i, t = SOLD) => { defend({ ...t, prices }); return texts("way")[i].split(" share ")[1]; };
  assert.ok(way({ [puts.key]: "0", [calls.key]: "1", [roll.brings.key]: "60" }, 2).startsWith("Now you receive $5,900 Most you can make $7,627 Most you can lose nothing, at these prices and before fees Breaks even at any price Estimated chance of a profit over 99%"));
  assert.ok(way({ [puts.key]: "5", [calls.key]: "60", [roll.brings.key]: "2" }, 2).startsWith("Now you pay $6,300 Most you can make -$4,573 Most you can lose -$11,573 Breaks even at no price Estimated chance of a profit 0%"));
});
check("its drawing: the ways that can be worked out, each with its own color, around the strikes and the price", () => {
  defend();
  const { x, data, lines: three, refs } = drawn(), p = plan(SOLD, 708, 20, 24);
  assert.deepStrictEqual(three.map((l) => [l.name, l.stroke]), [["Hold", "#338ced"], ["Move the puts to $675", "#e76624"], ["Roll to 50 days", "#00a888"]]);
  data.forEach((d) => assert.deepStrictEqual([d.trade0, d.trade1, d.trade2], [p.hold, p.move.way, p.roll.way].map((w) => result(w.legs, w.credit, d.at))));
  assert.deepStrictEqual([x.domain, x.ticks.map(x.tickFormatter), refs[1].x], [[559.5, 805.5], ["$580", "$645", "$715", "$785"], 708]);
  assert.ok(data.some((d) => d.at === 708));                                                                // so that the result at today's price can be pointed at
  defend(SOLD, 680);                                                                                          // in the middle: no side to move
  assert.deepStrictEqual(given.Line.map((l) => [l.name, l.stroke]), [["Hold", "#338ced"], ["Roll to 50 days", "#00a888"]]);
  defend(typed({ putBuy: 1, putSell: 2, callSell: 30, callBuy: 40 }, 0.5), 45, 20, 60);
  assert.deepStrictEqual(given.XAxis[0].domain, [0, 49.4]);                                                   // never below zero, and as far as the stock
  defend(typed({ putBuy: 90, putSell: 100, callSell: 100, callBuy: 110 }, 6), 97, 20, 30);
  assert.deepStrictEqual(given.XAxis[0].ticks, [90, 100, 110]);
});
console.log(`${n} checks passed`);
