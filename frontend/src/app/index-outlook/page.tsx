"use client";

import { Telescope } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { IndexOutlookCardView, list } from "@/components/market/index-outlook-card";
import { VixCards } from "@/components/market/vix-cards";
import { BreadthThrustCard } from "@/components/market/breadth-thrust-card";
import { useIndexOutlook } from "@/hooks/use-index-outlook";
import { Skeleton } from "@/components/ui/skeleton";

export default function IndexOutlookPage() {
  const queryClient = useQueryClient();
  const { data, isLoading, isError } = useIndexOutlook();
  // The answer's types are checked when the app is built, not when it arrives: a list sent as something else
  // is read as empty, and a card or a line that is not one is left out. The page is not taken down by it.
  const cards = list(data?.indexes).filter((card) => card !== null && typeof card === "object");
  const missing = list(data?.missing).filter((line) => typeof line === "string");

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <Telescope className="h-5 w-5 text-cyan-400" />
        <h1 className="text-lg font-bold">Index Outlook</h1>
      </div>

      <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-3 text-xs text-zinc-400" data-part="intro">
        Where each index stands against its 200-day, 55-day and 20-week averages, the chart pattern in play with the
        level that confirms it and its measured target, RSI against price, and the nearest levels each side of the close. Above
        them, how far the S&amp;P is expected to move in the next session, how large days are at today&apos;s VIX, and how near a
        breadth thrust is, a rare signal for the months ahead, each with its record.
      </div>

      <VixCards />

      <BreadthThrustCard />

      {isError ? (
        <div className="rounded-lg border border-red-800/30 bg-red-900/10 p-8 text-center">
          <p className="text-sm text-zinc-300">Failed to load data. The page asks again within two minutes.</p>
          <button
            onClick={() => queryClient.invalidateQueries({ queryKey: ["index-outlook"] })}
            className="mt-3 text-xs text-cyan-400 hover:underline"
          >
            Try again
          </button>
        </div>
      ) : isLoading ? (
        <div className="grid gap-4 xl:grid-cols-2">
          <Skeleton className="h-96 w-full bg-zinc-800" />
          <Skeleton className="h-96 w-full bg-zinc-800" />
        </div>
      ) : data ? (
        <>
          {data.ok === false && (
            <div className="rounded-lg border border-amber-800/30 bg-amber-900/10 p-3 text-xs text-amber-300/90" data-part="unread">
              None of the indexes could be read just now. The page asks again within two minutes.
            </div>
          )}
          <div className="grid gap-4 xl:grid-cols-2" data-part="cards">
            {cards.map((card) => (
              <IndexOutlookCardView key={card.symbol} card={card} />
            ))}
          </div>
          <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-3 text-xs text-zinc-500" data-part="notes">
            <p>{typeof data.note === "string" ? data.note : ""}</p>
            {missing.length > 0 && (
              <>
                <p className="mt-2 text-zinc-400">Not shown here, because the data is not there:</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4">
                  {missing.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
              </>
            )}
          </div>
        </>
      ) : (
        <div className="rounded-lg border border-zinc-800 p-12 text-center text-zinc-500">No outlook available.</div>
      )}
    </div>
  );
}
