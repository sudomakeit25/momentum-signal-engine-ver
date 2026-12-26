/** Pairs a broker's purchases and sales into trades, and says which of them had one of the app's alerts before them. All
 * of it runs in the browser, and what is kept is kept there: the journal on the server can be read by anybody. */
import { inOrder, newYorkDay } from "@/lib/broker-file";
import type { BrokerFile, Fill } from "@/lib/broker-file";

export const KEPT = "mse_my_trades";
const MINUTE = 60 * 1000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const NOTHING = 1e-6; // shares

/** One opening order and what closed it, first in, first out. */
export interface MyTrade {
  key: string;
  symbol: string;
  direction: "up" | "down"; // down: sold short
  at: string;
  shares: number;
  entry: number;
  closed: number; // shares
  exit: number | null;
  closedAt: string | null;
  pnl: number; // of the closed shares, after the fees the file gives
  pct: number | null;
  aside: boolean; // the rest was held through a split and is not followed further
  feesKnown: boolean;
}

export interface Paired {
  trades: MyTrade[]; // oldest first
  notOpened: Record<string, number>; // shares sold (or covered) that the files do not show being bought (or sold short)
  aside: Record<string, number>; // shares held through a split, or what looks like one: their prices no longer compare
}

interface Lot extends MyTrade { feeIn: number; feeOut: number; out: number; done: boolean; account: string }

const timed = (at: string) => at.length > 10;
const sameOrder = (a: string, b: string) => (timed(a) && timed(b) ? Math.abs(Date.parse(b) - Date.parse(a)) <= MINUTE : a === b); // an order filled in parts is one trade
const left = (l: Lot) => l.shares - l.closed;
const daysBetween = (a: string, b: string) => (Date.parse(newYorkDay(b)) - Date.parse(newYorkDay(a))) / DAY;

/** The lots that a split seems to have changed, by what closes them: many files never show one. Held overnight, and closed
 * at a price that even a wild stock does not reach in that time (three times the price or a third of it within two
 * months, 17 times within a year), or closed by k times as many shares, a whole or a half number, at about 1/k of the price. */
function throughSplit(lots: Lot[], f: Fill): Lot[] {
  const far = lots.filter((l) => {
    const move = Math.abs(Math.log(f.price / l.entry));
    if (move <= Math.log(3)) return false;
    const held = daysBetween(l.at, f.at);
    return held > 0 && move > 0.15 * Math.sqrt(held);
  });
  if (far.length > 0) return far;
  const shares = lots.reduce((sum, l) => sum + left(l), 0);
  const k = f.shares / shares;
  const likeOne = k > 1.4 && Math.abs(k * 2 - Math.round(k * 2)) < 0.01
    && Math.abs((f.shares * f.price) / lots.reduce((sum, l) => sum + left(l) * l.entry, 0) - 1) < 0.3;
  return likeOne && lots.every((l) => daysBetween(l.at, f.at) > 0) ? lots : [];
}

