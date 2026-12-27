"use client";

import { COLORS, OutcomeLines, type Trade } from "@/components/market/outcome-lines";
import { chanceOf, money, stockPrice } from "@/components/market/payoff-chart";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { isTyped, LATEST, NOTHING_TYPED, plan, type Plan, type Price, type Strikes, type Typed, type Way } from "@/lib/condor";

/** A condor on QQQ, sold at $680.84 with 45 days to go, after the fund has risen for 25 days. */
export const EXAMPLE: Typed = {
  ...NOTHING_TYPED, price: "708", days: "20", volatility: "24", putBuy: "580", putSell: "645", callSell: "715", callBuy: "785", credit: "17.27",
};

const whole = (v: number) => money(Math.round(v));
const cash = (v: number) => (Math.round(v) === 0 ? "nothing" : `you ${v > 0 ? "receive" : "pay"} ${whole(Math.abs(v))}`);

/** A box for a number; in grey, what counts while it is empty. */
function Box({ label, value, instead, wrong, onType }: { label: string; value: string; instead?: string; wrong?: string | false; onType: (v: string) => void }) {
  return (
    <div className="space-y-1">
      <Label className="text-xs text-zinc-400">{label}</Label>
      <Input
        type="number" step="any" value={value} placeholder={instead} aria-label={label}
        className="h-8 bg-zinc-900 text-zinc-100 placeholder:text-zinc-500"
        onChange={(e) => onType(e.target.value)}
      />
      {wrong && <p role="alert" className="text-xs text-amber-300/90">{wrong}</p>}
    </div>
  );
}

