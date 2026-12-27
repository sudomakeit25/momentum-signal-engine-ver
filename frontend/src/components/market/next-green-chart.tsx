"use client";

import { CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { NextGreenStock } from "@/hooks/use-next-green";
import { COLOR, NAME, UPS, chance, chartDays, dayName } from "@/lib/next-green";
import { shortDate } from "@/lib/vix";

/** The chance that such a day has come, by session: a line for each kind, with a dot where it becomes more likely than not. */
export function NextGreenChart({ stock, sessions }: { stock: NextGreenStock; sessions: string[] }) {
  const days = chartDays(stock, sessions);
  return (
    <>
      <p className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-400" data-part="legend">
        {UPS.map((kind) => (
          <span key={kind} className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4" style={{ backgroundColor: COLOR[kind] }} />
            {NAME[kind]}
          </span>
        ))}
      </p>
      <ResponsiveContainer width="100%" height={240}>
        <LineChart data={days} margin={{ top: 12, right: 12, bottom: 0, left: 0 }}>
          <CartesianGrid stroke="#27272a" vertical={false} />
          <XAxis
            dataKey="day"
            tickFormatter={(day: string) => shortDate(day)}
            tick={{ fill: "#a1a1aa", fontSize: 11 }}
            tickLine={false}
            axisLine={{ stroke: "#3f3f46" }}
            interval="preserveStartEnd"
            minTickGap={24}
          />
          <YAxis
            domain={[0, 100]}
            ticks={[0, 25, 50, 75, 100]}
            width={44}
            tickFormatter={(v: number) => `${v}%`}
            tick={{ fill: "#a1a1aa", fontSize: 11 }}
            tickLine={false}
            axisLine={false}
          />
          <ReferenceLine y={50} stroke="#71717a" strokeDasharray="4 4" />
          <Tooltip
            cursor={{ stroke: "#71717a", strokeWidth: 1 }}
            contentStyle={{ backgroundColor: "#18181b", border: "1px solid #3f3f46", borderRadius: 6, fontSize: 12 }}
            labelStyle={{ color: "#a1a1aa" }}
            itemStyle={{ color: "#e4e4e7" }}
            labelFormatter={(day) => `by ${dayName(day)}`}
            formatter={(v) => chance(Number(v) / 100)}
          />
          {UPS.map((kind) => (
            <Line
              key={kind}
              type="linear"
              dataKey={kind}
              name={NAME[kind]}
              stroke={COLOR[kind]}
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 4 }}
              isAnimationActive={false}
            />
          ))}
          {UPS.map((kind) => {
            const day = days[(stock.chances[kind].likely ?? 0) - 1];
            return day && <ReferenceDot key={kind} x={day.day} y={day[kind]} r={4} fill={COLOR[kind]} stroke="#18181b" strokeWidth={2} />;
          })}
        </LineChart>
      </ResponsiveContainer>
      <details className="mt-2 text-xs text-zinc-400">
        <summary className="cursor-pointer text-zinc-500">As a table</summary>
        <table className="mt-2 w-full max-w-md">
          <thead>
            <tr className="text-left text-zinc-500">
              <th className="font-normal">Come by</th>
              {UPS.map((kind) => (
                <th key={kind} className="text-right font-normal">
                  {NAME[kind]}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {days.map((d) => (
              <tr key={d.day} className="border-t border-zinc-800/50" data-part="come-by">
                <td className="py-1">{dayName(d.day)}</td>
                {UPS.map((kind) => (
                  <td key={kind} className="py-1 text-right">
                    {chance(d[kind] / 100)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  );
}