export function pair(fills: Fill[]): Paired {
  const lots: Lot[] = [];
  const held: Record<string, { up: Lot[]; down: Lot[] }> = {}; // a stock's open lots, oldest first
  const notOpened: Record<string, number> = {};
  const aside: Record<string, number> = {};
  inOrder(fills).forEach((f) => {
    const setAside = (l: Lot) => { aside[f.symbol] = (aside[f.symbol] ?? 0) + left(l); l.aside = l.done = true; };
    const open = (held[f.symbol] ??= { up: [], down: [] });
    if (f.side === "split") {
      [...open.up, ...open.down].forEach(setAside);
      held[f.symbol] = { up: [], down: [] };
      return;
    }
    const closes = f.side === "sell" ? "up" : "down";
    const theirs = open[closes].filter((l) => l.account === f.account);
    throughSplit(theirs, f).forEach(setAside);
    let rest = f.shares;
    theirs.filter((l) => !l.done).forEach((l) => {
      const n = Math.min(rest, left(l));
      if (n <= NOTHING) return;
      l.closed += n;
      l.out += n * f.price;
      l.feeOut += ((f.fees ?? 0) * n) / f.shares;
      l.feesKnown = l.feesKnown && f.fees !== null;
      l.closedAt = f.at;
      if (left(l) <= NOTHING) l.done = true;
      rest -= n;
    });
    if (theirs.some((l) => l.done)) open[closes] = open[closes].filter((l) => !l.done);
    if (rest <= NOTHING) return;
    if (f.opens === false || (f.side === "sell" && f.opens !== true)) {
      if (!aside[f.symbol]) notOpened[f.symbol] = (notOpened[f.symbol] ?? 0) + rest; // else they are the shares set aside
      return;
    }
    const direction = f.side === "buy" ? "up" : "down";
    const last = open[direction][open[direction].length - 1];
    const fee = ((f.fees ?? 0) * rest) / f.shares;
    if (last && last.closed === 0 && last.account === f.account && sameOrder(last.at, f.at)) {
      last.entry = (last.entry * last.shares + f.price * rest) / (last.shares + rest);
      last.shares += rest;
      last.feeIn += fee;
      last.feesKnown = last.feesKnown && f.fees !== null;
      return;
    }
    const lot: Lot = { key: "", symbol: f.symbol, direction, at: f.at, shares: rest, entry: f.price, closed: 0, exit: null, closedAt: null, pnl: 0, pct: null,
      aside: false, feesKnown: f.fees !== null, feeIn: fee, feeOut: 0, out: 0, done: false, account: f.account };
    lots.push(lot);
    open[direction].push(lot);
  });
  const seen: Record<string, number> = {};
  const trades = lots.map((l): MyTrade => {
    const id = `${l.symbol}|${l.direction}|${l.at}`;
    seen[id] = (seen[id] ?? 0) + 1;
    const cost = l.entry * l.closed;
    const pnl = l.closed > 0 ? (l.out - cost) * (l.direction === "up" ? 1 : -1) - l.feeOut - (l.feeIn * l.closed) / l.shares : 0;
    return { key: seen[id] > 1 ? `${id}|${seen[id]}` : id, symbol: l.symbol, direction: l.direction, at: l.at, shares: l.shares, entry: l.entry, closed: l.closed,
      exit: l.closed > 0 ? l.out / l.closed : null, closedAt: l.closedAt, pnl, pct: cost > 0 ? (pnl / cost) * 100 : null, aside: l.aside, feesKnown: l.feesKnown };
  });
  return { trades, notOpened, aside };
}

/** Held overnight while the price fell by a third or rose by half, or more. Counted, but a split of 3 for 2 or 2 for 1 looks the same. */
export const maySplit = (t: MyTrade) => t.exit !== null && t.closedAt !== null && Math.abs(Math.log(t.exit / t.entry)) > 0.4 && daysBetween(t.at, t.closedAt) > 0;

const same = (f: Fill) => [f.at, f.symbol, f.side, f.shares, f.price, f.account].join("|");
const near = (a: number, b: number) => Math.abs(a - b) <= 0.001 * Math.max(Math.abs(a), Math.abs(b));
const nearPrice = (a: number, b: number) => near(a, b) || Math.abs(a - b) <= 0.00501; // one export rounds to cents
const sum = (fills: Fill[], of: (f: Fill) => number) => fills.reduce((all, f) => all + of(f), 0);
const average = (fills: Fill[]) => sum(fills, (f) => f.shares * f.price) / sum(fills, (f) => f.shares);
/** Whether two rows can be of the same moment. Where both give times: within a minute, or whole hours apart, as when a file was read in the wrong zone. */
function sameMoment(a: Fill, b: Fill): boolean {
  if (!timed(a.at) || !timed(b.at)) return newYorkDay(a.at) === newYorkDay(b.at);
  const apart = Math.abs(Date.parse(a.at) - Date.parse(b.at));
  return apart <= 8 * HOUR + MINUTE && Math.min(apart % HOUR, HOUR - (apart % HOUR)) <= MINUTE;
}

