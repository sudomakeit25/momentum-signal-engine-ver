/** Sold iron condors: the same trade without its protection beside one, and what defending one does. Prices are per share, as a
 * broker lists them; results are for one contract, which is 100 shares, at expiration. */

const SHARES = 100;

export interface Leg { type: "call" | "put"; side: "buy" | "sell"; strike: number }
/** From the lowest strike up. */
export interface Strikes { putBuy: number; putSell: number; callSell: number; callBuy: number }
/** The most and the least it can make (null: no limit), and where it breaks even. */
export interface Outcome { most: number | null; least: number | null; even: number[] }

const cents = (v: number) => Math.round(v * 100) / 100;
const strikeAt = (v: number) => Number(v.toFixed(4)); // 2.2, not 2.1999999999999997

export const condorOf = (k: Strikes): Leg[] => [
  { type: "put", side: "buy", strike: k.putBuy }, { type: "put", side: "sell", strike: k.putSell },
  { type: "call", side: "sell", strike: k.callSell }, { type: "call", side: "buy", strike: k.callBuy },
];

/** The part of a normal distribution that lies below x, by a series that is right to the last digits. */
function below(x: number): number {
  if (Math.abs(x) > 8) return x > 0 ? 1 : 0;
  let term = x, sum = x;
  for (let i = 3; Math.abs(term) > 1e-17; i += 2) sum += term *= (x * x) / i;
  return 0.5 + (sum * Math.exp((-x * x) / 2)) / Math.sqrt(2 * Math.PI);
}

/** What an option costs by Black-Scholes, as the server estimates it (src/trading/options_strategies.py): without interest or
 * dividends, to the cent and at least one. */
export function premium(type: Leg["type"], strike: number, price: number, days: number, volatility: number): number {
  const move = (volatility / 100) * Math.sqrt(days / 365);
  const d = Math.log(price / strike) / move + move / 2;
  const call = price * below(d) - strike * below(d - move);
  return Math.max(cents(type === "call" ? call : call - price + strike), 0.01);
}

/** What the options have made with the stock at `at`, when `credit` was taken in for them. */
export function result(legs: Leg[], credit: number, at: number): number {
  const worth = legs.reduce((sum, { type, side, strike }) => sum + (side === "buy" ? 1 : -1) * Math.max(type === "call" ? at - strike : strike - at, 0), 0);
  return cents((credit + worth) * SHARES);
}

/** The result runs in straight lines from a stock at zero to the lowest strike, from strike to strike, and on without end. */
export function outcome(legs: Leg[], credit: number): Outcome {
  const turns = [0, ...Array.from(new Set(legs.map((l) => l.strike))).sort((a, b) => a - b)];
  const made = turns.map((at) => result(legs, credit, at));
  const end = turns.length - 1;
  const beyond = legs.reduce((sum, l) => sum + (l.type === "put" ? 0 : l.side === "buy" ? SHARES : -SHARES), 0); // for each dollar more
  const even = turns.filter((at, i) => at > 0 && made[i] === 0);
  for (let i = 1; i <= end; i++) {
    if (made[i - 1] * made[i] < 0) even.push(turns[i - 1] + ((turns[i] - turns[i - 1]) * made[i - 1]) / (made[i - 1] - made[i]));
  }
  if (made[end] * beyond < 0) even.push(turns[end] - made[end] / beyond);
  return { most: beyond > 0 ? null : Math.max(...made), least: beyond < 0 ? null : Math.min(...made), even: even.map(cents).sort((a, b) => a - b) };
}

/** The estimated chance to end with a profit, for a stock that drifts nowhere. */
export function chance(legs: Leg[], credit: number, price: number, days: number, volatility: number): number {
  const move = (volatility / 100) * Math.sqrt(days / 365);
  const under = (at: number) => (at === 0 ? 0 : at === Infinity ? 1 : below(Math.log(at / price) / move + move / 2));
  const edges = [0, ...outcome(legs, credit).even, Infinity];
  return edges.slice(1).reduce((sum, to, i) => {
    const inside = to === Infinity ? edges[i] + 1 : (edges[i] + to) / 2;
    return sum + (result(legs, credit, inside) > 0 ? under(to) - under(edges[i]) : 0);
  }, 0);
}

