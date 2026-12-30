"use client";

import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useQuery } from "@tanstack/react-query";
import { Pause, Play } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { daysAhead, turnSeconds, whenText, type NewsItem } from "@/lib/news-line";
import { cn } from "@/lib/utils";

const STORED = "mse-news-line";

/** Whether the line stands still: as chosen last time in this browser, else where the system asks for less motion. */
function startsStill(): boolean {
  try {
    const kept = window.localStorage.getItem(STORED);
    if (kept) return kept === "still";
  } catch {
    // storage blocked: as if nothing had been chosen
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function Item({ item, now, copy }: { item: NewsItem; now: number; copy: boolean }) {
  const when = whenText(item, now);
  const text = (
    <>
      <span className={item.kind === "news" ? "text-zinc-500" : daysAhead(item, now) === 0 ? "text-amber-400" : "text-cyan-400"}>
        {[item.source, when].filter(Boolean).join(" ")}
      </span>{" "}
      <span className={item.kind === "news" ? "text-zinc-300" : "font-medium text-zinc-100"}>{item.title}</span>
    </>
  );
  return (
    <li className="shrink-0 whitespace-nowrap border-l border-zinc-800 px-4">
      {item.url ? (
        <a href={item.url} target="_blank" rel="noopener noreferrer" tabIndex={copy ? -1 : undefined} className="hover:underline">{text}</a>
      ) : text}
    </li>
  );
}

/** Important news running across the top of every page: the dates that move the market, and headlines about it. */
export function NewsLine() {
  const { data } = useQuery({
    queryKey: ["news-line"],
    queryFn: () => apiFetch<{ items: NewsItem[]; reading: boolean }>("/market/news-line"),
    // Again soon when the server was still reading the headlines, or was not up yet.
    refetchInterval: ({ state: { status, data } }) => (status === "error" ? 60_000 : data?.reading ? 15_000 : 5 * 60_000),
  });
  const [still, setStill] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  // What this turn shows. News that comes in waits for the next turn: nothing moves away from under the reader's pointer.
  const [turn, setTurn] = useState<NewsItem[] | null>(null);
  const line = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setStill(startsStill());
    const timer = setInterval(() => setNow(Date.now()), 60_000); // "Today" ends at midnight
    return () => clearInterval(timer);
  }, []);

  const items = (turn?.length ? turn : data?.items) ?? [];
  const nextTurn = () => setTurn(data?.items ?? null);
  const change = () => {
    const box = line.current, list = box?.firstElementChild;
    const gone = box && list && !still ? box.getBoundingClientRect().left - list.getBoundingClientRect().left : 0;
    flushSync(() => {
      setStill(!still);
      setTurn(null); // what is known now
    });
    if (box) { // Stopped, it goes on showing what it showed; started again, it begins at its beginning.
      box.scrollLeft = gone;
      if (gone - box.scrollLeft > box.clientWidth / 2) box.scrollLeft = 0; // that was mostly the second list by then
    }
    try {
      window.localStorage.setItem(STORED, still ? "moving" : "still");
    } catch {
      // storage blocked: it holds until the page is closed
    }
  };
  return (
    <section aria-label="Market news" className="mb-3 flex min-h-7 items-center border-b border-zinc-800/50 bg-zinc-950 text-[11px]">
      {items.length > 0 && (
        <>
          <div
            ref={line}
            className={cn("group flex flex-1 [scrollbar-width:none]", still ? "overflow-x-auto" : "overflow-hidden")}
            onAnimationStart={nextTurn}
            onAnimationIteration={nextTurn}
            onBlur={still ? undefined : (e) => { e.currentTarget.scrollLeft = 0; }} // the keyboard had moved it
          >
            {/* Two of the same, one behind the other: when the first has gone out on the left, the second stands where it began. */}
            {(still ? [false] : [false, true]).map((copy) => (
              <ul
                key={still ? "still" : `${copy} ${items.map((i) => i.title).join("|")}`} // moving, another list is another turn
                aria-hidden={copy || undefined}
                className={cn("flex min-w-full shrink-0 items-center py-1",
                  // For the keyboard it goes back to its beginning: a link that has gone out on the left could not be brought into view.
                  !still && "animate-news-line group-has-[:focus-visible]:animate-none [@media(hover:hover)]:group-hover:paused")}
                style={still ? undefined : { animationDuration: `${turnSeconds(items)}s`, animationDelay: "3s" }} // time to find its beginning
              >
                {items.map((item) => <Item key={`${item.at ?? item.day} ${item.title}`} item={item} now={now} copy={copy} />)}
              </ul>
            ))}
          </div>
          <button
            type="button"
            onClick={change}
            aria-label={still ? "Let the news run" : "Stop the news"}
            title={still ? "Let the news run" : "Stop the news"}
            className="flex h-7 w-7 shrink-0 items-center justify-center text-zinc-500 hover:text-zinc-300"
          >
            {still ? <Play className="h-3 w-3" /> : <Pause className="h-3 w-3" />}
          </button>
        </>
      )}
    </section>
  );
}
