"use client";

import { useState } from "react";
import { Pickaxe } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { HashPriceChart } from "@/components/market/hash-price-chart";
import { Skeleton } from "@/components/ui/skeleton";
import { useMiningEarnings } from "@/hooks/use-mining-earnings";
import type { MiningEarnings } from "@/hooks/use-mining-earnings";
import { MOST, dayName, earns, fleetDay, monthStarts, newYork, pct, points, refused, typed, usd } from "@/lib/mining";

function Tile({ label, value, children }: { label: string; value: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3" data-part="tile">
      <p className="text-xs text-zinc-500">{label}</p>
      <p className="mt-0.5 text-xl font-bold text-zinc-100">{value}</p>
      <p className="mt-1 text-xs text-zinc-400">{children}</p>
    </div>
  );
}

interface BoxProps {
  label: string;
  value: string;
  onChange: (v: string) => void;
  most: number;
  hint?: string;
}

/** A text box, not a number box: those drop a comma, and "38,3" becomes 383. */
function Box({ label, value, onChange, most, hint }: BoxProps) {
  const wrong = refused(value, most);
  return (
    <label className="block text-xs text-zinc-400">
      {label}
      <input
        type="text"
        inputMode="decimal"
        autoComplete="off"
        value={value}
        placeholder={hint}
        aria-invalid={wrong !== null}
        onChange={(e) => onChange(e.target.value)}
        className="mt-1 block w-full rounded border border-zinc-700 bg-zinc-900 px-2 py-1.5 text-sm text-zinc-200"
      />
      {wrong && <span className="mt-1 block text-amber-300/90">{wrong}</span>}
    </label>
  );
}

function Fleet({ hashPrice, fleet }: { hashPrice: NonNullable<MiningEarnings["hash_price"]>; fleet: MiningEarnings["fleet"] }) {
  const [eh, setEh] = useState(String(fleet?.hashrate_eh ?? ""));
  const [joules, setJoules] = useState(String(fleet?.joules_per_th ?? ""));
  const [perKwh, setPerKwh] = useState("");
  const size = typed(eh, MOST.eh);
  const day =
    size === null ? null : fleetDay(hashPrice.usd, hashPrice.coins, size, typed(joules, MOST.joules), typed(perKwh, MOST.perKwh));
  return (
    <section className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-3" data-part="fleet">
      <h2 className="text-sm font-medium text-zinc-300">What a fleet earns a day</h2>
      {fleet && (
        <p className="mt-1 text-xs text-zinc-500">
          Starts from {fleet.company}&apos;s average fleet and its machines&apos; best efficiency in {fleet.as_of} (
          <a href={fleet.source} target="_blank" rel="noopener noreferrer" className="text-cyan-400 hover:underline">
            its own report
          </a>
          ). Change them for a newer report or another miner. The report gives no power price.
        </p>
      )}
      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        <Box label="Fleet, EH/s" value={eh} onChange={setEh} most={MOST.eh} />
        <Box label="Efficiency, joules per TH" value={joules} onChange={setJoules} most={MOST.joules} />
        <Box label="Power price, $ per kWh" value={perKwh} onChange={setPerKwh} most={MOST.perKwh} hint="for example 0.05" />
      </div>
      {day === null ? (
        <p className="mt-3 text-xs text-zinc-500">Enter the fleet&apos;s size.</p>
      ) : (
        <ul className="mt-3 space-y-1 text-sm text-zinc-300" data-part="fleet-day">
          <li>
            {size} EH/s earns {day.coins.toFixed(1)} bitcoin a day, {usd(day.revenue, 0)}.
          </li>
          {day.breakEven !== null && <li>Power eats all of it at {usd(day.breakEven, 3)} per kWh.</li>}
          {day.power !== null && day.margin !== null && (
            <li>
              Power costs {usd(day.power, 0)} a day, which leaves {usd(day.margin, 0)} before every other cost.
            </li>
          )}
        </ul>
      )}
    </section>
  );
}

