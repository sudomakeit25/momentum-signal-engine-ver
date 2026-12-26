/** Reads a broker's export of trades (CSV). Everything here runs in the browser; nothing is sent anywhere.
 *
 * Brokers name and order their columns differently and change them, so columns are found by their headings, wherever
 * the heading row is, and a file may have several such rows (Interactive Brokers, thinkorswim). Which column says
 * bought or sold is told by what stands in it. What cannot be read for certain is left out, counted and named, since a
 * trade read wrongly passes for a result: a row that does not say which way it went, one whose shares times price is
 * not its own total, a number with a decimal comma. (Shares and price the other way round give the same total: the
 * preview shows the first rows for that.) */

/** One purchase or sale. `at` is an instant ("2026-12-24T15:31:05.000Z"), or a day when the file gives no time. */
export interface Fill {
  at: string;
  symbol: string;
  side: "buy" | "sell" | "split"; // "split": shares changed without a trade on this day; it carries none and only says that earlier lots no longer compare
  opens: boolean | null; // whether the file says it opens or closes a position; null when it does not say
  shares: number;
  price: number;
  fees: number | null; // null: the file does not say
  account: string; // a code: of the account's number ("#..."), or of the file's headings when it names none; "" for a split, which is of every account
}

export type Zone = "America/New_York" | "America/Chicago" | "America/Denver" | "America/Los_Angeles" | "UTC";
export type Skipped = "option" | "unfilled" | "other" | "unreadable" | "sum" | "no side" | "not a stock";
export interface BrokerFile {
  fills: Fill[]; // oldest first
  other: Fill[] | null; // the same with each day's rows the other way round, when nothing in the file says which came first
  against: boolean; // `fills` has each day's rows against the way the days run, since fewer shares are then closed that nobody opened
  skipped: Partial<Record<Skipped, number>>;
  problem: string | null; // why nothing could be read
  timed: boolean; // the file gives times, not only days
  zoneSaid: boolean; // every time in it names its own zone
}

// Headings, the best first. What was filled comes before what was ordered.
const DATE = ["filledtime", "filltime", "filledat", "exectime", "executiontime", "executedat", "transactiontime", "datetime", "dateandtime",
  "tradedate", "transactiondate", "activitydate", "activitytradedate", "rundate", "executiondate", "filleddate", "filldate", "date", "time"];
const CLOCK = ["tradetime", "executiontime", "time"];
const SYMBOL = ["symbol", "ticker", "tickersymbol", "instrument", "stock"];
const LETTERED = ["side", "buysell", "buyorsell", "bs", "orderside", "action", "orderaction", "transcode", "transtype", "direction"]; // B and S mean a side here
const SIDE = [...LETTERED, "transactiontype", "transaction", "activitytype", "activity", "tradetype", "type"];
const ORDERED = ["quantity", "qty", "shares", "totalqty"];
const SHARES = ["filledqty", "filledquantity", "fillqty", "fillquantity", "executedquantity", "executedqty", "execqty", "execquantity", "filled", ...ORDERED];
const PRICE = ["fillprice", "filledprice", "avgfillprice", "averagefillprice", "executionprice", "executedprice", "priceexecuted", "execprice", "avgexecprice",
  "avgprice", "averageprice", "filledavgprice", "tprice", "tradeprice", "shareprice", "pricepershare", "price"];
const FEES = /commission|^comm(fees?|s|inusd)?$|fees?$|^fees/;
const AMOUNT = ["fillamount", "filledamount", "netamount", "amount", "proceeds"];
const KIND = ["assetcategory", "assetclass", "securitytype", "instrumenttype", "producttype"];
const ACCOUNT = ["accountnumber", "clientaccountid", "accountid", "account", "accountname"];

interface Columns {
  date: number; clock: number; symbol: number; sides: number[]; lettered: number[]; shares: number; price: number; fees: number[]; amount: number;
  filled: boolean; status: number; effect: number; code: number; kind: number; type: number; description: number; level: number; currency: number;
  account: number; width: number;
}

