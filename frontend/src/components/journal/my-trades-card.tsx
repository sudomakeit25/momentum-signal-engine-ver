"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { FileUp } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useAlertTimes } from "@/hooks/use-journal";
import { newYorkDay, readBrokerFile } from "@/lib/broker-file";
import type { BrokerFile, Fill, Skipped, Zone } from "@/lib/broker-file";
import { accounts, fit, keep, KEPT, load, maySplit, pair, rematch, summary } from "@/lib/my-trades";
import type { Added, Group, Kept, Matches } from "@/lib/my-trades";
import { cn } from "@/lib/utils";

const LARGEST = 10 * 1024 * 1024;
const FEW = 30; // closed trades
const SHOWN = 50;

const ZONES: { zone: Zone; name: string }[] = [
  { zone: "America/New_York", name: "New York" }, { zone: "America/Chicago", name: "Chicago" }, { zone: "America/Denver", name: "Denver" },
  { zone: "America/Los_Angeles", name: "Los Angeles" }, { zone: "UTC", name: "UTC" },
];

const WHY: Record<Skipped, string> = {
  option: "options", unfilled: "orders not filled", other: "rows that are not a purchase or sale (dividends, transfers, splits)",
  "not a stock": "rows that are not a US stock", unreadable: "rows whose date, shares or price could not be read",
  sum: "rows whose shares times price is not their own total", "no side": "rows that do not say whether the shares were bought or sold",
};

