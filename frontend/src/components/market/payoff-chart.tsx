"use client";

import { Area, AreaChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export const money = (v: number) => `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("en-US", { maximumFractionDigits: 2 })}`;
/** A price of the stock or a strike: $645, $4.50, $0.625. */
export const stockPrice = (v: number) => `$${v.toLocaleString("en-US", { minimumFractionDigits: Number.isInteger(v) ? 0 : 2, maximumFractionDigits: 4 })}`;
/** An estimated chance is never certain. The words stay on one line. */
export const chanceOf = (v: number) => (v >= 0.995 ? "over\u00a099%" : v > 0 && v < 0.005 ? "under\u00a01%" : `${Math.round(100 * v)}%`);
export const TICK = { fill: "#a1a1aa", fontSize: 11 };
export const TIP = {
  cursor: { stroke: "#71717a", strokeWidth: 1 },
  contentStyle: { backgroundColor: "#18181b", border: "1px solid #3f3f46", borderRadius: 6, fontSize: 12 },
  labelStyle: { color: "#a1a1aa" },
  itemStyle: { color: "#e4e4e7" },
  labelFormatter: (at: unknown) => `Stock at ${money(Number(at))}`,
};

/** What a strategy has made at expiration, for each price the stock may have then. */
export function PayoffChart({ points, price, strikes }: { points: { price: number; pnl: number }[]; price: number; strikes: number[] }) {
  if (points.length === 0) return null;
  const sides = points.map((p) => ({ ...p, profit: p.pnl >= 0 ? p.pnl : null, loss: p.pnl <= 0 ? p.pnl : null }));
  const ends = [points[0].price, points[points.length - 1].price];
  return (
    <ResponsiveContainer width="100%" height={240}>
      <AreaChart data={sides} margin={{ top: 20, right: 16, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="#27272a" vertical={false} />
        <XAxis
          type="number"
          dataKey="price"
          domain={ends}
          ticks={Array.from(new Set([ends[0], ...strikes, ends[1]])).sort((a, b) => a - b)}
          tickFormatter={money}
          tick={TICK}
          tickLine={false}
          axisLine={{ stroke: "#3f3f46" }}
          minTickGap={8}
        />
        <YAxis width={60} tickFormatter={money} tick={TICK} tickLine={false} axisLine={false} />
        <Tooltip {...TIP} formatter={(v, side) => [money(Number(v)), side]} />
        <ReferenceLine y={0} stroke="#71717a" />
        <ReferenceLine x={price} stroke="#71717a" strokeDasharray="4 4" label={{ value: "price now", position: "top", fill: "#a1a1aa", fontSize: 11 }} />
        <Area type="linear" dataKey="profit" stroke="#34d399" strokeWidth={2} fill="#34d399" fillOpacity={0.15} baseValue={0} isAnimationActive={false} />
        <Area type="linear" dataKey="loss" stroke="#f87171" strokeWidth={2} fill="#f87171" fillOpacity={0.15} baseValue={0} isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
  );
}
