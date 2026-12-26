"use client";

import { useState } from "react";
import Link from "next/link";
import { ExternalLink, FileText } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useFilings } from "@/hooks/use-filings";
import type { Filing, Halt } from "@/hooks/use-filings";
import { byInterest, chosen, gaps, newYorkTime, readWhen, rows, secLink } from "@/lib/filings";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

const HALTS_SHOWN = 30;

function HaltRow({ halt, now }: { halt: Halt; now: string }) {
  const resumes = newYorkTime(halt.resumes_at, now);
  return (
    <li className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 px-3 py-2 text-xs" data-part="halt">
      <Link href={`/chart/${halt.symbol}`} className="w-16 font-medium text-cyan-400 hover:underline">
        {halt.symbol}
      </Link>
      <span className={halt.halted_now ? "text-red-400" : "text-zinc-500"}>{halt.halted_now ? "Halted" : "Trading again"}</span>
      <span className="font-mono text-zinc-400">{newYorkTime(halt.halted_at, now)}</span>
      <span className="min-w-0 basis-full text-zinc-300 sm:basis-auto">{halt.why}</span>
      <span className="text-zinc-500">
        {resumes ? `${halt.halted_now ? "resumes" : "resumed"} ${resumes}` : "no time to resume set"}
      </span>
    </li>
  );
}