const money = (v: number) => `${v < 0 ? "-" : "+"}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const price = (v: number) => `$${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 4 : 2 })}`;
const percent = (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
const count = (v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 4 });
const some = (n: number, one: string) => `${n.toLocaleString("en-US")} ${one}${n === 1 ? "" : "s"}`;
const named = (shares: Record<string, number>) => Object.keys(shares).sort().map((x) => `${x} (${some(Math.round(shares[x] * 1e4) / 1e4, "share")})`).join(", ");
const tone = (v: number | null) => (v === null || v === 0 ? "text-zinc-300" : v > 0 ? "text-emerald-400" : "text-red-400");

/** "Dec 24" or "Dec 24, 10:31 AM", New York time, with the year when it is not `year`. */
function moment(at: string, year: string): string {
  const day: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: newYorkDay(at).startsWith(year) ? undefined : "numeric" };
  if (at.length === 10) return new Date(`${at}T00:00:00Z`).toLocaleDateString("en-US", { ...day, timeZone: "UTC" });
  return new Date(at).toLocaleString("en-US", { ...day, hour: "numeric", minute: "2-digit", timeZone: "America/New_York" });
}

/** A day's trades the other way round, where that gives another result: the file does not say which came first. `used` and
 * `other` are all the trades that would be here with the file's in the one order and in the other. */
function OtherWay({ used, other, more, onTurn }: { used: Fill[]; other: Fill[]; more: boolean; onTurn: () => void }) {
  const [here, there] = [used, other].map((f) => summary(pair(f).trades, {}).all);
  if (here.closed === there.closed && here.won === there.won && Math.abs(here.pnl - there.pnl) < 0.005) return null;
  const made = (g: Group) => (g.closed ? `${some(g.closed, "closed trade")} made ${money(g.pnl)}` : "no trade is closed");
  return (
    <p className="mt-2 text-amber-300/90" data-part="order">
      The file does not say which of a day&apos;s trades came first, and it matters here. {more ? "Together with the trades already here: in" : "In"} the order
      used, {made(here)}; in the other order, {made(there)}.{" "}
      <button type="button" className="underline" onClick={onTurn}>Use the other order</button>
    </p>
  );
}

/** What was read from the chosen file, before any of it is kept. `adding`: what it is to the trades that are kept, in the
 * order chosen; `other`: all that would be kept in the other order, where the file leaves that open. */
export function Preview({ name, file, kept, adding, other, zone, onZone, onTurn, onAccount, onKeep, onCancel }: {
  name: string; file: BrokerFile; kept: Fill[]; adding: Added; other: Fill[] | null; zone: Zone; onZone: (z: Zone) => void; onTurn: () => void;
  onAccount: (code: string) => void; onKeep: () => void; onCancel: () => void;
}) {
  const { known, account, another, elsewhere, doubtful, news } = adding;
  const here = accounts(kept);
  const real = adding.fills.filter((f) => f.side !== "split");
  const bought = real.filter((f) => f.side === "buy").length;
  const stocks = new Set(real.map((f) => f.symbol)).size;
  const left = (Object.keys(file.skipped) as Skipped[]).map((why) => `${WHY[why]} (${file.skipped[why]})`);
  const again = known.filter((k) => k.now[0].side !== "split").length;
  const alike = adding.alike.reduce((n, a) => n + a.now.length, 0);
  return (
    <div className="mt-3 rounded border border-zinc-700 bg-zinc-950/40 p-3 text-xs text-zinc-400" data-part="preview">
      <p className="break-all text-sm text-zinc-200">{name}</p>
      {file.problem ? (
        <p role="alert" className="mt-1 text-amber-300/90">{file.problem}</p>
      ) : (
        <>
          <p className="mt-1">
            {some(bought, "purchase")} and {some(real.length - bought, "sale")} of {some(stocks, "stock")}, {newYorkDay(real[0].at)} to {newYorkDay(real[real.length - 1].at)}.
          </p>
          {here.length > 0 && account !== null && (
            <label className="mt-2 block" data-part="account">
              This file is from{" "}
              <select value={account} onChange={(e) => onAccount(e.target.value)} className="max-w-full rounded border border-zinc-700 bg-zinc-900 px-1 py-0.5 text-zinc-200">
                {here.map((a) => (
                  <option key={a.code} value={a.code}>{here.length === 1 ? "the account already here" : `the account with ${a.stocks} (${some(a.rows, "row")} since ${a.since})`}</option>
                ))}
                <option value={another}>another account</option>
              </select>
              . A sale closes only shares of its own account.
            </label>
          )}
          {account === null && (
            <p className="mt-2" data-part="account">
              The file holds {accounts(adding.fills).length} accounts. They are kept apart: a sale closes only shares of its own account.
            </p>
          )}
          {again > 0 && (
            <p className="mt-2">
              {again < real.length ? `${count(again)} of them are already here and are not counted twice.`
                : `All of them are already here.${news ? " The file still adds a split, fees or another order of a day's trades." : ""}`}
            </p>
          )}
          {alike > 0 && (
            <p className="mt-2 text-amber-300/90" data-part="alike">
              {alike === 1 ? "One looks like a trade" : `${count(alike)} look like trades`} already here from another export: the same day, stock, shares and price. Counted once.
            </p>
          )}
          {elsewhere > 0 && (
            <p className="mt-2 text-amber-300/90" data-part="elsewhere">
              {elsewhere === 1 ? "One is like a trade" : `${count(elsewhere)} are like trades`} already here from another account: the same day, stock, shares and price. Counted as well.
              If {elsewhere === 1 ? "it is the same trade" : "they are the same trades"}, {account === null ? "forget the trades and add this file first."
                : "choose that account above, or, if an earlier file was kept under the wrong one, forget the trades and add the files again."}
            </p>
          )}
          {doubtful.length > 0 && (
            <p className="mt-2 text-amber-300/90" data-part="doubtful">
              Check {doubtful.slice(0, 3).map((f) => `${f.symbol} on ${newYorkDay(f.at)}`).join(", ")}{doubtful.length > 3 && ` and ${count(doubtful.length - 3)} more`}: the file and
              the trades already here each have purchases, or sales, that the other lacks. If they are the same ones, as when a file was exported while an order was
              still being filled, they count twice: forget the trades and add files exported after that day that go back as far.
            </p>
          )}
          {file.timed && !file.zoneSaid && (
            <label className="mt-2 block">
              The times in this file are{" "}
              <select value={zone} onChange={(e) => onZone(e.target.value as Zone)} className="rounded border border-zinc-700 bg-zinc-900 px-1 py-0.5 text-zinc-200">
                {ZONES.map((z) => <option key={z.zone} value={z.zone}>{z.name}</option>)}
              </select>{" "}
              time
            </label>
          )}
          {!file.timed && (
            <p className="mt-2">The file gives days without times, so an alert from the same day counts even if it came after your trade.</p>
          )}
          {other && <OtherWay used={adding.joined} other={other} more={kept.length > 0} onTurn={onTurn} />}
        </>
      )}
      {left.length > 0 && <p className="mt-2">Left out: {left.join(", ")}.</p>}
      {!file.problem && (
        <>
          <p className="mt-2 text-zinc-500">The first rows as read. Check that bought and sold are right, and that shares and price are not the wrong way round:</p>
          <table className="mt-1 w-full max-w-md">
            <tbody>
              {real.slice(0, 5).map((f, i) => (
                <tr key={i} data-part="row">
                  <td className="pr-3">{moment(f.at, newYorkDay(real[real.length - 1].at).slice(0, 4))}</td>
                  <td className="pr-3 font-medium text-zinc-200">{f.symbol}</td>
                  <td className="pr-3">{f.side === "buy" ? "bought" : "sold"} {count(f.shares)}</td>
                  <td className="text-right font-mono">{price(f.price)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      <div className="mt-3 flex gap-2">
        {!file.problem && news && <Button size="sm" className="h-7 text-xs" onClick={onKeep}>Keep these trades</Button>}
        <Button size="sm" variant="outline" className="h-7 text-xs" onClick={onCancel}>{file.problem || !news ? "Close" : "Cancel"}</Button>
      </div>
    </div>
  );
}

function GroupRow({ g, name }: { g: Group; name?: string }) {
  return (
    <tr className="border-t border-zinc-800/50" data-part="group">
      <td className="py-1 pr-2 text-zinc-300">{name ?? g.name}</td>
      <td className="py-1 pr-2 text-right font-mono">{g.trades}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right font-mono">{g.closed ? `${g.won} of ${g.closed}` : "none closed"}</td>
      <td className={cn("py-1 pr-2 text-right font-mono", tone(g.pct))}>{g.pct === null ? "" : percent(g.pct)}</td>
      <td className={cn("py-1 text-right font-mono", tone(g.closed ? g.pnl : null))}>{g.closed ? money(g.pnl) : ""}</td>
    </tr>
  );
}

/** The kept trades against the alerts. `alerts` says how the reading of them went. */
export function Results({ fills, matches, alerts }: { fills: Fill[]; matches: Matches; alerts: "read" | "reading" | "failed" }) {
  const { trades, notOpened, aside } = pair(fills);
  const apart = accounts(fills).length;
  const s = summary(trades, matches);
  const groups = [s.all, ...(alerts === "reading" ? [] : [s.after, s.without].filter((g) => g.trades > 0)),
    ...(alerts === "read" && s.older.trades > 0 ? [s.older] : []), ...(alerts === "reading" ? [] : s.kinds)];
  const closed = trades.filter((t) => t.closed > 0);
  const noFees = closed.filter((t) => !t.feesKnown).length;
  const doubled = new Set(closed.filter(maySplit).map((t) => t.symbol));
  const timed = trades.filter((t) => t.at.length > 10).length;
  const year = trades.length ? newYorkDay(trades[trades.length - 1].at).slice(0, 4) : "";
  return (
    <div className="mt-3 space-y-3 text-xs text-zinc-400" data-part="results">
      {alerts === "failed" && <p className="text-amber-300/90" role="alert">The app&apos;s alerts could not be read just now. Trades matched before still show their alert.</p>}
      {alerts === "reading" && <p role="status">Reading the app&apos;s alerts. This can take a minute when the server was asleep.</p>}
      <table className="w-full max-w-2xl">
        <thead>
          <tr className="text-left text-zinc-500">
            <th className="pr-2 font-normal"></th>
            <th className="pr-2 text-right font-normal">Trades</th>
            <th className="pr-2 text-right font-normal">Made money</th>
            <th className="pr-2 text-right font-normal">Average</th>
            <th className="text-right font-normal">Result</th>
          </tr>
        </thead>
        <tbody>
          {groups.map((g) => <GroupRow key={g.name} g={g} name={s.kinds.includes(g) ? `Alert: ${g.name.replace(/_/g, " ")}` : undefined} />)}
        </tbody>
      </table>
      <p>
        {timed > 0 && "An alert counts when it came earlier the same New York day, for the same stock and direction: one from after the close, such as a V bottom of the day, does not count for the next day. "}
        {timed < trades.length && "Where your file gives only the day, an alert from any time of that day counts, also one after your trade. "}
        It does not show that the alert was your reason.
      </p>
      <p>
        Only setups of the kinds sent to Telegram count, also those that were held back. Daily scan signals, setup watches, CLSK moves, filings, halts and
        price levels are not matched, so &quot;none&quot; may still have followed one of those.
      </p>
      {groups.some((g) => g.closed > 0 && g.closed < FEW) && <p data-part="few">In a row with fewer than {FEW} closed trades, chance decides most of the average.</p>}
      {apart > 1 && (
        <p data-part="accounts">
          These are from {apart} accounts, and a sale closes only shares of its own. If two of them are one account, forget the trades and add the files again:
          first a file that holds several accounts, then the others one by one, saying for each which account it is from.
        </p>
      )}
      {noFees > 0 && <p data-part="fees">{noFees === closed.length ? "Results are before fees: your file lists none." : "Results are before fees for trades from a file that lists none."}</p>}
      {Object.keys(notOpened).length > 0 && (
        <p data-part="missing">
          Closed without the files showing them being opened, so not counted: {named(notOpened)}. They may be from before the file, from a transfer, from a
          dividend put back into shares, or sold short where the file does not say so: the purchase that covered them is then taken for a new trade.
        </p>
      )}
      {Object.keys(aside).length > 0 && (
        <p data-part="split">
          Held through a stock split, or through a change of price or shares that looks like one, so not counted: {named(aside)}. Sales after it are matched
          with purchases after it, though some may have been of these shares.
        </p>
      )}
      {doubled.size > 0 && (
        <p data-part="doubled">
          Check for a stock split: the price of {Array.from(doubled).sort().join(", ")} fell by a third or rose by half, or more, while held overnight. Counted
          as it stands.
        </p>
      )}
      <div className="max-h-96 overflow-auto rounded border border-zinc-800">
        <table className="w-full min-w-[40rem]">
          <thead className="sticky top-0 bg-zinc-900 text-left text-zinc-500">
            <tr>
              <th className="px-2 py-1 font-normal">Opened</th><th className="px-2 py-1 font-normal">Stock</th><th className="px-2 py-1 text-right font-normal">Result</th>
              <th className="px-2 py-1 text-right font-normal">Shares</th><th className="px-2 py-1 text-right font-normal">In</th>
              <th className="px-2 py-1 text-right font-normal">Out</th><th className="px-2 py-1 font-normal">Alert</th>
            </tr>
          </thead>
          <tbody>
            {trades.slice(-SHOWN).reverse().map((t) => {
              const m = matches[t.key];
              const rest = t.shares - t.closed > 1e-6 ? `${count(t.shares - t.closed)} ${t.aside ? "through a split" : "left"}` : "";
              return (
                <tr key={t.key} className="border-t border-zinc-800/50" data-part="trade">
                  <td className="whitespace-nowrap px-2 py-1">{moment(t.at, year)}</td>
                  <td className="px-2 py-1 font-medium text-zinc-200">{t.symbol}{t.direction === "down" ? " short" : ""}</td>
                  <td className={cn("whitespace-nowrap px-2 py-1 text-right font-mono", tone(t.pct))}>{t.pct === null ? "" : `${money(t.pnl)} (${percent(t.pct)})`}</td>
                  <td className="px-2 py-1 text-right font-mono">{count(t.shares)}</td>
                  <td className="px-2 py-1 text-right font-mono">{price(t.entry)}</td>
                  <td className="px-2 py-1 text-right font-mono">{t.exit === null ? (t.aside ? "not followed: split" : "open") : `${price(t.exit)}${rest && ` (${rest})`}`}</td>
                  <td className="px-2 py-1">
                    {m ? `${m.kind.replace(/_/g, " ")} at ${price(m.price)}${t.at.length === 10 ? ", same day" : `, ${count(Math.round((Date.parse(t.at) / 1000 - m.at) / 60))} min before`}`
                      : m === null ? "none" : alerts === "reading" ? "" : "not known"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {trades.length > SHOWN && <p>The last {SHOWN} of {count(trades.length)} trades are listed; the figures above count all of them.</p>}
    </div>
  );
}

export function MyTradesCard() {
  const [kept, setKept] = useState<Kept>({ fills: [], matches: {} });
  const [chosen, setChosen] = useState<{ name: string; text: string } | null>(null);
  const [zone, setZone] = useState<Zone>("America/New_York");
  const [turned, setTurned] = useState(false); // each day's rows the other way round
  const [from, setFrom] = useState<string | null>(null); // the account that the user says the file is from
  const [note, setNote] = useState("");
  const [sure, setSure] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  useEffect(() => {
    setKept(load());
    const again = (e: StorageEvent) => { if (e.key === KEPT || e.key === null) setKept(load()); }; // another tab kept or forgot some
    window.addEventListener("storage", again);
    return () => window.removeEventListener("storage", again);
  }, []);

  const any = kept.fills.length > 0;
  const { data, isError } = useAlertTimes(any);
  const file = useMemo(() => (chosen ? readBrokerFile(chosen.text, zone) : null), [chosen, zone]);
  const read = useMemo(() => (file ? fit(kept.fills, file, from, turned) : null), [kept.fills, file, from, turned]);
  const matches = useMemo(() => rematch(kept.fills, kept.matches, data?.alerts), [kept, data]);
  // The server forgets its alerts after a while: what was matched is kept with the trades, as another tab may have left them.
  useEffect(() => {
    const now = load();
    if (data && now.fills.length > 0) keep({ fills: now.fills, matches: rematch(now.fills, now.matches, data.alerts) });
  }, [data]);

  async function choose(f: File | undefined) {
    setNote("");
    if (!f) return;
    if (f.size > LARGEST) return setNote("That file is larger than 10 MB. Export a shorter period.");
    try {
      const text = await f.text();
      setTurned(false);
      setFrom(null);
      setChosen({ name: f.name, text });
    } catch {
      setNote("The file could not be opened.");
    }
  }

  function keepThese() {
    if (!read) return;
    const { joined } = read.adding;
    const next = { fills: joined, matches: rematch(joined, kept.matches, data?.alerts) };
    const saved = keep(next);
    setKept(next);
    setChosen(null);
    setNote(saved ? "" : "This browser would not keep them, so they go when the page is closed.");
  }

  return (
    <section className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4" data-part="my-trades">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-medium text-zinc-200">Your real trades, against the app&apos;s alerts</h2>
        <div className="flex gap-2">
          <input
            ref={picker} type="file" accept=".csv,.txt,text/csv,text/plain" className="hidden" aria-label="Your broker's file"
            onChange={(e) => { choose(e.target.files?.[0]); e.target.value = ""; }}
          />
          <Button variant="outline" size="sm" className="gap-1 text-xs" onClick={() => picker.current?.click()}>
            <FileUp className="h-3.5 w-3.5" />
            {any ? "Add another file" : "Choose your broker's file"}
          </Button>
          {any && (
            <Button
              variant="outline" size="sm" className="text-xs"
              onClick={() => {
                if (!sure) return setSure(true);
                keep({ fills: [], matches: {} });
                setKept({ fills: [], matches: {} });
                setSure(false);
                setNote("");
              }}
            >
              {sure ? "Yes, forget them all" : "Forget my trades"}
            </Button>
          )}
        </div>
      </div>
      <p className="mt-1 text-xs text-zinc-500">
        Export your history or filled orders from your broker as CSV and choose the file here. It is read in this browser and kept only here:
        nothing in it is sent to the app&apos;s server. US stocks only.
      </p>
      {note && <p role="status" className="mt-2 text-xs text-amber-300/90">{note}</p>}
      {chosen && file && read && (
        <Preview
          name={chosen.name} file={file} kept={kept.fills} adding={read.adding} other={read.other} zone={zone} onZone={setZone} onTurn={() => setTurned(!turned)}
          onAccount={setFrom} onKeep={keepThese} onCancel={() => setChosen(null)}
        />
      )}
      {any && <Results fills={kept.fills} matches={matches} alerts={data ? "read" : isError ? "failed" : "reading"} />}
    </section>
  );
}
