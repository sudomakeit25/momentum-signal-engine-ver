"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

/** One filing with the SEC, in plain words (GET /filings). */
export interface Filing {
  id: string;
  symbol: string;
  name: string;
  form: string;
  at: string; // New York time, with its offset
  url: string;
  kind: "sale" | "news" | "report" | "holder" | "deal";
  what: string;
  important: boolean;
  alerted: boolean; // the kind of filing an alert is sent for on this stock
}

export interface Halt {
  symbol: string;
  name: string;
  market: string;
  code: string;
  kind: "volatility" | "market" | "other";
  why: string;
  halted_at: string;
  quotes_at: string | null;
  resumes_at: string | null;
  followed: boolean;
  halted_now: boolean;
}

export interface FilingsAnswer {
  ok: boolean;
  now: string;
  days: number;
  every_filing: string[]; // stocks with an alert for every filing
  followed: string[];
  waiting: string[]; // not read yet since the server started
  unread: Record<string, string>; // could not be read at the last try, and why; an earlier list may be shown
  read_at: Record<string, string>; // when each stock's list was read, New York time
  not_covered: string[]; // on the watchlist, but not a company whose filings can be read
  alerts_on: boolean;
  filings: Filing[];
  // total: listed by the feed; rows: those sent; whole: it lists as many as it says; unread: stocks with a time that cannot be read
  halts: { ok: boolean; read_at: string | null; total: number; rows: Halt[]; whole?: boolean; unread?: string[] };
}

export function useFilings() {
  return useQuery({
    queryKey: ["filings"],
    queryFn: () => apiFetch<FilingsAnswer>("/filings"),
    staleTime: 30 * 1000,
    refetchInterval: 60 * 1000, // the halts feed is read once a minute
  });
}
