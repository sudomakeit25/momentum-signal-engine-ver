"use client";

import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { money, stockPrice, TICK, TIP } from "@/components/market/payoff-chart";
import { outcome, result, type Leg } from "@/lib/condor";

/** For trades drawn over one another, in this order: told apart on this ground also by the color blind. */
export const COLORS = ["#338ced", "#e76624", "#00a888"];

export interface Trade { name: string; color: string; legs: Leg[]; credit: number }

/** What each of these trades has made at expiration, for every price of the stock between `from` and `to`. */
export function OutcomeLines({ trades, price, from, to }: { trades: Trade[]; price: number; from: number; to: number }) {
  const corners = trades.flatMap((t) => [...t.legs.map((l) => l.strike), ...outcome(t.legs, t.credit).even]);
  const even = Array.from({ length: 61 }, (_, i) => from + ((to - from) * i) / 60);
  const prices = Array.from(new Set([...even, ...corners, price])).filter((at) => at >= from && at <= to).sort((a, b) => a - b);
  const data = prices.map((at) => ({ at, ...Object.fromEntries(trades.map((t, i) => [`trade${i}`, result(t.legs, t.credit, at)])) }));
  return (
    <div>
      <ul className="mb-1 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-zinc-400">
        {trades.map((t) => (
          <li key={t.name} className="flex items-center gap-1.5" data-part="legend">
            <span className="h-0.5 w-4 rounded" style={{ backgroundColor: t.color }} />
            {t.name}
          </li>
        ))}
      </ul>
      <ResponsiveContainer width="100%" height={240}>
        <LineChart data={data} margin={{ top: 20, right: 16, bottom: 0, left: 0 }}>
          <CartesianGrid stroke="#27272a" vertical={false} />
          <XAxis
            type="number"
            dataKey="at"
            domain={[from, to]}
            ticks={Array.from(new Set(trades[0].legs.map((l) => l.strike)))}
            tickFormatter={stockPrice}
            tick={TICK}
            tickLine={false}
            axisLine={{ stroke: "#3f3f46" }}
            minTickGap={8}
          />
          <YAxis width={60} tickFormatter={money} tick={TICK} tickLine={false} axisLine={false} />
          <Tooltip {...TIP} formatter={(v, name) => [money(Math.round(Number(v))), name]} />
          <ReferenceLine y={0} stroke="#71717a" />
          <ReferenceLine x={price} stroke="#71717a" strokeDasharray="4 4" label={{ value: "price now", position: "top", fill: "#a1a1aa", fontSize: 11 }} />
          {trades.map((t, i) => (
            <Line key={t.name} type="linear" dataKey={`trade${i}`} name={t.name} stroke={t.color} strokeWidth={2} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
