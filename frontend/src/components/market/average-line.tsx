"use client";

import { useAverageLine } from "@/hooks/use-average-line";
import { answer, record, standing } from "@/lib/average-line";
import { cn } from "@/lib/utils";

/** Whether the stock closed under its 20-day average, and how often that was a false alarm. */
export function AverageLine({ symbol }: { symbol: string }) {
  const { data, isError } = useAverageLine(symbol);
  return (
    <section className="min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4" data-part="average">
      <h2 className="text-xs text-zinc-400">Under its 20-day average?</h2>
      {data?.ok ? (
        <>
          <p className={cn("mt-1 text-xl font-bold", data.under ? "text-amber-400" : "text-zinc-100")}>{answer(data)}</p>
          {[standing(data), ...record(data)].map((line) => (
            <p key={line} className="mt-1 text-xs leading-relaxed text-zinc-400">
              {line}
            </p>
          ))}
        </>
      ) : (
        <p className="mt-1 text-xs text-zinc-500">{data?.note ?? (isError ? "It could not be read just now." : `Reading the closes of ${symbol}...`)}</p>
      )}
    </section>
  );
}