/** What separates the cells: whatever is most frequent in the first lines. */
export function separator(text: string): string {
  const firstLines = text.split(/\r?\n/, 30).join("\n");
  const count = (mark: string) => firstLines.split(mark).length;
  return [",", "\t", ";"].reduce((best, mark) => (count(mark) > count(best) ? mark : best));
}

/** The file as rows of cells. Quoted cells may hold separators, line breaks and doubled quotes; a quote that is never
 * closed is a character like any other. (A byte order mark goes with the spaces around a cell.) */
export function cells(text: string, comma = separator(text)): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let open = -1; // where the quote began
  let literal = -1;
  for (let i = 0; i < text.length || open >= 0; i++) {
    if (i >= text.length) [literal, i, open, cell] = [open, open, -1, ""]; // never closed: on from there again
    const c = text[i];
    if (open >= 0) {
      if (c !== '"') cell += c;
      else if (text[i + 1] === '"') { cell += '"'; i++; }
      else open = -1;
    } else if (c === '"' && cell.trim() === "" && i !== literal) { open = i; cell = ""; }
    else if (c === comma) { row.push(cell.trim()); cell = ""; }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++;
      row.push(cell.trim());
      rows.push(row);
      row = [];
      cell = "";
    } else cell += c;
  }
  if (cell !== "" || row.length > 0) rows.push([...row, cell.trim()]);
  return rows;
}

const heading = (cell: string) => cell.toLowerCase().replace(/\(.*?\)/g, "").replace(/[^a-z]/g, "");

/** The row's columns when it is a heading row, else null. */
export function columns(row: string[]): Columns | null {
  const names = row.map(heading);
  const find = (wanted: string[], not = -1) => {
    const name = wanted.find((w) => names.some((n, i) => n === w && i !== not));
    return name === undefined ? -1 : names.findIndex((n, i) => n === name && i !== not);
  };
  const all = (wanted: string[]) => wanted.map((w) => names.indexOf(w)).filter((i) => i >= 0);
  const date = find(DATE);
  const shares = find(SHARES);
  const c: Columns = {
    date, clock: find(CLOCK, date), symbol: find(SYMBOL), sides: all(SIDE), lettered: all(LETTERED), shares, price: find(PRICE),
    fees: names.map((n, i) => (FEES.test(n) ? i : -1)).filter((i) => i >= 0), amount: find(AMOUNT), filled: shares >= 0 && !ORDERED.includes(names[shares]),
    status: find(["status", "orderstatus", "executionstatus", "fillstatus", "state"]), effect: find(["poseffect", "positioneffect", "openclose", "opencloseindicator"]), code: find(["code"]),
    kind: find(KIND), type: find(["type"]), description: find(["description", "name"]), level: find(["datadiscriminator", "levelofdetail"]),
    currency: find(["currency", "currencyprimary"]), account: find(ACCOUNT), width: row.length,
  };
  return [c.date, c.symbol, c.shares, c.price].every((i) => i >= 0) ? c : null;
}

/** Whether another part of the file starts here, one without trades: its rows are not to be read under the headings above.
 * A row with a number or a day in it is no heading row, whatever words stand beside them ("Stock", "Filled"). */
function otherPart(row: string[]): boolean {
  const names = row.map(heading);
  return (names[1] === "header" || (SYMBOL.some((s) => names.includes(s)) && [...SHARES, ...PRICE].some((s) => names.includes(s))))
    && !row.some((x) => amount(x) !== null || when(x, "UTC") !== null);
}

/** "$1,234.50", "(12.00)", "@4.41", "+100" as a number; null when it is not one, and for a comma that does not part
 * thousands ("12,50"). */
export function amount(text: string | undefined): number | null {
  const plain = (text ?? "").replace(/\u2212/g, "-").replace(/[$\s]|USD/gi, "").replace(/^@/, "");
  const inside = /^\((.+)\)$/.exec(plain);
  const digits = (inside ? inside[1] : plain).replace(/^\+/, "");
  if (!/^-?((\d{1,3}(,\d{3})+|\d+)(\.\d*)?|\.\d+)$/.test(digits)) return null;
  const value = Number(digits.replace(/,/g, ""));
  return inside ? -Math.abs(value) : value;
}

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const ZONES: Record<string, Zone> = {
  ET: "America/New_York", EST: "America/New_York", EDT: "America/New_York", CT: "America/Chicago", CST: "America/Chicago", CDT: "America/Chicago",
  MT: "America/Denver", MST: "America/Denver", MDT: "America/Denver", PT: "America/Los_Angeles", PST: "America/Los_Angeles", PDT: "America/Los_Angeles",
  UTC: "UTC", GMT: "UTC",
};

