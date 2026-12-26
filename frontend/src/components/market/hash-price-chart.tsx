"use client";

import { CartesianGrid, Line, LineChart, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { dayName, monthStarts, usd } from "@/lib/mining";

const LINE = "#0891b2"; // the app's cyan, one step darker: the accent itself glares as a line on this ground

/** A year of the hash price, a point a day. */
export function HashPriceChart({ series }: { series: { day: string; usd: number }[] }) {
  const last = series[series.length - 1];
  return (
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={series} margin={{ top: 12, right: 12, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="#27272a" vertical={false} />
        <XAxis
          dataKey="day"
          ticks={monthStarts(series).map((p) => p.day)}
          tickFormatter={(day: string) => dayName(day).split(" ")[0]}
          tick={{ fill: "#a1a1aa", fontSize: 11 }}
          tickLine={false}
          axisLine={{ stroke: "#3f3f46" }}
          minTickGap={12}
        />
        <YAxis
          domain={["auto", "auto"]}
          width={44}
          tickFormatter={(v: number) => usd(v, 0)}
          tick={{ fill: "#a1a1aa", fontSize: 11 }}
          tickLine={false}
          axisLine={false}
        />
        <Tooltip
          cursor={{ stroke: "#71717a", strokeWidth: 1 }}
          contentStyle={{ backgroundColor: "#18181b", border: "1px solid #3f3f46", borderRadius: 6, fontSize: 12 }}
          labelStyle={{ color: "#a1a1aa" }}
          itemStyle={{ color: "#e4e4e7" }}
          labelFormatter={(day) => dayName(String(day))}
          formatter={(v) => [usd(Number(v)), "a PH/s earns a day"]}
        />
        <Line type="linear" dataKey="usd" stroke={LINE} strokeWidth={2} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
        {last && <ReferenceDot x={last.day} y={last.usd} r={4} fill={LINE} stroke="#18181b" strokeWidth={2} />}
      </LineChart>
    </ResponsiveContainer>
  );
}