// ------------------------------------------------------------------------------------------------ the strangle beside it

/** The least a margin account needs for a sold put and call besides the premium `received` for them, by the exchanges' rule
 * (Cboe Margin Manual): what both cost now, and for the dearer side `part` percent of the stock's price less what the option is
 * out of the money, but no less than 10%. */
export function strangleMoney(price: number, putStrike: number, callStrike: number, put: number, call: number, part: number, received: number): number {
  const forPut = Math.max((part / 100) * price - Math.max(price - putStrike, 0), 0.1 * putStrike);
  const forCall = Math.max((part / 100) * price - Math.max(callStrike - price, 0), 0.1 * price);
  return (put + call - received + (put + forPut > call + forCall ? forPut : forCall)) * SHARES;
}

export interface Sold extends Outcome { legs: Leg[]; credit: number; chance: number; money: number; jumped: number; ends: number[] }

export const JUMP = 10; // percent

/** A condor, and the strangle of its two sold options: `money` is what each ties up besides the premium received (the lesser of
 * what its sold options need and what it can lose, with what it paid for the bought ones), `jumped` the same right after a jump of
 * the stock, `ends` the result when the stock ends `moves` percent from here. */
export function compare(
  c: { stock_price: number; days: number; volatility: number; legs: (Leg & { premium: number })[] }, part: number,
): { moves: number[]; condor: Sold; strangle: Sold } {
  const { stock_price: price, days, volatility } = c;
  const large = Math.min(Math.max(5 * Math.round((2 * volatility * Math.sqrt(days / 365)) / 5), 20), 95); // twice the usual move
  const moves = [-large, -10, -5, 5, 10, large];
  const sold = c.legs.filter((l) => l.side === "sell");
  const [put, call] = (["put", "call"] as const).map((type) => sold.find((l) => l.type === type)!);
  const needs = (at: number, p: number, q: number) => strangleMoney(at, put.strike, call.strike, p, q, part, put.premium + call.premium);
  const after = [1 + JUMP / 100, 1 - JUMP / 100].map((by) => {
    const [p, q] = [put, call].map((l) => premium(l.type, l.strike, price * by, days, volatility));
    return needs(price * by, p, q);
  });
  const of = (legs: typeof sold): Sold => {
    const [received, paid] = (["sell", "buy"] as const).map((side) => legs.reduce((sum, l) => sum + (l.side === side ? l.premium : 0), 0));
    const credit = cents(received - paid);
    const o = outcome(legs, credit);
    const tied = (need: number) => Math.min(need + paid * SHARES, o.least === null ? Infinity : Math.max(-o.least, 0));
    return {
      ...o, legs, credit, chance: chance(legs, credit, price, days, volatility),
      money: tied(needs(price, put.premium, call.premium)), jumped: tied(Math.max(...after)),
      ends: moves.map((by) => result(legs, credit, price * (1 + by / 100))),
    };
  };
  return { moves, condor: of(c.legs), strangle: of(sold) };
}

// --------------------------------------------------------------------------------------------------- defending a condor

/** What is typed for a condor that was sold: the stock's price now, the days that are left and the volatility; its strikes and the
 * premium received for it, with all that changing it has brought in and cost; the sold strike to move the puts or the calls to and
 * the days to a later expiration (empty: as suggested); and the broker's prices, each under what it is for. */
export interface Typed {
  price: string; days: string; volatility: string;
  putBuy: string; putSell: string; callSell: string; callBuy: string; credit: string;
  estimate: string; // the page's own premium for a condor that it suggested: counts while none is typed
  puts: string; calls: string; later: string; prices: Record<string, string>;
}
export const NOTHING_TYPED: Typed = {
  price: "", days: "", volatility: "", putBuy: "", putSell: "", callSell: "", callBuy: "", credit: "", estimate: "", puts: "", calls: "", later: "", prices: {},
};