const clocks: Partial<Record<Zone, Intl.DateTimeFormat>> = {};
/** What the wall clock in a zone reads at an instant, as if it were UTC. */
function wall(ms: number, zone: Zone): number {
  const f = (clocks[zone] ??= new Intl.DateTimeFormat("en-US", {
    timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric",
  }));
  const p: Record<string, number> = {};
  f.formatToParts(new Date(ms)).forEach((x) => { p[x.type] = Number(x.value); });
  return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
}

/** The instant at which a zone's clock reads this. */
function instant(reads: number, zone: Zone): number {
  const guess = reads - (wall(reads, zone) - reads);
  return guess - (wall(guess, zone) - reads);
}

const FIGURES = /^(\d{1,2})[/-](\d{1,2})[/-](\d{4}|\d{2})/;
/** Whether the file writes 24/12 and never 12/24. */
function writesDayFirst(rows: string[][]): boolean {
  const written = rows.flatMap((r) => r.map((x) => FIGURES.exec(x))).filter((m): m is RegExpExecArray => m !== null);
  return written.some((m) => Number(m[1]) > 12) && !written.some((m) => Number(m[2]) > 12);
}

const days: Record<string, string> = {};
/** The New York day of a fill. */
export function newYorkDay(at: string): string {
  return at.length === 10 ? at : (days[at] ??= new Date(wall(Date.parse(at), "America/New_York")).toISOString().slice(0, 10));
}

/** A date, with or without a time, as the file writes it. Month first where it is written in figures, as US brokers do,
 * unless the file is known to write the day first; a "month" past 12 is refused, not turned round. Midnight sharp, by
 * the time as written or in New York, is a day without a time. */
