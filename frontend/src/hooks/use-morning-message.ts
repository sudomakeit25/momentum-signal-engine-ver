"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";

/** GET /morning-message: the Telegram message sent before the open, as it would read now. */
export interface MorningMessage {
  ok: boolean;
  note?: string; // why there is no text
  enabled: boolean;
  at: string; // "08:30", New York time
  wait_minutes: number; // it goes this much later at most, while something in it is not known
  last_sent: string | null; // the day, "2026-12-28", once Telegram took it
  last_sent_known: boolean; // false: that could not be read
  held_back: string | null; // why none can go out now ("auto alerts are off")
  text?: string;
  missing?: string[]; // what of it is not known
}

export function useMorningMessage() {
  return useQuery({
    queryKey: ["morning-message"],
    queryFn: () => apiFetch<MorningMessage>("/morning-message"),
    staleTime: 5 * 60 * 1000, // the server keeps one that long
    refetchInterval: (query) => (query.state.data?.ok === false ? 15_000 : false), // it is being put together, a minute or two
  });
}