/** One way of handling the condor: what it is, what can be chosen for it, and what comes of it. */
function Choice({ name, does, figures, waits, children }: {
  name: string; does: React.ReactNode; figures: [string, string][]; waits?: boolean; children?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-3 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3" data-part="way">
      <div>
        <h3 className="text-sm font-bold text-cyan-400">{name}</h3>
        <p className="mt-1 text-xs text-zinc-500">{does}</p>
      </div>
      {children}
      {waits && <p className="mt-auto text-xs text-zinc-500">Worked out as soon as the price above fits.</p>}
      {figures.length > 0 && (
        <dl className="mt-auto space-y-1 border-t border-zinc-800 pt-2 text-xs text-zinc-400">
          {figures.map(([what, value]) => (
            <div key={what} className="flex justify-between gap-3">
              <dt>{what}</dt>
              <dd className="text-right font-mono text-zinc-200">{value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function figuresOf(w: Way | null): [string, string][] {
  if (!w) return [];
  const safe = w.least !== null && w.least >= 0;
  return [
    ["Now", cash(w.now)],
    ["Most you can make", w.most === null ? "No limit" : whole(w.most)],
    ["Most you can lose", w.least === null ? "No limit" : safe ? "nothing, at these prices and before fees" : whole(w.least)],
    ["Breaks even at", w.even.map(stockPrice).join(", ") || (safe ? "any price" : "no price")],
    ["Estimated chance of a profit", chanceOf(w.chance)],
  ];
}

/** Where the stock stands between the two sold strikes. */
function Place({ p }: { p: Plan }) {
  if (!p.nearer && p.gap === 0) return <>The stock stands at the strike of both sold options, where the condor makes the most.</>;
  if (!p.nearer) return <>The stock stands in the middle between the two sold strikes, so neither side is under pressure.</>;
  const up = p.nearer === "calls", option = `sold ${up ? "call" : "put"} (${stockPrice(p.strike)})`, off = `${Math.abs(p.gap).toFixed(1)}%`;
  if (off === "0.0%") return <>The stock stands at the {option}, the nearer of the two.</>;
  if (p.gap > 0) return <>The stock is {off} {up ? "below" : "above"} the {option}, the nearer of the two.</>;
  return (
    <>
      The stock is {off} {up ? "above" : "below"} the {option}. On a stock or a fund, the buyer of that option can exercise it any day: you would then have
      to {up ? "deliver" : "buy"} 100 shares at {stockPrice(p.strike)}.
    </>
  );
}

/** What holding, moving a side, rolling or closing does to a condor that was sold. The stock's price, the days and the volatility
 * have their boxes above, on the page; `fits`: they can be worked with. */
export function DefendCondor({ typed, fits, onType }: { typed: Typed; fits: boolean; onType: (t: Typed) => void }) {
  const p = fits ? plan(typed) : null;
  const there = isTyped(typed), all = there.condor && there.today;
  const strike = (name: keyof Strikes, label: string) => (
    <Box label={label} value={typed[name]} onType={(v) => onType({ ...typed, [name]: v, estimate: "" })} /> // the page's own premium was for the strikes before
  );
  const box = (name: "credit" | "puts" | "calls" | "later", label: string, instead?: string, wrong?: string | false) => (
    <Box label={label} value={typed[name]} instead={instead} wrong={wrong} onType={(v) => onType({ ...typed, [name]: v })} />
  );
  const priceBox = (label: string, at: Price) => (
    <Box
      label={label} value={at.typed} instead={at.estimate.toFixed(2)}
      wrong={!at.fits && `Use a price from $0 to $${at.most.toFixed(2)} a share: a spread is never worth more than the distance between its strikes.`}
      onType={(v) => onType({ ...typed, prices: { ...typed.prices, [at.key]: v } })}
    />
  );
  return (
    <div className="space-y-4">
      <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4" data-part="condor">
        <h2 className="text-sm font-bold text-cyan-400">The condor you sold</h2>
        <div className="grid max-w-3xl grid-cols-2 gap-3 sm:grid-cols-5">
          {strike("putBuy", "Bought put")}
          {strike("putSell", "Sold put")}
          {strike("callSell", "Sold call")}
          {strike("callBuy", "Bought call")}
          {box("credit", "Premium, a share", typed.estimate || undefined)}
        </div>
        {!all && (
          <p className="text-xs text-zinc-500">
            {!there.condor && (
              <>
                Type its four strikes and the premium you received for it. If you have changed it since, type all that you received less all that you
                paid.{" "}
              </>
            )}
            {!there.today && <>Above, type the stock&apos;s price now, the days that are left and the volatility.</>}
          </p>
        )}
        {typed.credit.trim() === "" && typed.estimate !== "" && (
          <p className="text-xs text-amber-300/90">
            The premium in grey is this page&apos;s estimate for the day it suggested this condor. If you have sold it, type what you received then, not what it
            costs now.
          </p>
        )}
        {p && typeof p === "object" && p.remark && <p className="text-xs text-amber-300/90">{p.remark}</p>}
        {typeof p === "string" && <p role="alert" className="text-sm text-amber-300/90">{p}</p>}
        <div className="flex gap-2">
          {!all && <Button size="sm" variant="outline" className="h-7 px-2 text-[11px]" onClick={() => onType(EXAMPLE)}>Show an example</Button>}
          {typed !== NOTHING_TYPED && <Button size="sm" variant="outline" className="h-7 px-2 text-[11px]" onClick={() => onType(NOTHING_TYPED)}>Clear</Button>}
        </div>
      </div>
      {p && typeof p === "object" && <Ways p={p} typed={typed} box={box} priceBox={priceBox} />}
    </div>
  );
}

function Ways({ p, typed, box, priceBox }: {
  p: Plan; typed: Typed; priceBox: (label: string, at: Price) => React.ReactNode;
  box: (name: "puts" | "calls" | "later", label: string, instead?: string, wrong?: string | false) => React.ReactNode;
}) {
  const { move, roll, close } = p;
  const [price, days] = [Number(typed.price), p.hold.days];
  const up = move?.side === "puts";
  const past = !!move?.brings && (up ? price < move.sold : price > move.sold);
  const trades: Trade[] = [
    { name: "Hold", color: COLORS[0], ...p.hold },
    ...(move?.way ? [{ name: `Move the ${move.side} to ${stockPrice(move.sold)}`, color: COLORS[1], ...move.way }] : []),
    ...(roll.way ? [{ name: `Roll to ${roll.days} days`, color: COLORS[2], ...roll.way }] : []),
  ];
  const seen = [price, ...trades.flatMap((t) => t.legs.map((l) => l.strike))];
  const [low, high] = [Math.min(...seen), Math.max(...seen)];
  const pad = (high - low) / 10;
  return (
    <>
      <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 text-xs text-zinc-400" data-part="now">
        <p className="text-sm text-zinc-200"><Place p={p} /></p>
        <div className="grid max-w-md grid-cols-2 gap-3">
          {priceBox("To buy back both puts, a share", p.puts)}
          {priceBox("To buy back both calls, a share", p.calls)}
        </div>
        <p className="text-amber-300/90">
          From here down, numbers in grey are suggestions and estimates for a stock at {stockPrice(price)}, {days.toLocaleString("en-US")} {days === 1 ? "day" : "days"} and a
          volatility of {typed.volatility}%, not quotes. Type your broker&apos;s prices over them, always the sold option&apos;s price less the bought
          one&apos;s: then only the chance of a profit is still an estimate. A price you type counts until you change the stock&apos;s price, the days or its
          strikes.
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Choice
          name="Hold"
          does={
            <>
              Do nothing until expiration. If a stock or a fund then ends between a sold strike and the bought one next to it, you have to buy or deliver 100
              shares, and the bought option no longer protects you. Closing before that day avoids it.
            </>
          }
          figures={figuresOf(p.hold)}
        />
        {move ? (
          <Choice
            name={`Move the ${move.side} ${up ? "up" : "down"}`}
            does={`Buy back the ${move.side} and sell the same spread nearer to the stock, with the same expiration.`}
            figures={figuresOf(move.way)}
            waits={!!move.brings && !move.way}
          >
            {box(move.side, "New sold strike", move.suggested === null ? undefined : String(move.suggested),
              !move.brings && `Use a strike ${up ? "above" : "below"} ${stockPrice(move.from)} and ${up ? "up" : "down"} to ${stockPrice(move.limit)}.`)}
            {past && (
              <p className="text-xs text-amber-300/90">
                The stock is past this strike already: on a stock or a fund, the buyer of the option you sell can exercise it any day.
              </p>
            )}
            {move.brings && priceBox(`The ${move.sold}/${move.bought} ${move.side} together bring, a share`, move.brings)}
          </Choice>
        ) : (
          <Choice name="Move a side" does={p.nearer ? "The two sold strikes are the same already, so there is no side left to move." : "Neither side is under pressure now."} figures={[]} />
        )}
        <Choice name="Roll to a later expiration" does="Buy back all four options and sell the same strikes with more time." figures={figuresOf(roll.way)} waits={!!roll.brings && !roll.way}>
          {box("later", "Days to the new expiration", String(roll.suggested), !roll.brings && `Use whole days, more than ${p.hold.days.toLocaleString("en-US")} and up to ${LATEST.toLocaleString("en-US")}.`)}
          {roll.brings && priceBox("The later condor brings, a share", roll.brings)}
        </Choice>
        <Choice
          name="Close now" does="Buy back all four options. The trade is over." waits={!close}
          figures={close ? [["Now", cash(close.now)], ["Result", whole(close.result)]] : []}
        />
      </div>

      <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4">
        <h3 className="text-xs font-medium text-zinc-400">Result by the stock&apos;s price at expiration{roll.way && ", for the roll at its later one"}</h3>
        <OutcomeLines trades={trades} price={price} from={Math.max(low - pad, 0)} to={high + pad} />
        <p className="text-xs text-zinc-500">
          All results are for one contract (100 shares) and count the trade from its start. With fair prices all four ways make the same on average, what closing
          now makes: they differ in how often you win and in how much you can lose. Fees and the gap between the prices to buy and to sell at come on top, for
          four options when you move a side or close, and for eight when you roll.
        </p>
      </div>
    </>
  );
}