/** Two or more rows, one after the other, that together are `order`; null when there are none. */
function partsOf(order: Fill, rows: Fill[]): Fill[] | null {
  let [from, shares, money] = [0, 0, 0];
  for (let to = 0; to < rows.length; to++) {
    shares += rows[to].shares;
    money += rows[to].shares * rows[to].price;
    for (; from <= to && shares > order.shares * 1.001; from++) {
      shares -= rows[from].shares;
      money -= rows[from].shares * rows[from].price;
    }
    if (to > from && near(shares, order.shares) && nearPrice(money / shares, order.price)) return rows.slice(from, to + 1);
  }
  return null;
}

/** The same trade told twice: `old` as it is kept, `now` as the new file has it; an order in the one may be its parts in the other. */
interface Twice { old: Fill[]; now: Fill[] }
export interface Compared {
  fresh: Fill[]; // in the file's order
  known: Twice[]; // the same to the letter
  alike: Twice[]; // the same day, stock, side, shares and price, from another export
  doubtful: Fill[]; // one of each stock and day of which both have purchases, or sales, that the other lacks
}

/** What the new file adds to what is kept, each account for itself. A row in both is known, but two like ones in one file are two. */
export function compare(kept: Fill[], added: Fill[]): Compared {
  const [known, alike]: Twice[][] = [[], []];
  const [gone, met] = [new Set<Fill>(), new Set<Fill>()];
  const twice = (list: Twice[], old: Fill[], now: Fill[]) => {
    old.forEach((f) => gone.add(f));
    now.forEach((f) => met.add(f));
    list.push({ old, now });
  };
  const byLetter: Record<string, Fill[]> = {};
  kept.forEach((f) => (byLetter[same(f)] ??= []).push(f));
  added.forEach((f) => { const old = byLetter[same(f)]?.shift(); if (old) twice(known, [old], [f]); });

  const on = (f: Fill, later = 0) => [new Date(Date.parse(newYorkDay(f.at)) + later * DAY).toISOString().slice(0, 10), f.symbol, f.side, f.account].join("|");
  const byDay: Record<string, Fill[]> = {};
  kept.forEach((f) => { if (!gone.has(f)) (byDay[on(f)] ??= []).push(f); });
  // First those of the same moment, which may lie on two days; then whatever their times say: one export gives the order's, the other the sale's.
  // Each time the same price before a like one, which may belong to the next purchase a cent away.
  const pairUp = (days: number[], fits: (o: Fill, f: Fill) => boolean) => added.filter((f) => !met.has(f)).forEach((f) => {
    const old = days.flatMap((later) => byDay[on(f, later)] ?? []).find((o) => !gone.has(o) && near(o.shares, f.shares) && nearPrice(o.price, f.price) && fits(o, f));
    if (old) twice(alike, [old], [f]);
  });
  const samePrice = (o: Fill, f: Fill) => Math.abs(o.price - f.price) < 1e-9;
  pairUp([0, -1, 1], (o, f) => sameMoment(o, f) && samePrice(o, f));
  pairUp([0, -1, 1], sameMoment);
  pairUp([0], samePrice);
  pairUp([0], () => true);
  const rest: Record<string, Fill[]> = {};
  added.forEach((f) => { if (!met.has(f)) (rest[on(f)] ??= []).push(f); });
  Object.keys(rest).forEach((k) => {
    const [olds, news] = [() => (byDay[k] ?? []).filter((f) => !gone.has(f)), () => rest[k].filter((f) => !met.has(f))];
    const whole = near(sum(olds(), (f) => f.shares), sum(news(), (f) => f.shares)) && nearPrice(average(olds()), average(news()));
    olds().forEach((o) => { const parts = partsOf(o, news()); if (parts) twice(alike, [o], parts); });
    news().forEach((f) => { const parts = partsOf(f, olds()); if (parts) twice(alike, parts, [f]); });
    // Of a day that is the same in all, what the search leaves over is told twice too: parts of several orders may lie among each other.
    if (whole && olds().length * news().length > 0) twice(alike, olds(), news());
  });
  const fresh = added.filter((f) => !met.has(f));
  const lacking = new Set(kept.filter((f) => !gone.has(f)).map((f) => on(f)));
  const doubtful: Record<string, Fill> = {};
  fresh.forEach((f) => { if (lacking.has(on(f))) doubtful[[newYorkDay(f.at), f.symbol].join()] ??= f; });
  return { fresh, known, alike, doubtful: Object.values(doubtful) };
}

