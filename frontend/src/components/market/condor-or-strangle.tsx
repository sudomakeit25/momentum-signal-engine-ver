"use client";

import { COLORS, OutcomeLines } from "@/components/market/outcome-lines";
import { chanceOf, money, stockPrice } from "@/components/market/payoff-chart";
import type { OptionsStrategy } from "@/hooks/use-trading";
import { compare, JUMP, type Sold } from "@/lib/condor";
import { cn } from "@/lib/utils";

const CENTS = { minimumFractionDigits: 2, maximumFractionDigits: 2 };
const whole = (v: number) => money(Math.round(v));
const tone = (v: number) => (Math.round(v) === 0 ? "text-zinc-300" : v > 0 ? "text-emerald-400" : "text-red-400");

/** A condor that the page suggests, beside the strangle that it is without the two options bought for protection. `fund`: on a broad index. */
export function CondorOrStrangle({ condor, fund, onFund }: { condor: OptionsStrategy; fund: boolean; onFund: (on: boolean) => void }) {
  const { moves, ...both } = compare(condor, fund ? 15 : 20);
  const sold = [both.condor, both.strangle];
  const [put, call] = both.strangle.legs.map((l) => stockPrice(l.strike));
  const price = condor.stock_price;
  const large = moves[moves.length - 1];
  const rows: [string, (s: Sold) => React.ReactNode][] = [
    ["Premium you receive", (s) => whole(s.credit * 100)],
    [fund ? "Money it ties up, as an index fund" : "Money it ties up", (s) => whole(s.money)],
    [`The same after a sudden ${JUMP}% move`, (s) => whole(s.jumped)],
    ["Most you can lose", (s) => (s.least === null ? "No limit" : s.least >= 0 ? <>nothing,<span className="block">before fees</span></> : whole(s.least))],
    ["Breaks even at", (s) => s.even.map((at) => <span key={at} className="block">{stockPrice(at)}</span>)],
    ["Estimated chance of a profit", (s) => chanceOf(s.chance)],
  ];
  return (
    <section className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4" data-part="strangle">
      <div>
        <h3 className="text-sm font-bold text-cyan-400">Compared with a strangle</h3>
        <p className="text-xs text-zinc-500">
          A strangle is this condor without the two options you buy for protection: you only sell the {put} put and the {call} call.
        </p>
      </div>
      <table className="w-full max-w-2xl text-xs text-zinc-400">
        <thead>
          <tr className="text-right text-zinc-500">
            <th className="font-normal"></th>
            <th className="whitespace-nowrap py-1 pl-2 font-normal">Iron condor</th>
            <th className="py-1 pl-2 font-normal">Strangle</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([name, show]) => (
            <tr key={name} className="border-t border-zinc-800/50 align-top" data-part="figure">
              <td className="py-1 pr-2">{name}</td>
              {sold.map((s, i) => <td key={i} className="whitespace-nowrap py-1 pl-2 text-right font-mono text-zinc-200">{show(s)}</td>)}
            </tr>
          ))}
          <tr className="border-t border-zinc-800"><td colSpan={3} className="pb-1 pt-3 text-zinc-500">If the stock ends at expiration</td></tr>
          {moves.map((by, m) => (
            <tr key={by} className="border-t border-zinc-800/50" data-part="end">
              <td className="py-1 pr-2">{Math.abs(by)}% {by < 0 ? "lower" : "higher"} <span className="text-zinc-500">(${(price * (1 + by / 100)).toLocaleString("en-US", CENTS)})</span></td>
              {sold.map((s, i) => (
                <td key={i} className={cn("py-1 pl-2 text-right font-mono", tone(s.ends[m]))}>
                  {whole(s.ends[m])}
                  {s.money > 0 && <span className="block text-[10px] text-zinc-500">{Math.round((100 * s.ends[m]) / s.money)}%</span>}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-xs text-zinc-500">
        The small percentages are of the money tied up. A strangle usually ties up more, so a smaller percentage can still be more dollars.
        {large > 20 && large < 95 && ` ${large}% is about twice what a stock with this volatility usually moves in ${condor.days} ${condor.days === 1 ? "day" : "days"}.`}
      </p>
      <OutcomeLines
        trades={[{ name: "Iron condor", color: COLORS[0], ...both.condor }, { name: "Strangle", color: COLORS[1], ...both.strangle }]}
        price={price}
        from={price * (1 - large / 100)}
        to={price * (1 + large / 100)}
      />
      <label className="flex items-start gap-2 text-xs text-zinc-400">
        <input type="checkbox" checked={fund} onChange={(e) => onFund(e.target.checked)} className="mt-0.5" />
        It is a fund on a broad index, such as SPY, and not one that multiplies it, such as TQQQ: the exchanges then ask for 15% of its price instead of 20%.
      </label>
      <p className="text-xs text-zinc-500">
        Money tied up is the least that the exchanges ask of a margin account, besides the premium you receive. For a fund that multiplies an
        index or a stock they ask two or three times as large a part of its price, so more than is shown here. The account itself must hold at least $2,000,
        and brokers want well more than that before they let you sell a strangle. They may ask for more on volatile stocks too. A condor never needs more
        than it can lose. What a strangle needs is worked out anew every day: it grows when the stock moves against you, and the broker can then call for
        more money. On a stock or a fund, a sold option that ends in the money makes you buy or deliver 100 shares.
      </p>
    </section>
  );
}