export function when(text: string, zone: Zone, dayFirst = false): { at: string; said: boolean } | null {
  const asOf = /\bas of (.+)$/i.exec(text); // Schwab: "posted as of traded"
  const t = (asOf ? asOf[1] : text).trim();
  let m: RegExpExecArray | null;
  let y: number, mo: number, d: number;
  if ((m = /^(\d{4})[-/]?(\d{2})[-/]?(\d{2})(?!\d)/.exec(t))) [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  else if ((m = FIGURES.exec(t))) [y, mo, d] = [Number(m[3]), Number(m[dayFirst ? 2 : 1]), Number(m[dayFirst ? 1 : 2])];
  else if ((m = /^([A-Za-z]{3})[a-z]*\.?[ -](\d{1,2}),?[ -](\d{4})/.exec(t))) [y, mo, d] = [Number(m[3]), MONTHS.indexOf(m[1].toLowerCase()) + 1, Number(m[2])];
  else return null;
  if (y < 100) y += 2000;
  const day = new Date(Date.UTC(y, mo - 1, d));
  if (mo < 1 || y < 1990 || day.getUTCMonth() !== mo - 1 || day.getUTCDate() !== d) return null;
  const rest = t.slice(m[0].length).replace(/^[T;,\s]+/, "");
  const dayOnly = { at: day.toISOString().slice(0, 10), said: true };
  if (rest === "") return dayOnly;
  const c = /^(\d{1,2}):?(\d{2})(?::?(\d{2})(?:\.\d+)?)?\s*(AM|PM)?\s*(Z|[A-Z]{2,3}|[+-]\d{2}:?\d{2})?$/i.exec(rest);
  if (!c) return null;
  let hour = Number(c[1]);
  const [minute, second, half, mark] = [Number(c[2]), Number(c[3] ?? 0), (c[4] ?? "").toUpperCase(), (c[5] ?? "").toUpperCase()];
  if (half ? hour < 1 || hour > 12 : hour > 23) return null;
  if (minute > 59 || second > 59) return null;
  if (half) hour = (hour % 12) + (half === "PM" ? 12 : 0);
  if (hour === 0 && minute === 0 && second === 0) return dayOnly;
  const reads = day.getTime() + ((hour * 60 + minute) * 60 + second) * 1000;
  const offset = /^([+-])(\d{2}):?(\d{2})$/.exec(mark);
  if (mark && !offset && mark !== "Z" && !ZONES[mark]) return null;
  const ms = offset ? reads - (offset[1] === "-" ? -1 : 1) * (Number(offset[2]) * 60 + Number(offset[3])) * 60000
    : mark === "Z" ? reads : instant(reads, ZONES[mark] ?? zone);
  const newYork = new Date(wall(ms, "America/New_York")).toISOString();
  return newYork.slice(11, 19) === "00:00:00" ? { at: newYork.slice(0, 10), said: true } : { at: new Date(ms).toISOString(), said: mark !== "" };
}

/** "Sell Short", "YOU BOUGHT ...", "BUY_TO_OPEN" and the like: only the words it starts with count, since the rest may
 * be a company's name ("DIVIDEND RECEIVED BEST BUY CO"). null when it is neither a purchase nor a sale. `letters`: in a
 * column that says the side, B, S, SS and BC are words too. `undone`: a trade taken back. */
export function sideOf(text: string, letters = false): { side: "buy" | "sell"; opens: boolean | null; option: boolean; undone: boolean } | null {
  let t = text.toLowerCase().replace(/[_\s]+/g, " ").trim().replace(/^you /, "");
  const undone = /^cancel(led|ed)? |\(ca\.?\)$/.test(t);
  t = t.replace(/^cancel(led|ed)? /, "");
  const code = ({ bto: ["buy", true], sto: ["sell", true], btc: ["buy", false], stc: ["sell", false] } as const)[t as "bto"];
  if (code) return { side: code[0], opens: code[1], option: true, undone };
  const letter = letters ? ({ b: ["buy", null], s: ["sell", null], ss: ["sell", true], bc: ["buy", false] } as const)[t as "b"] : undefined;
  if (letter) return { side: letter[0], opens: letter[1], option: false, undone };
  const side = /^(bought|buy|bot|purchased?)\b/.test(t) ? "buy" : /^(sold|sell|sale|sld)\b|^short( sale| sell| sold)?$/.test(t) ? "sell" : null;
  if (!side) return null;
  const opens = /^(sold|sell) short\b|^short( sale| sell| sold)?$|^\w+ to open\b/.test(t) ? true : /^\w+ to (close|cover)\b/.test(t) ? false : null;
  return { side, opens, option: false, undone };
}

/** BRK/B, BRK B and BRK-B as BRK.B; null for what is not a US stock's ticker (five letters with an X at the end are a fund's). */
export function ticker(text: string): string | null {
  const m = /^([A-Z]{1,5})(?:[./ -]([A-Z]{1,2}))?$/.exec(text.trim().toUpperCase());
  return !m || /^[A-Z]{4}X$/.test(m[1]) ? null : m[2] ? `${m[1]}.${m[2]}` : m[1];
}

const optionSymbol = (s: string) => /\d{6}[CP]\d/i.test(s) || /\s\d.*\b[CP](ALL|UT)?$/i.test(s.trim());
/** A call or put with its strike or day; a "covered call" fund's name has neither. */
const optionWords = (s: string) => /\b(call|put)s?\b/i.test(s) &&
  /\$ ?\d|\d\/\d{1,2}\/\d|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? ?\d|\d ?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)/i.test(s);

const code = (text: string) => Array.from(text).reduce((h, x) => (h * 31 + x.charCodeAt(0)) >>> 0, 7).toString(36);
/** A short code for an account: enough to tell accounts apart without keeping the number. A name ("Individual") says little, and a file that
 * gives neither says only by its headings which broker it is from: these codes differ between brokers, not between two accounts at one. */
function accountCode(said: string, headings: string): string {
  const name = said.replace(/\W/g, "").toUpperCase();
  return name.replace(/\D/g, "").length >= 4 ? `#${code(name)}` : code(`${headings} ${name}`);
}