export default function MiningPage() {
  const queryClient = useQueryClient();
  const { data, isLoading, isError } = useMiningEarnings();
  const hp = data?.hash_price;
  const d = data?.difficulty;
  const series = points(data?.series);
  const whole = data?.ok === true && hp && d;
  const span = series.length >= 350 ? "the last year" : series.length === 1 ? "the last day" : `the last ${series.length} days`;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <Pickaxe className="h-5 w-5 text-cyan-400" />
        <h1 className="text-lg font-bold">Mining Earnings</h1>
      </div>

      <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-3 text-xs text-zinc-400" data-part="intro">
        What bitcoin mining pays CLSK and the other miners for a unit of work (one PH/s for a day), and the next change in
        difficulty, which decides how many coins that work earns.{" "}
        <span className="text-zinc-300">It describes the business. It is not a signal:</span> over 688 sessions since April 2024
        neither these earnings nor the difficulty changes said where CLSK or six other miners went next.
      </div>

      {!whole && isLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-28 w-full bg-zinc-800" />
          <Skeleton className="h-64 w-full bg-zinc-800" />
        </div>
      ) : !whole ? (
        <div className="rounded-lg border border-red-800/30 bg-red-900/10 p-8 text-center">
          <p className="text-sm text-zinc-300">The mining figures could not be read just now. The page asks again within ten minutes.</p>
          <button
            onClick={() => queryClient.invalidateQueries({ queryKey: ["mining-earnings"] })}
            className="mt-3 text-xs text-cyan-400 hover:underline"
          >
            Try again
          </button>
        </div>
      ) : (
        <>
          {(data.stale === true || isError) && (
            <div className="rounded-lg border border-amber-800/30 bg-amber-900/10 p-3 text-xs text-amber-300/90" data-part="stale">
              There is no newer reading yet. These figures are from {newYork(Date.parse(data.read_at ?? "") / 1000, true)}, New York time.
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Tile label="One PH/s earns a day" value={usd(hp.usd)}>
              {hp.month_pct !== null && hp.month_ago !== null
                ? `${pct(hp.month_pct)} from ${usd(hp.month_ago)} on ${dayName(hp.month_on ?? "")}`
                : "No figure from a month ago"}
            </Tile>
            <Tile label={`Against ${span}`} value={`${hp.days_lower_pct}% of days were lower`}>
              Lowest {usd(hp.low)} on {dayName(hp.low_on)}, highest {usd(hp.high)} on {dayName(hp.high_on)}
            </Tile>
            <Tile label="Next difficulty change, estimated" value={pct(d.next_pct)}>
              About {newYork(d.next_at, true)} New York time, {d.blocks_left} block{d.blocks_left === 1 ? "" : "s"} away. The same work
              would then earn {earns(d.earnings_pct)}.
              {d.early && " It is early in the period: an estimate this soon is often off by 4 points."}
            </Tile>
            <Tile label="Bitcoin" value={usd(data.price ?? 0, 0)}>
              Each block pays {data.subsidy} new coins; fees are {data.fee_share_pct}% of what miners get
            </Tile>
          </div>

          <section className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-3" data-part="chart">
            <h2 className="text-sm font-medium text-zinc-300">What one PH/s earned a day over {span}, in dollars</h2>
            <p className="mb-2 mt-1 text-xs text-zinc-500">Each point is the last reading of a day, by UTC time.</p>
            <HashPriceChart series={series} />
            <details className="mt-2 text-xs text-zinc-400">
              <summary className="cursor-pointer text-zinc-500">The first day of each month as a table</summary>
              <table className="mt-2">
                <tbody>
                  {monthStarts(series).map((p) => (
                    <tr key={p.day} data-part="month">
                      <td className="pr-6">{dayName(p.day)}</td>
                      <td className="text-right font-mono">{usd(p.usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          </section>

          <div className="grid gap-4 lg:grid-cols-2">
            <Fleet hashPrice={hp} fleet={data.fleet} />
            <section className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-3" data-part="changes">
              <h2 className="text-sm font-medium text-zinc-300">The last difficulty changes</h2>
              <p className="mt-1 text-xs text-zinc-500">Set anew every 2,016 blocks. A fall means the same work earns more coins.</p>
              <table className="mt-2 w-full max-w-xs text-xs">
                <tbody>
                  {(Array.isArray(d.changes) ? d.changes : []).map((c) => (
                    <tr key={c.at} className="border-t border-zinc-800/50" data-part="change">
                      <td className="py-1 text-zinc-400">{newYork(c.at)}</td>
                      <td className="py-1 text-right font-mono text-zinc-200">{pct(c.pct, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          </div>
          <p className="text-xs text-zinc-600">Difficulty, fees and prices from mempool.space.</p>
        </>
      )}
    </div>
  );
}
