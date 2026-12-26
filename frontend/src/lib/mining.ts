/** What a fleet earns and what its power costs. */
export interface FleetDay {
  coins: number;
  revenue: number; // dollars a day
  breakEven: number | null; // dollars per kWh at which power eats all of it; null without an efficiency
  power: number | null; // dollars a day; null without a power price
  margin: number | null;
}

/** The most each box takes: ten times the whole network, and far past any machine or power price. */
export const MOST = { eh: 10_000, joules: 1_000, perKwh: 10 };

/** Text typed into a number box: above zero and at most `most`, or null. A comma is read between thousands
 * ("1,250.5") and as the decimal sign ("38,3" is 38.3), never dropped. */
export function typed(text: string, most: number): number | null {
  const bare = text.trim().replace(/,$/, "");
  const plain = /^[1-9]\d{0,2}(,\d{3})+(\.\d*)?$/.test(bare) ? bare.replace(/,/g, "") : bare.replace(/^(\d*),(\d+)$/, "$1.$2");
  const value = /^(\d+\.?\d*|\.\d+)$/.test(plain) ? Number(plain) : 0;
  return value > 0 && value <= most ? value : null;
}

/** Why a box's text is not used, or null. Nothing is said of an empty box or of a number begun ("0.0"). */
export function refused(text: string, most: number): string | null {
  if (typed(text, most) !== null || /^[\s0.,]*$/.test(text)) return null;
  return typed(text, Infinity) !== null ? `At most ${most.toLocaleString("en-US")}` : "Not a number that can be read";
}

/** One PH/s earns `usd` and `coins` a day. 1 EH/s is 1,000 PH/s, and 1 PH/s is 1,000 TH/s, each of which draws
 * `joules` watts: 24 x joules kWh a day for each PH/s. */
export function fleetDay(usd: number, coins: number, eh: number, joules: number | null, perKwh: number | null): FleetDay {
  const ph = eh * 1000;
  const revenue = ph * usd;
  const kwhPerPh = joules === null ? null : joules * 24;
  const power = kwhPerPh === null || perKwh === null ? null : ph * kwhPerPh * perKwh;
  return { coins: ph * coins, revenue, breakEven: kwhPerPh === null ? null : usd / kwhPerPh, power, margin: power === null ? null : revenue - power };
}

export const usd = (v: number, digits = 2) =>
  `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;

export function pct(v: number, digits = 1): string {
  const text = v.toFixed(digits);
  return Number(text) === 0 ? `${(0).toFixed(digits)}%` : `${v > 0 ? "+" : ""}${text}%`;
}

/** A change in earnings in words: "7.0% more", "5.2% less". */
export function earns(change: number): string {
  const size = Math.abs(change).toFixed(1);
  return size === "0.0" ? "as much as now" : `${size}% ${change > 0 ? "more" : "less"}`;
}

/** "2026-12-05" as "Dec 5". */
export function dayName(day: string): string {
  const at = new Date(`${day}T00:00:00Z`);
  return Number.isNaN(at.getTime()) ? "" : at.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

/** A time in seconds as New York's day, with the hour when asked. */
export function newYork(seconds: number, hour = false): string {
  const at = new Date(seconds * 1000);
  if (Number.isNaN(at.getTime())) return "";
  return at.toLocaleString("en-US", {
    month: "short", day: "numeric", timeZone: "America/New_York", ...(hour ? { hour: "numeric" } : {}),
  });
}

/** The series, whole pairs only. */
export function points(series: unknown): { day: string; usd: number }[] {
  if (!Array.isArray(series)) return [];
  return series
    .filter((p) => Array.isArray(p) && typeof p[0] === "string" && typeof p[1] === "number" && Number.isFinite(p[1]))
    .map((p) => ({ day: p[0], usd: p[1] }));
}

/** The first day of each month in the series: the chart's ticks, and the rows of its table. */
export function monthStarts(series: { day: string; usd: number }[]): { day: string; usd: number }[] {
  return series.filter((p, i) => i > 0 && p.day.slice(0, 7) !== series[i - 1].day.slice(0, 7));
}