/** What is kept with the new file's rows added. Of a trade told twice the new telling stays when it gives times, else the
 * old one, with what only the other says: the fees, and whether it opened or closed a position. A day's trades in a stock
 * stand as the new file has them, unless some that are here are not in it. */
function join(kept: Fill[], added: Fill[], { known, alike }: Compared): Fill[] {
  const twice = [...known, ...alike];
  const place = (f: Fill) => [newYorkDay(f.at), f.symbol, f.account].join("|");
  const met = new Set(twice.flatMap((t) => t.old));
  const partly = new Set(kept.filter((f) => !met.has(f)).map(place));
  const instead = new Map<Fill, Fill[]>();
  twice.forEach(({ old, now }) => {
    const [stays, goes] = now.every((f) => timed(f.at)) ? [now, old] : [old, now];
    const fees = goes.some((f) => f.fees === null) ? null : sum(goes, (f) => f.fees as number) / sum(stays, (f) => f.shares);
    const opens = goes.every((f) => f.opens === goes[0].opens) ? goes[0].opens : null;
    [...old, ...now].forEach((f) => instead.set(f, []));
    instead.set((partly.has(place(old[0])) ? old : now)[0], stays.map((f) => ({ ...f, fees: f.fees ?? (fees === null ? null : fees * f.shares), opens: f.opens ?? opens })));
  });
  return inOrder([...kept, ...added].flatMap((f) => instead.get(f) ?? [f]));
}

/** The accounts of these rows, with what the user can know them by: the stocks traded most, how many rows, and since when. */
export function accounts(fills: Fill[]): { code: string; stocks: string; rows: number; since: string }[] {
  const of: Record<string, { rows: number; since: string; traded: Record<string, number> }> = {};
  fills.forEach((f) => {
    if (f.side === "split") return;
    const [its, day] = [(of[f.account] ??= { rows: 0, since: "9", traded: {} }), newYorkDay(f.at)];
    its.rows += 1;
    its.traded[f.symbol] = (its.traded[f.symbol] ?? 0) + 1;
    if (day < its.since) its.since = day;
  });
  return Object.keys(of).map((code) => {
    const { rows, since, traded } = of[code];
    const names = Object.keys(traded).sort((a, b) => traded[b] - traded[a] || (a < b ? -1 : 1));
    return { code, rows, since, stocks: names.slice(0, 3).join(", ") + (names.length > 3 ? ` and ${names.length - 3} more` : "") };
  });
}

const numbered = (code: string) => code.startsWith("#");
const under = (account: string) => (f: Fill): Fill => ({ ...f, account: f.side === "split" ? "" : account });
const told = ({ known, alike }: Compared) => [...known, ...alike];
/** All that is said of each account's trades in each stock, in their order; how different stocks lie among each other is no news. */
function wording(fills: Fill[]): string {
  const of: Record<string, string[]> = {};
  fills.forEach((f) => (of[`${f.symbol}|${f.account}`] ??= []).push([same(f), f.fees, f.opens].join("|")));
  return Object.keys(of).sort().map((k) => of[k].join()).join();
}

/** The kept account that the rows of an account in a new file belong to: the one with the same number; else the one that
 * has the same trades (more than half of them) on the days that both traded; else, of those that share no such day and
 * whose file had the same headings, the one that traded these stocks most. null: one that is not here yet. */
function whose(kept: Fill[], rows: Fill[]): string | null {
  const code = rows[0].account;
  const [days, stocks] = [new Set(rows.map((f) => newYorkDay(f.at))), new Set(rows.map((f) => f.symbol))];
  let best: { code: string; share: number } | null = null;
  let alike: { code: string; rows: number } | null = null;
  for (const its of accounts(kept).map((a) => a.code)) {
    if (numbered(code) && its === code) return its;
    if (numbered(code) && numbered(its)) continue;
    const theirs = kept.filter((f) => f.account === its && f.side !== "split");
    const both = new Set(theirs.map((f) => newYorkDay(f.at)).filter((d) => days.has(d)));
    if (both.size === 0) {
      const inThese = theirs.filter((f) => stocks.has(f.symbol)).length;
      if (its.replace(/\++$/, "") === code && inThese > (alike?.rows ?? -1)) alike = { code: its, rows: inThese };
      continue;
    }
    const [old, now] = [theirs, rows].map((some) => some.filter((f) => both.has(newYorkDay(f.at))).map(under("")));
    const twice = told(compare(old, now));
    const share = Math.max(twice.flatMap((t) => t.old).length / old.length, twice.flatMap((t) => t.now).length / now.length);
    if (share > (best?.share ?? 0.5)) best = { code: its, share };
  }
  return (best ?? alike)?.code ?? null;
}