const wasFilled = (status: string) => !/unfill/i.test(status) && /fill|execut|complete|settled|^$/i.test(status);

/** Shares closed that nobody opened, with the fills in this order. */
function missing(fills: Fill[]): number {
  const held: Record<string, Record<string, number>> = {}; // by stock and account; below zero: sold short
  let shares = 0;
  fills.forEach((f) => {
    if (f.side === "split") { held[f.symbol] = {}; return; }
    const its = (held[f.symbol] ??= {});
    const way = f.side === "buy" ? 1 : -1;
    const before = its[f.account] ?? 0;
    const closes = Math.min(f.shares, Math.max(-way * before, 0));
    const opens = f.opens === false || (f.side === "sell" && f.opens !== true) ? 0 : f.shares - closes;
    shares += f.shares - closes - opens;
    its[f.account] = before + way * (closes + opens);
  });
  return shares;
}

/** By day, a split first, then by time. */
const sortKey = (f: Fill) => (f.side === "split" ? newYorkDay(f.at) : f.at.length === 10 ? `${f.at} ` : `${newYorkDay(f.at)} ${f.at}`);
/** Oldest first; fills of the same moment (or day) stay in the order given. Where only some of a stock's rows of a day have
 * a time, the others keep their places, and those with one stand by their times in the places that are left. */
export function inOrder(fills: Fill[]): Fill[] {
  const rows = fills.map((f, i) => ({ f, i, key: sortKey(f) }));
  const first = (a: (typeof rows)[0], b: (typeof rows)[0]) => (a.key < b.key ? -1 : a.key > b.key ? 1 : a.i - b.i);
  const place = ({ f, key }: (typeof rows)[0]) => [key.slice(0, 10), f.symbol, f.account].join("|");
  const open = new Set(rows.filter(({ f }) => f.at.length === 10).map(place));
  const among: Record<string, typeof rows> = {};
  rows.forEach((r) => { if (r.f.at.length > 10 && open.has(place(r))) (among[place(r)] ??= []).push(r); });
  Object.values(among).forEach((some) => {
    const places = some.map((r) => r.i);
    some.sort(first).forEach((r, n) => { r.i = places[n]; });
    some.forEach((r) => { r.key = r.key.slice(0, 11); }); // as those that have no time
  });
  return rows.sort(first).map((r) => r.f);
}

const splitOn = (at: string, symbol: string): Fill => ({ at: at.slice(0, 10), symbol, side: "split", opens: null, shares: 0, price: 0, fees: 0, account: "" });

/** A split named outside the trades, as Interactive Brokers does: "NVDA(US67066G1040) Split 10 for 1 (NVDA, NVIDIA CORP, ...)". */
function splitElsewhere(row: string[], dayFirst: boolean): Fill | null {
  const symbol = row.map((x) => /^([A-Z][A-Z. ]{0,6}) ?\([A-Z0-9]+\).*\b(split|stock dividend|merge[rd])\b/i.exec(x)).find((m) => m)?.[1];
  const on = row.map((x) => when(x, "America/New_York", dayFirst)).map((t) => (t ? newYorkDay(t.at) : "")).sort().pop(); // booked in the evening, in force the next day
  return symbol && ticker(symbol) && on ? splitOn(on, ticker(symbol) as string) : null;
}