/** Whether the numbers of today are there, and the condor itself; the rest has something to stand in for it. */
export function isTyped(t: Typed): { today: boolean; condor: boolean } {
  const all = (...boxes: string[]) => boxes.every((x) => x.trim() !== "");
  return { today: all(t.price, t.days, t.volatility), condor: all(t.putBuy, t.putSell, t.callSell, t.callBuy, t.credit + t.estimate) };
}

/** The condor that the page suggests, on the day that it is suggested for. */
export function typedFrom(c: { stock_price: number; days: number; volatility: number; legs: Leg[]; net_premium: number }): Typed {
  const at = (type: Leg["type"], side: Leg["side"]) => String(c.legs.find((l) => l.type === type && l.side === side)?.strike ?? "");
  return {
    ...NOTHING_TYPED, price: String(c.stock_price), days: String(c.days), volatility: String(c.volatility),
    putBuy: at("put", "buy"), putSell: at("put", "sell"), callSell: at("call", "sell"), callBuy: at("call", "buy"), estimate: (c.net_premium / SHARES).toFixed(2),
  };
}

/** A price to buy or sell at now: what the broker says, or else the estimate. `most` is the distance between the strikes. */
export interface Price { key: string; estimate: number; typed: string; used: number; most: number; fits: boolean }
/** The trade as one way of handling it leaves it, counted from its start. `now` is what comes in for it today. */
export interface Way extends Outcome { legs: Leg[]; credit: number; days: number; chance: number; now: number }

export interface Plan {
  remark: string | null; // on a typed premium that is right only for a condor that was changed
  nearer: "puts" | "calls" | null; // the side the stock is nearer to: the one under pressure
  strike: number; gap: number; // its sold strike, and how far off it is in percent of the stock's price; below zero: the stock is past it
  puts: Price; calls: Price; // to buy each side back
  hold: Way;
  close: { now: number; result: number } | null;
  /** The other side, sold again at a strike past `from` and up or down to `limit`. */
  move: { side: "puts" | "calls"; from: number; limit: number; suggested: number | null; sold: number; bought: number; brings: Price | null; way: Way | null } | null;
  roll: { suggested: number; days: number; brings: Price | null; way: Way | null };
}

const STEPS = [10, 5, 2.5, 1, 0.5, 0.25, 0.1, 0.05, 0.025, 0.01, 0.005, 0.0025, 0.001];
export const LATEST = 3650; // days

/** Where the side that the stock is not near could go: about halfway to the stock and never past the other sold strike, on a
 * strike that a broker is likely to list. That is one on the steps of the condor's own strikes, or on a part of them down to
 * half a dollar; if halfway is too near for all of these, the two sold strikes are one step apart, and it is the other one. */
function halfway(k: Strikes, from: number, limit: number, price: number): number | null {
  const steps = STEPS.filter((step) => Object.values(k).every((strike) => Math.abs(strike / step - Math.round(strike / step)) < 1e-6));
  if (steps.length === 0) return null;
  const within = (at: number) => strikeAt(Math.min(Math.max(at, Math.min(from, limit)), Math.max(from, limit)));
  const tried = steps.filter((step) => step >= 0.5 || step === steps[0]).map((step) => within(Math.round((from + price) / 2 / step) * step));
  return tried.find((at) => at !== from) ?? limit;
}

/** What each way of handling the typed condor does; null while something is not typed yet, and in words what cannot be right. The
 * price, the days and the volatility are ones that the server takes too (optionsInputsFit). */
