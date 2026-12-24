// Two price series on one chart, each as its return from the first day both have.

export type DatedClose = { timestamp: string; close: number };

export type Aligned = { dates: string[]; aPct: number[]; bPct: number[] };

const dayOf = (stamp: string) => (stamp ?? "").slice(0, 10);

function byDay(bars: DatedClose[]): Map<string, number> {
  const out = new Map<string, number>();
  for (const bar of bars ?? []) {
    const day = dayOf(bar?.timestamp);
    if (day.length === 10 && Number.isFinite(bar.close) && bar.close > 0) out.set(day, bar.close);
  }
  return out;
}

/** Join the two series on the bar's date and measure both from the first
 *  date they share. The chart used to pair bar i of one with bar i of the
 *  other from the start, so a stock with fewer bars (listed halfway through
 *  the window, or with missing days) was drawn against the wrong dates and
 *  the legend showed the longer series' return over its first bars only. */
export function alignByDate(a: DatedClose[], b: DatedClose[]): Aligned {
  const mapA = byDay(a);
  const mapB = byDay(b);
  const dates = [...mapA.keys()].filter((d) => mapB.has(d)).sort();
  if (dates.length < 2) return { dates: [], aPct: [], bPct: [] };
  const firstA = mapA.get(dates[0]) as number;
  const firstB = mapB.get(dates[0]) as number;
  return {
    dates,
    aPct: dates.map((d) => (((mapA.get(d) as number) - firstA) / firstA) * 100),
    bPct: dates.map((d) => (((mapB.get(d) as number) - firstB) / firstB) * 100),
  };
}