export function readBrokerFile(text: string, zone: Zone): BrokerFile {
  const fills: Fill[] = [];
  const undone: Fill[] = [];
  const moved: Record<string, number> = {}; // shares that came or went without a trade, by day and stock
  const skipped: BrokerFile["skipped"] = {};
  const skip = (why: Skipped) => { skipped[why] = (skipped[why] ?? 0) + 1; };
  const empty = (problem: string): BrokerFile => ({ fills: [], other: null, against: false, skipped, problem, timed: false, zoneSaid: true });
  const mark = separator(text);
  const number = (cell: string) => (mark === ";" && cell.includes(",") ? null : amount(cell)); // there the comma is a decimal one
  const rows = cells(text, mark);
  if (!rows.some((r) => r.some((x) => x !== ""))) return empty("The file is empty.");
  const orders = rows.some((r) => r.some((x) => x.toLowerCase() === "order")); // Interactive Brokers lists each order, then its parts
  const dayFirst = writesDayFirst(rows);

  const parts: { c: Columns | null; headings: string; rows: string[][] }[] = [{ c: null, headings: "", rows: [] }];
  rows.forEach((r) => {
    const c = columns(r);
    if (c || otherPart(r)) parts.push({ c, headings: r.map(heading).join(" "), rows: [] });
    else parts[parts.length - 1].rows.push(r);
  });
  const layout = parts.find((p) => p.c)?.headings ?? "";
  let zoneSaid = true;
  parts.forEach(({ c, rows: some }) => {
    if (!c) {
      some.forEach((r) => { const s = splitElsewhere(r, dayFirst); if (s) { fills.push(s); skip("other"); } });
      return;
    }
    // The column that says bought or sold: one named for it, else whichever says so most often, else the sign of the shares or of the money.
    const says = (i: number) => (i === c.symbol ? 0 : some.filter((r) => /^(you |cancel|[bsp])/i.test(r[i] ?? "") && sideOf(r[i], c.lettered.includes(i))).length);
    const most = c.sides.find((i) => says(i) > 0)
      ?? Array.from({ length: c.width }, (_, i) => says(i)).reduce((best, n, i, all) => (n > (all[best] ?? 0) ? i : best), -1);
    const signed = (i: number) => i >= 0 && some.some((r) => (number(r[i] ?? "") ?? 0) < 0);
    const bySign = signed(c.shares) ? "shares" : signed(c.amount) ? "money" : null;
    let above: string[] = [];

    some.forEach((given) => {
      let r = given;
      const at = (i: number) => (i >= 0 ? r[i] ?? "" : "");
      if (c.level >= 0 && (orders ? at(c.level).toLowerCase() !== "order" : !/^(trade|execution)?$/i.test(at(c.level)))) return; // an order's parts, closed lots
      const priced = number(at(c.shares)) !== null && number(at(c.price)) !== null;
      if (at(c.symbol) === "" && (most < 0 || at(most) === "") && priced && /\d/.test(at(c.date)) && above.length) { // the next part of the order above
        r = r.slice();
        [c.symbol, most, c.status, c.kind, c.type, c.description, c.currency, c.account, c.effect].forEach((i) => { if (i >= 0 && !r[i]) r[i] = above[i] ?? ""; });
      } else above = r;
      if (at(c.symbol) === "" && at(c.shares) === "") return; // totals, notes, cash movements
      const symbol = ticker(at(c.symbol));
      if (!/\d/.test(at(c.date))) {
        if (symbol && c.status >= 0 && (!number(at(c.shares)) || !wasFilled(at(c.status)))) skip("unfilled"); // an order that never filled has no time
        else if (symbol && priced) skip("unreadable");
        return;
      }
      if (r.slice(c.width).some((x) => x !== "")) return skip("unreadable"); // more cells than headings: they have shifted
      const words = at(c.description);
      const said = most >= 0 ? sideOf(at(most), c.lettered.includes(most)) : null;
      if (said?.option || optionSymbol(at(c.symbol)) || /opt|call|put/i.test(at(c.kind)) || /option|call|put/i.test(at(c.type)) || optionWords(words)) return skip("option");
      const stamp = when(c.clock >= 0 && !/\d:\d/.test(at(c.date)) && at(c.clock) ? `${at(c.date)} ${at(c.clock)}` : at(c.date), zone, dayFirst);
      const booked = stamp && newYorkDay((when(at(c.date).replace(/ as of .*/i, ""), zone, dayFirst) ?? stamp).at); // new shares come in the evening, the new price the day after
      const raw = number(at(c.shares));
      const total = number(at(c.amount));
      if (symbol && booked && (/^SP[LR]$/.test(at(most)) || r.some((x) => /^((forward|reverse|stock) )?split$/i.test(x)) || (!said && r.some((x) => /\bsplit\b/i.test(x))))) {
        fills.push(splitOn(booked, symbol));
        return skip("other");
      }
      if (most >= 0 && !said) {
        if (symbol && booked && raw && !number(at(c.price)) && !total && !/\b(loan|lend|lent)/i.test(`${at(most)} ${words}`)) {
          const key = `${booked} ${symbol}`;
          moved[key] = (moved[key] ?? 0) + raw;
        }
        return skip("other");
      }
      if (/forex|cash|crypto|future|bond/i.test(at(c.kind)) || (at(c.currency) !== "" && !/^(usd|us\$|\$)$/i.test(at(c.currency)))) return skip("not a stock");
      if (raw === 0 && c.status >= 0) return skip("unfilled");
      if (!c.filled) { // of a filled column, a cancelled order's part counts
        if (!wasFilled(at(c.status))) return skip("unfilled");
        if (/part/i.test(at(c.status))) return skip("unreadable"); // how much of it is not said
      }
      if (!symbol) return skip("not a stock");
      const price = number(at(c.price).replace(/^-/, "")); // tastytrade writes what was paid as a minus
      if (!raw || !price || !stamp) return skip("unreadable");
      const way = said ? said.side : bySign === "shares" ? (raw > 0 ? "buy" : "sell") : bySign === "money" && total ? (total < 0 ? "buy" : "sell") : null;
      if (!way) return skip("no side");
      const shares = Math.abs(raw);
      const listed = c.fees.reduce((sum, i) => sum + Math.abs(number(at(i)) ?? 0), 0);
      if (total && Math.abs(Math.abs(total) - shares * price) > 0.02 * shares * price + listed + 1) return skip("sum");
      // The total may hold more of them than their columns list, or be all there is.
      const beyond = total ? (Math.abs(total) - shares * price) * (way === "buy" ? 1 : -1) : null;
      const fees = c.fees.length ? Math.max(listed, beyond ?? 0) : beyond;
      const [effect, code] = [at(c.effect), at(c.code)];
      const opens = /open|^o$/i.test(effect) || /(^|;)O(;|$)/.test(code) ? true : /clos|^c$/i.test(effect) || /(^|;)C(;|$)/.test(code) ? false : null;
      if (!stamp.said) zoneSaid = false;
      (said?.undone ? undone : fills).push({
        at: stamp.at, symbol, side: way, opens: said?.opens ?? opens, shares, price, fees: fees === null ? null : Math.round(fees * 1e4) / 1e4,
        account: accountCode(at(c.account), layout),
      });
    });
  });
  if (!parts.some((p) => p.c)) {
    return empty("No row of headings with a date, a symbol, a quantity and a price was found. Export the account's history or its filled orders as CSV.");
  }
  undone.forEach((u) => {
    const i = fills.findIndex((f) => f.symbol === u.symbol && f.account === u.account && f.side === u.side && f.shares === u.shares && f.price === u.price && newYorkDay(f.at) <= newYorkDay(u.at));
    if (i >= 0) fills.splice(i, 1);
    skip("other");
  });
  if (!fills.some((f) => f.side !== "split")) {
    return empty(skipped["no side"] ? "The file does not say which rows are purchases and which are sales." : "The headings were found, but no purchase or sale of a stock under them.");
  }

  // A day's rows run down the page or up it: the way in which fewer shares are closed that nobody opened, else the way the
  // days run, else up it: the brokers that give only days list the newest first. Unless both say the same, the other way is given too.
  const keys = fills.filter((f) => f.side !== "split").map(sortKey);
  const turns = keys.reduce((n, k, i) => (i === 0 || k === keys[i - 1] ? n : n + (k > keys[i - 1] ? 1 : -1)), 0);
  Object.keys(moved).filter((k) => Math.abs(moved[k]) > 1e-6).forEach((k) => fills.push(splitOn(k, k.slice(11))));
  const [down, up] = [inOrder(fills), inOrder(fills.slice().reverse())];
  const less = missing(down) - missing(up);
  const told = Math.abs(less) > 1e-6;
  const upward = told ? less > 0 : turns <= 0;
  const against = told && turns !== 0 && upward !== turns < 0;
  const sure = told && turns !== 0 && !against;
  return { fills: upward ? up : down, other: sure ? null : upward ? down : up, against, skipped, problem: null, timed: fills.some((f) => f.at.length > 10), zoneSaid };
}