export function plan(t: Typed): Plan | string | null {
  const { today, condor } = isTyped(t);
  if (!today || !condor) return null;
  const [price, days, volatility] = [t.price, t.days, t.volatility].map(Number);
  const [putBuy, putSell, callSell, callBuy, credit] = [t.putBuy, t.putSell, t.callSell, t.callBuy, t.credit.trim() || t.estimate].map(Number);
  if (!(putBuy > 0 && putBuy < putSell && putSell <= callSell && callSell < callBuy && callBuy < 1e9)) {
    return "The strikes must rise in this order: bought put, sold put, sold call, bought call. Only the two sold ones may be the same.";
  }
  const k = { putBuy, putSell, callSell, callBuy };
  const [putWidth, callWidth] = [putSell - putBuy, callBuy - callSell];
  const widest = Math.max(putWidth, callWidth);
  if (!(Math.abs(credit) <= 5 * widest + 1e-9)) {
    const most = `$${(5 * widest).toFixed(2)}`;
    return `Type the premium per share, as your broker lists it: 1.50, not 150. With these strikes this page takes from -${most} to ${most}.`;
  }
  const remark = t.credit.trim() === "" || (credit > 0 && credit < widest) ? null
    : `Sold once, a condor with these strikes brings more than $0 and less than $${widest.toFixed(2)}: this premium is right only if you have changed it since.`;

  /** `what` says all that the price is for: with another strike, day or price of the stock, one typed before no longer counts. */
  const ask = (what: string, estimated: number, most: number): Price => {
    const key = `${what} at ${price}, ${days} days left`;
    const typed = t.prices[key] ?? "", estimate = Math.min(estimated, most);
    const used = typed.trim() === "" ? estimate : Number(typed);
    return { key, estimate, typed, used, most, fits: used >= 0 && used <= most + 1e-9 };
  };
  const costs = (type: Leg["type"], sold: number, bought: number, left: number) =>
    cents(premium(type, sold, price, left, volatility) - premium(type, bought, price, left, volatility));
  const way = (strikes: Strikes, left: number, now: number): Way => {
    const legs = condorOf(strikes), total = cents(credit + now);
    return { ...outcome(legs, total), legs, credit: total, days: left, chance: chance(legs, total, price, left, volatility), now: cents(now * SHARES) };
  };

  const puts = ask(`puts ${putSell}/${putBuy}`, costs("put", putSell, putBuy, days), putWidth);
  const calls = ask(`calls ${callSell}/${callBuy}`, costs("call", callSell, callBuy, days), callWidth);
  const back = puts.fits && calls.fits ? puts.used + calls.used : null; // to buy all four back
  const [toPut, toCall] = [price - putSell, callSell - price];
  const nearer = Math.abs(toPut - toCall) < 1e-9 ? null : toCall < toPut ? "calls" : "puts";

  let move: Plan["move"] = null;
  if (nearer && putSell < callSell) {
    const up = nearer === "calls", side = up ? "puts" : "calls"; // the puts go up, or the calls down
    const [from, limit, old] = up ? [putSell, callSell, puts] : [callSell, putSell, calls];
    const suggested = halfway(k, from, limit, price);
    const sold = t[side].trim() === "" ? suggested ?? NaN : Number(t[side]);
    const bought = strikeAt(up ? sold - putWidth : sold + callWidth);
    const fits = up ? sold > from && sold <= limit : sold < from && sold >= limit;
    const brings = fits ? ask(`${side} ${sold}/${bought}`, costs(up ? "put" : "call", sold, bought, days), old.most) : null;
    const strikes = up ? { ...k, putSell: sold, putBuy: bought } : { ...k, callSell: sold, callBuy: bought };
    move = { side, from, limit, suggested, sold, bought, brings, way: brings?.fits && old.fits ? way(strikes, days, brings.used - old.used) : null };
  }

  const suggested = days + 30;
  const later = t.later.trim() === "" ? suggested : Number(t.later);
  const brings = Number.isInteger(later) && later > days && later <= LATEST
    ? ask(`${putBuy}/${putSell}/${callSell}/${callBuy} for ${later} days`, cents(costs("put", putSell, putBuy, later) + costs("call", callSell, callBuy, later)), widest) : null;

  return {
    remark, nearer, strike: nearer === "puts" ? putSell : callSell, gap: (100 * Math.min(toPut, toCall)) / price, puts, calls, move,
    hold: way(k, days, 0),
    close: back === null ? null : { now: cents(-back * SHARES), result: cents((credit - back) * SHARES) },
    roll: { suggested, days: later, brings, way: brings?.fits && back !== null ? way(k, later, brings.used - back) : null },
  };
}