/** What a new file is to what is kept, and what would be kept with it. */
export interface Added extends Compared {
  fills: Fill[]; // the file's, each under its account
  account: string | null; // the file's account; null when it holds several
  another: string; // a code for an account that is not here yet
  elsewhere: number; // rows like ones that are kept in another account: they count too
  joined: Fill[];
  news: boolean; // whether `joined` differs from what is kept
}

/** `from`: the account that the user says the file is from, one that is kept or `another`. */
export function add(kept: Fill[], added: Fill[], from: string | null = null): Added {
  const here = accounts(kept).map((a) => a.code);
  const free = (code: string): string => (here.includes(code) ? free(`${code}+`) : code);
  const codes = accounts(added).map((a) => a.code);
  const to: Record<string, string> = {};
  codes.forEach((c) => {
    const left = kept.filter((f) => !Object.values(to).includes(f.account)); // two accounts of one file are never one here
    to[c] = codes.length === 1 && from !== null ? from : whose(left, added.filter((f) => f.side !== "split" && f.account === c)) ?? free(c);
  });
  const fills = added.map((f) => under(to[f.account])(f));
  const compared = compare(kept, fills);
  const likeOthers = (a: string) => told(compare(kept.filter((f) => f.account !== a).map(under("")), compared.fresh.filter((f) => f.account === a).map(under("")))).flatMap((t) => t.now).length;
  const joined = join(kept, fills, compared);
  return {
    ...compared, fills, account: codes.length === 1 ? to[codes[0]] : null, another: free(codes[0] ?? ""), joined,
    elsewhere: codes.reduce((n, c) => n + likeOthers(to[c]), 0),
    news: wording(joined) !== wording(kept),
  };
}

/** A chosen file with what is kept. Where it leaves open which of a day's trades came first, it is read in the order in
 * which fewer shares are closed that nobody opened, those that are here counted in; where that is no help, as its days run
 * (alone, a file that starts in the middle of a position may have said otherwise). `turned`: the user wants the other
 * order. `other`: all that would then be kept. */
export function fit(kept: Fill[], file: BrokerFile, from: string | null, turned: boolean): { adding: Added; other: Fill[] | null } {
  const first = add(kept, file.fills, from);
  if (!file.other) return { adding: first, other: null };
  const second = add(kept, file.other, from);
  const [one, two] = [first, second].map(({ joined }) => Object.values(pair(joined).notOpened).reduce((all, n) => all + n, 0));
  const swap = Math.abs(one - two) > NOTHING ? two < one : file.against;
  return swap !== turned ? { adding: second, other: first.joined } : { adding: first, other: second.joined };
}

/** GET /scorecard/alerts: one row an alert, [symbol, kind, 1 up or 0 down, when it went out in seconds, price]. */
export type AlertRow = [string, string, 0 | 1, number, number];
export interface Match { kind: string; at: number; price: number }
export type Matches = Record<string, Match | null>; // by the trade's key; null: no alert before it

/** For each trade, the last alert for that stock and direction earlier the same New York day. With a file that gives
 * only days it is the day's first, which may have come after the trade. Trades up to the first day on record, which may
 * be cut short, get no entry: whether an alert came before them is not known. */
