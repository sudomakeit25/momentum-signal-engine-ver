"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

export interface ThrustPoint {
  day: string;
  average_pct: number; // the share of the exchange's issues that rose, averaged over about ten sessions
}

/** A rise from under the lower line to over the upper one, in time. */
export interface ThrustEvent extends ThrustPoint {
  low: ThrustPoint;
  sessions: number;
}

export interface ThrustNow extends ThrustPoint {
  up: number;
  down: number;
  share_pct: number;
  // fired: in the last month; armed: it was under the lower line and can still get over the upper one in time; close: neither, and see `close`
  state: "fired" | "armed" | "close" | "waiting";
  fired: (ThrustEvent & { clear: boolean }) | null; // the latest since the count began; clear: with both lines a point harder too
  close: ThrustEvent | null; // in the last month it got within a point of firing, and has not since: its best
  low: ThrustPoint | null; // the last session under the lower line
  best: ThrustPoint | null; // the highest average in the sessions after it that count
  left: number;
  needs_pct: number | null; // the share that has to rise on each session left; null when even all would not do
  chance_pct: number | null; // how often so many sessions in a row were strong enough for it
  next_pct: number | null; // the same two of the next session alone
  next_chance_pct: number | null;
}

export interface ThrustDay extends ThrustPoint {
  up: number;
  down: number;
  share_pct: number;
}

/** GET /market/breadth-thrust */
export interface BreadthThrust {
  ok: boolean;
  low_pct: number;
  high_pct: number;
  within: number;
  margin_pct: number; // how far the app's count can be from the exchange's
  now: ThrustNow | null; // null until the first count is made
  next: string | null; // the next session, and the last one it can fire on; null when it cannot, or the calendar cannot be read
  until: string | null;
  days: ThrustDay[]; // oldest first
  waiting: string[] | null; // sessions that are over and not counted yet
  record: {
    from: string;
    to: string;
    dips: number;
    fired: number;
    signals: { day: string; after: number[] }[]; // the S&P 500 in % one, three, six and twelve months later
    average: number[];
    any_day: number[];
    any_day_up_pct: number[];
    nearly: { times: number; average: number[]; worst: { day: string; pct: number } }; // within a point of firing and no further; the worst after twelve months
  };
}

const MINUTE = 60 * 1000;

export function useBreadthThrust() {
  return useQuery({
    queryKey: ["breadth-thrust"],
    queryFn: () => apiFetch<BreadthThrust>("/market/breadth-thrust"),
    staleTime: 5 * MINUTE,
    // what failed, here or on the server, and what is not counted yet is asked for again sooner
    refetchInterval: ({ state: { status, data } }) => (status !== "error" && data?.ok && data.now && data.waiting?.length === 0 ? 10 : 1) * MINUTE,
  });
}
