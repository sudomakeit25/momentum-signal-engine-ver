"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";
import { GlobalSearch } from "./global-search";

interface TickerItem {
  symbol: string;
  price: number;
  change_pct: number;
}

function useTickerData() {
  return useQuery({
    queryKey: ["ticker-bar"],
    queryFn: () => apiFetch<TickerItem[]>("/market/strip"), // the server has the list (src/scanner/price_strip.py)
    refetchInterval: 60_000,
  });
}

export function TickerBar() {
  const { data } = useTickerData();

  return (
    <div className="hidden md:flex items-center gap-4 border-b border-zinc-800/50 bg-zinc-950 px-4 py-1.5 text-[11px]">
      <GlobalSearch />
      <div className="flex flex-1 items-center gap-6 overflow-x-auto scrollbar-none">
        {(data ?? []).map((item) => (
          <div key={item.symbol} className="flex items-center gap-1.5 whitespace-nowrap">
            <span className="font-medium text-zinc-400">{item.symbol}</span>
            <span className="font-mono text-zinc-300">${item.price.toFixed(2)}</span>
            <span className={cn("font-mono", item.change_pct >= 0 ? "text-emerald-400" : "text-red-400")}>
              {item.change_pct >= 0 ? "+" : ""}{item.change_pct.toFixed(1)}%
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