export function matchAlerts(trades: MyTrade[], alerts: AlertRow[]): Matches {
  const out: Matches = {};
  if (alerts.length === 0) return out;
  const day = (s: number) => newYorkDay(new Date(s * 1000).toISOString());
  const byDay: Record<string, AlertRow[]> = {};
  let since = Infinity;
  alerts.forEach((a) => {
    since = Math.min(since, a[3]);
    (byDay[`${a[0]}|${a[2]}|${day(a[3])}`] ??= []).push(a);
  });
  const firstDay = day(since);
  trades.forEach((t) => {
    const its = newYorkDay(t.at);
    if (its <= firstDay) return;
    const some = (byDay[`${t.symbol}|${t.direction === "up" ? 1 : 0}|${its}`] ?? []).filter((a) => !timed(t.at) || a[3] * 1000 <= Date.parse(t.at));
    const best = some.length === 0 ? null : some.reduce((a, b) => ((timed(t.at) ? b[3] > a[3] : b[3] < a[3]) ? b : a));
    out[t.key] = best && { kind: best[1], at: best[3], price: best[4] };
  });
  return out;
}

/** Each trade's match: by the alerts as they are now, else as it was kept, since the server forgets its alerts after a while. */
export function rematch(fills: Fill[], kept: Matches, alerts: AlertRow[] | undefined): Matches {
  const { trades } = pair(fills);
  const now = alerts ? matchAlerts(trades, alerts) : {};
  const out: Matches = {};
  trades.forEach(({ key }) => { const m = key in now ? now[key] : kept[key]; if (m !== undefined) out[key] = m; });
  return out;
}

export interface Group { name: string; trades: number; closed: number; won: number; pnl: number; pct: number | null }

function group(name: string, trades: MyTrade[]): Group {
  const closed = trades.filter((t) => t.pct !== null);
  return { name, trades: trades.length, closed: closed.length, won: closed.filter((t) => t.pnl > 0).length, pnl: closed.reduce((s, t) => s + t.pnl, 0),
    pct: closed.length ? closed.reduce((s, t) => s + (t.pct as number), 0) / closed.length : null };
}

/** Everything, then split by whether an alert came first, then by the kind of alert (most trades first). */
export function summary(trades: MyTrade[], matches: Matches) {
  const known = trades.filter((t) => t.key in matches);
  const after = known.filter((t) => matches[t.key]);
  const kinds = after.map((t) => (matches[t.key] as Match).kind).filter((k, i, all) => all.indexOf(k) === i);
  return {
    all: group("All trades", trades),
    after: group("With an alert", after),
    without: group("Without one", known.filter((t) => !matches[t.key])),
    older: group("Before the alerts on record", trades.filter((t) => !(t.key in matches))),
    kinds: kinds.map((k) => group(k, after.filter((t) => (matches[t.key] as Match).kind === k))).sort((a, b) => b.trades - a.trades || (a.name < b.name ? -1 : 1)),
  };
}

export interface Kept { fills: Fill[]; matches: Matches }

const isFill = (f: unknown): f is Fill => {
  const x = f as Fill;
  return !!x && typeof x.at === "string" && !Number.isNaN(Date.parse(x.at)) && [x.symbol, x.account].every((t) => typeof t === "string") &&
    ["buy", "sell", "split"].includes(x.side) && [x.shares, x.price].every(Number.isFinite) && (x.fees === null || Number.isFinite(x.fees));
};
const isMatch = (m: unknown): m is Match | null => m === null ||
  (typeof (m as Match)?.kind === "string" && [(m as Match).at, (m as Match).price].every(Number.isFinite));

/** What this browser keeps; nothing when it keeps none, or cannot be asked. */
export function load(): Kept {
  try {
    const got = JSON.parse(window.localStorage.getItem(KEPT) ?? "null");
    const matches = got?.matches && typeof got.matches === "object" ? Object.entries(got.matches as Matches).filter(([, m]) => isMatch(m)) : [];
    return { fills: Array.isArray(got?.fills) ? got.fills.filter(isFill) : [], matches: Object.fromEntries(matches) };
  } catch {
    return { fills: [], matches: {} };
  }
}

/** Whether it was kept: a private window or a full store refuses. */
export function keep(what: Kept): boolean {
  try {
    if (what.fills.length === 0) window.localStorage.removeItem(KEPT);
    else window.localStorage.setItem(KEPT, JSON.stringify(what));
    return true;
  } catch {
    return false;
  }
}
