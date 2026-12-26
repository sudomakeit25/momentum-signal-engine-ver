"use client";

import { Sunrise } from "lucide-react";
import { useMorningMessage } from "@/hooks/use-morning-message";
import { Skeleton } from "@/components/ui/skeleton";

/** The message that goes to Telegram before the open, as it would read now. */
export function MorningMessageCard() {
  const { data, isLoading, isError, refetch } = useMorningMessage();
  const text = typeof data?.text === "string" ? data.text : "";
  const sent = typeof data?.last_sent === "string" ? data.last_sent : null;
  const heldBack = typeof data?.held_back === "string" ? data.held_back : null;
  const wait = typeof data?.wait_minutes === "number" ? `, or up to ${data.wait_minutes} minutes later while something in it is not known` : "";

  return (
    <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 space-y-3" data-part="morning-message">
      <div className="flex items-center gap-2">
        <Sunrise className="h-4 w-4 text-amber-400" />
        <h2 className="text-sm font-semibold text-zinc-300">Morning message</h2>
      </div>
      {isLoading ? (
        <Skeleton className="h-40 w-full bg-zinc-800" />
      ) : isError || !text ? (
        <p className="text-xs text-zinc-400">
          {(!isError && data?.note) || "The message could not be put together just now."}{" "}
          <button onClick={() => refetch()} className="text-cyan-400 hover:underline">
            Try again
          </button>
        </p>
      ) : (
        <>
          <p className="text-xs text-zinc-500">
            {data?.enabled === false
              ? "Switched off on the server (MORNING_MESSAGE_ENABLED)."
              : `Goes to Telegram at ${data?.at} New York time on trading days${wait}. Only while auto alerts are on.`}{" "}
            {data?.enabled !== false && heldBack && <span className="text-amber-300/90">It would not go now: {heldBack}. </span>}
            {sent ? `Last sent ${sent}.` : data?.last_sent_known === false ? "When the last one went could not be read." : "None sent yet."}{" "}
            This is how it would read now:
          </p>
          <pre className="whitespace-pre-wrap break-words rounded border border-zinc-800 bg-zinc-950 p-3 font-sans text-xs text-zinc-300">
            {text}
          </pre>
        </>
      )}
    </div>
  );
}
