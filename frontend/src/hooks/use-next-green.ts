"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

/** Days that closed higher, 5% or more higher, and so on. The first three are given a date. */
export type Dated = "green" | "up5" | "up10";
export type DayKind = Dated | "down5" | "down10";

/** One kind of day for one stock. Chances run from 0 to 1. */
export interface Chance {
  next: number; // for the first session ahead alone
  by: number[]; // that such a day has come by each session ahead
  likely: number | null; // the first session, counted from 1, by which it is more likely than not
  sure: number | null; // the same for 80%
}

/** How forecasts did that are over: the average said, the share that came, and by how much the squared misses are smaller
 *  than those of always saying the stock's usual share, in percent. */
export interface Score {
  n: number;
  said: number;
  came: number;
  better: number | null;
  bins: { from: number; n: number; said: number; came: number }[]; // by tenths of what was said; for all stocks only
}

/** "evening" and "morning": of the next session, said the evening before and at 9:15. "date" and "sure": the days by which it
 *  was more likely than not, and 80% likely. */
export type Scores = Partial<Record<"evening" | "morning" | "date" | "sure", Partial<Record<DayKind, Score>>>>;

/** What was said of one session: green, +5%, +10%. */
export interface SaidDay {
  day: string;
  said: number[];
  am: number[] | null; // at 9:15
  came: number | null; // the change in percent; null until it is marked, and for a stock that did not trade
  marked: boolean;
}

export interface NextGreenStock {
  tracked: boolean; // its forecasts are saved and marked
  saved: boolean; // the one for the first session ahead too: not when its last prices came in late
  close: number;
  gap_pct: number | null; // its price before the open against that close
  moves_pct: number; // the average size of its days at the moment
  results: string | null; // the day its next results are due
  jump: string | null; // the first session to trade on them, when it is one of those ahead
  own: Record<DayKind, number>; // how often its days did it
  chances: Record<DayKind, Chance>;
  days: SaidDay[]; // newest first
}

export interface NextGreenRow {
  symbol: string;
  close: number;
  gap_pct: number | null;
  next: Record<DayKind, number>;
  likely: Record<Dated, number | null>;
}

/** GET /next-green */
export interface NextGreen {
  ok: boolean;
  symbol: string;
  note: string | null; // why there is no stock, or nothing at all
  as_of?: string; // the last close that is in it
  sessions?: string[]; // the sessions ahead
  stage?: "ahead" | "open" | "over"; // where the first of them is
  updated?: string;
  gap_from?: "now" | "9:15" | "failed" | null; // when the prices before the open are from; "failed": they could not be read
  stock: NextGreenStock | null;
  stocks: NextGreenRow[];
  record: { since: string | null; sessions: number; all: Scores; stock: Scores } | null;
  tested: { from: string; to: string; sessions: number; all: Scores; stock: Scores | null } | null;
}

const MINUTE = 60 * 1000;

export function useNextGreen(symbol: string) {
  return useQuery({
    queryKey: ["next-green", symbol],
    queryFn: () => apiFetch<NextGreen>(`/next-green?symbol=${encodeURIComponent(symbol)}`),
    staleTime: MINUTE,
    // Before the open the prices move; the rest of the day nothing does until the evening. What failed is asked for sooner.
    refetchInterval: ({ state: { status, data } }) =>
      (status !== "error" && data?.ok && data.gap_from !== "now" && data.gap_from !== "failed" ? 10 : 1) * MINUTE,
    placeholderData: (before: NextGreen | undefined) => before, // the stock shown stays until the next one is there
  });
}
