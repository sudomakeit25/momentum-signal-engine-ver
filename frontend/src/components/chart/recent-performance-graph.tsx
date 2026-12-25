import type { RecentPerformance } from "@/hooks/use-recent-performance";
import { dayNumber, graphModel, type Fmt } from "@/lib/recent-performance-graph";
import { cn } from "@/lib/utils";

// The colours of a bar and of a run in the strip. They stay in this file:
// the stylesheet is built from the class names it finds under components/.
const BAR_TONE = { up: "bg-emerald-500", down: "bg-red-500" };
const RUN_BOX: Record<string, string> = { green: "bg-emerald-500/20", red: "bg-red-500/20" };
const RUN_TEXT: Record<string, string> = { green: "text-emerald-300", red: "text-red-300" };
const RUN_BOX_OTHER = "bg-zinc-700/30";      // level, unknown, or a name this page does not know
const RUN_TEXT_OTHER = "text-zinc-500";

/** The table's days as bars, oldest on the left, with the runs of green and
 *  red days counted in a strip underneath. It draws what graphModel() decides
 *  (lib/recent-performance-graph.ts) and decides nothing itself. */
export function DayGraph({ d, fmt }: { d: RecentPerformance; fmt: Fmt }) {
  const m = graphModel(d, fmt);
  if (!m) return null;
  return (
    <div className="space-y-2" data-graph="recent-performance">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-xs text-zinc-500">
        <span>{m.caption}</span>
        <span className="flex items-center gap-3">
          <span className="flex items-center gap-1">
            <span className={cn("h-2 w-2 rounded-sm", BAR_TONE.up)} />
            closed up
          </span>
          <span className="flex items-center gap-1">
            <span className={cn("h-2 w-2 rounded-sm", BAR_TONE.down)} />
            closed down
          </span>
        </span>
      </div>

      <div className="flex">
        {/* the scale: the largest rise, zero, the largest fall */}
        <div className="relative mr-2 h-28 w-11 shrink-0 text-right text-[10px] tabular-nums leading-none text-zinc-500">
          {m.axis.up && <span className="absolute right-0 top-0">{m.axis.up}</span>}
          <span
            className={cn(
              "absolute right-0",
              m.axis.zero === "top" ? "top-0" : m.axis.zero === "bottom" ? "bottom-0" : "-translate-y-1/2"
            )}
            style={m.axis.zero === "line" ? { top: m.zeroTop } : undefined}
          >
            0%
          </span>
          {m.axis.down && <span className="absolute bottom-0 right-0">{m.axis.down}</span>}
        </div>

        <div className="min-w-0 flex-1">
          <div className="relative flex h-28" role="img" aria-label={m.label} data-part="bars">
            <div
              className="pointer-events-none absolute inset-x-0 border-t border-zinc-700"
              style={{ top: m.zeroTop }}
            />
            {m.bars.map((b) => (
              // a column per day, with no padding of its own: the gap between bars is inside it
              <div key={b.date} className="relative h-full min-w-0 flex-1" title={b.title} data-day={b.date}>
                {(b.kind === "up" || b.kind === "down") && (
                  <div
                    data-bar={b.kind}
                    className={cn(
                      "absolute inset-x-px min-h-[2px] rounded-sm",
                      BAR_TONE[b.kind],
                      b.big && "ring-1 ring-inset ring-amber-300",
                      b.forming && "opacity-60"
                    )}
                    style={b.style}
                  />
                )}
                {b.kind === "level" && (
                  // closed level: a mark on the zero line
                  <div
                    data-bar="level"
                    className={cn("absolute inset-x-px h-0.5 -translate-y-1/2 bg-zinc-500", b.forming && "opacity-60")}
                    style={b.style}
                  />
                )}
              </div>
            ))}
          </div>

          {m.runs.length > 0 && (
            // One block per run, as wide as its days. The block itself has no
            // padding or margin, so the width is shared exactly as the bars'
            // columns share it and each block ends where its last bar ends;
            // the gap between blocks is inside the block, like the bars' gap.
            // The count sits over the whole block and is not cut off: a
            // one-day run at 40 sessions on a phone is barely a digit wide.
            <div className="mt-1 flex h-5" data-part="runs">
              {m.runs.map((run) => (
                <div
                  key={run.key}
                  className="relative h-full min-w-0"
                  style={{ flex: run.flex }}
                  title={run.title}
                  data-run={run.colour}
                >
                  <div className={cn("absolute inset-x-px inset-y-0 rounded-sm", RUN_BOX[run.colour] ?? RUN_BOX_OTHER)} />
                  <span
                    className={cn(
                      "absolute inset-0 flex items-center justify-center text-[10px] tabular-nums leading-none",
                      RUN_TEXT[run.colour] ?? RUN_TEXT_OTHER
                    )}
                  >
                    {run.label}
                  </span>
                </div>
              ))}
            </div>
          )}

          {m.dayNumbers !== "never" && (
            // the day of the month under each bar, where there is room for it:
            // always for 10 bars, and for 20 on anything wider than a phone
            <div
              className={cn(
                "mt-1 text-[10px] tabular-nums leading-none text-zinc-600",
                m.dayNumbers === "always" ? "flex" : "hidden sm:flex"
              )}
              data-part="day-numbers"
            >
              {m.bars.map((b) => (
                <span key={b.date} className="min-w-0 flex-1 text-center">
                  {dayNumber(b.date)}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>

      {m.sentence && <p className="text-xs text-zinc-400">{m.sentence}</p>}
      <p className="text-[11px] text-zinc-600">{m.note}</p>
    </div>
  );
}