function FilingRow({ filing }: { filing: Filing }) {
  const link = secLink(filing.url);
  return (
    <li className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 px-3 py-2 text-xs" data-part="filing">
      <Link href={`/chart/${filing.symbol}`} className="w-14 font-medium text-cyan-400 hover:underline">
        {filing.symbol}
      </Link>
      <span className="w-24 font-mono text-zinc-400">{newYorkTime(filing.at)}</span>
      <span className={cn("w-16 font-mono", filing.kind === "sale" ? "text-amber-400" : "text-zinc-500")}>{filing.form}</span>
      <span className={cn("min-w-0 basis-full sm:flex-1 sm:basis-0", filing.alerted ? "text-zinc-200" : "text-zinc-500")}>
        {filing.what}
      </span>
      {link && (
        <a href={link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-cyan-400 hover:underline">
          Read it <ExternalLink className="h-3 w-3" />
        </a>
      )}
    </li>
  );
}

export default function FilingsPage() {
  const queryClient = useQueryClient();
  const { data, isLoading, isError } = useFilings();
  const [symbol, setSymbol] = useState("");
  const [alertsOnly, setAlertsOnly] = useState(false);

  const filings = rows<Filing>(data?.filings);
  const shown = chosen(filings, symbol, alertsOnly);
  const halts = byInterest(rows<Halt>(data?.halts?.rows));
  const followed = Array.isArray(data?.followed) ? data.followed : [];
  const every = Array.isArray(data?.every_filing) ? data.every_filing.join(", ") : "";
  const days = typeof data?.days === "number" ? data.days : 90;
  const listed = Math.max(typeof data?.halts?.total === "number" ? data.halts.total : 0, halts.length);
  const when = data ? readWhen(data, symbol) : "";
  const haltsRead = data?.halts?.ok === true ? newYorkTime(data.halts.read_at) : "";
  const noTime = Array.isArray(data?.halts?.unread) ? data.halts.unread : [];

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <FileText className="h-5 w-5 text-cyan-400" />
        <h1 className="text-lg font-bold">Filings and Halts</h1>
      </div>

      <div className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3 text-xs text-zinc-400" data-part="intro">
        <p>
          What the companies followed told the SEC over the last {days} days, and which stocks are halted. Times are New York.
        </p>
        <p>
          While Auto-Alerts is on (on the Notifications page), Telegram gets every filing on {every || "CLSK"}. For the others
          it gets what matters most, such as a sale of shares, new debt, results, a deal, a delisting or a change at the top,
          and every 6-K, the one form a foreign company uses for all its news. Insiders&apos; own trades (Forms 3, 4, 5 and
          144) and funds&apos; holdings (13G) are left out, here and on Telegram.
        </p>
        <p>
          The server sleeps from 16:45 to 4:00 and at weekends. What is filed then is told when it wakes, a halt only if it
          still lasts. What comes while Auto-Alerts is off is not told later.
        </p>
      </div>

      {isError ? (
        <div className="rounded-lg border border-red-800/30 bg-red-900/10 p-8 text-center">
          <p className="text-sm text-zinc-300">Failed to load data. The page asks again every minute.</p>
          <button
            onClick={() => queryClient.invalidateQueries({ queryKey: ["filings"] })}
            className="mt-3 text-xs text-cyan-400 hover:underline"
          >
            Try again
          </button>
        </div>
      ) : isLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-32 w-full bg-zinc-800" />
          <Skeleton className="h-96 w-full bg-zinc-800" />
        </div>
      ) : data ? (
        <>
          {data.alerts_on === false && (
            <div className="rounded-lg border border-amber-800/30 bg-amber-900/10 p-3 text-xs text-amber-300/90" data-part="off">
              These alerts are switched off on the server (EVENT_ALERTS_ENABLED), and new filings are not read.
            </div>
          )}

          <section className="rounded-lg border border-zinc-800 bg-zinc-900/50" data-part="halts">
            <div className="flex flex-wrap items-center gap-3 border-b border-zinc-800 px-3 py-2">
              <h2 className="text-sm font-medium text-zinc-300">Trading halts</h2>
              {haltsRead && <span className="ml-auto text-xs text-zinc-500" data-part="halts-read">Read {haltsRead}.</span>}
            </div>
            {data.halts?.ok !== true ? (
              <p className="px-3 py-4 text-xs text-amber-300/90">The halts could not be read just now. This does not mean nothing is halted.</p>
            ) : (
              <>
                {data.halts.whole === false && (
                  <p className="px-3 py-2 text-xs text-amber-300/90" data-part="cut">
                    The list came with fewer halts than it says it has, so one may be missing here.
                  </p>
                )}
                {noTime.length > 0 && (
                  <p className="px-3 py-2 text-xs text-amber-300/90" data-part="no-time">
                    Listed too, with a time that could not be read: {noTime.slice(0, HALTS_SHOWN).join(", ")}
                    {noTime.length > HALTS_SHOWN ? " and more" : ""}.
                  </p>
                )}
                <ul className="divide-y divide-zinc-800/50">
                  {halts.slice(0, HALTS_SHOWN).map((h) => (
                    <HaltRow key={`${h.symbol}:${h.halted_at}:${h.code}`} halt={h} now={data.now} />
                  ))}
                </ul>
                {listed > HALTS_SHOWN && <p className="px-3 py-2 text-xs text-zinc-500">and {listed - HALTS_SHOWN} more</p>}
                {halts.length === 0 && noTime.length === 0 && data.halts.whole !== false && (
                  <p className="px-3 py-4 text-xs text-zinc-500">No halts listed.</p>
                )}
              </>
            )}
          </section>

          <section className="rounded-lg border border-zinc-800 bg-zinc-900/50" data-part="filings">
            <div className="flex flex-wrap items-center gap-3 border-b border-zinc-800 px-3 py-2">
              <h2 className="text-sm font-medium text-zinc-300">Filings</h2>
              <select
                aria-label="Stock"
                value={symbol}
                onChange={(e) => setSymbol(e.target.value)}
                className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs text-zinc-300"
              >
                <option value="">All stocks</option>
                {followed.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
              <label className="flex items-center gap-1.5 text-xs text-zinc-400">
                <input type="checkbox" checked={alertsOnly} onChange={(e) => setAlertsOnly(e.target.checked)} />
                Only those that send an alert
              </label>
              <span className="ml-auto text-xs text-zinc-500" data-part="count">
                {shown.length} shown{when ? `. ${when}` : ""}
              </span>
            </div>
            {shown.length === 0 ? (
              <p className="px-3 py-6 text-center text-xs text-zinc-500">
                {when ? `None of these in the last ${days} days.` : "No filings read yet."}
              </p>
            ) : (
              <ul className="divide-y divide-zinc-800/50">
                {shown.map((f) => (
                  <FilingRow key={`${f.symbol}:${f.id}`} filing={f} />
                ))}
              </ul>
            )}
            {gaps(data).map((line) => (
              <p key={line} className="border-t border-zinc-800/50 px-3 py-2 text-xs text-zinc-500" data-part="gap">
                {line}
              </p>
            ))}
          </section>
        </>
      ) : (
        <div className="rounded-lg border border-zinc-800 p-12 text-center text-zinc-500">No filings available.</div>
      )}
    </div>
  );
}
