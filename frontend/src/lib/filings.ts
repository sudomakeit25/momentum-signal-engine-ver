import type { Filing, FilingsAnswer, Halt } from "@/hooks/use-filings";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-11-24T17:10-05:00" as "Nov 24, 17:10": the server's New York time as it is written, never the reader's
 * own zone. "" for anything else. With `now` a time of another year says which: halts can be years old. */
export function newYorkTime(stamp: unknown, now?: unknown): string {
  const m = typeof stamp === "string" ? /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(stamp) : null;
  const month = m ? MONTHS[Number(m[2]) - 1] : undefined;
  if (!m || !month) return "";
  return `${month} ${Number(m[3])}${typeof now === "string" && !now.startsWith(m[1]) ? `, ${m[1]}` : ""}, ${m[4]}`;
}

/** The filing's address, only when it is one at the SEC. */
export function secLink(url: unknown): string | null {
  return typeof url === "string" && url.startsWith("https://www.sec.gov/") ? url : null;
}

export function rows<T>(value: unknown): T[] {
  return Array.isArray(value) ? value.filter((v) => v !== null && typeof v === "object") : [];
}

/** The filings to show: one stock or all, and only those an alert is sent for when asked. */
export function chosen(filings: Filing[], symbol: string, alertsOnly: boolean): Filing[] {
  return filings.filter((f) => (symbol === "" || f.symbol === symbol) && (!alertsOnly || f.alerted));
}

/** Halts in the order they matter here: the stocks followed first, then those halted now, then the newest. */
export function byInterest(halts: Halt[]): Halt[] {
  return [...halts].sort(
    (a, b) =>
      Number(b.followed) - Number(a.followed) ||
      Number(b.halted_now) - Number(a.halted_now) ||
      (a.halted_at < b.halted_at ? 1 : a.halted_at > b.halted_at ? -1 : 0),
  );
}

function readTimes(data: FilingsAnswer): Record<string, string> {
  const at: Record<string, unknown> = data.read_at && typeof data.read_at === "object" ? data.read_at : {};
  return Object.fromEntries(Object.entries(at).filter((e): e is [string, string] => newYorkTime(e[1]) !== ""));
}

/** When the lists shown were read: the one stock's, or the oldest and the newest of them all. "" when none was. */
export function readWhen(data: FilingsAnswer, symbol: string): string {
  const at = readTimes(data);
  const times = (symbol === "" ? Object.values(at) : [at[symbol]].filter(Boolean)).sort();
  const [first, last] = [newYorkTime(times[0]), newYorkTime(times[times.length - 1])];
  if (first === "") return "";
  return first === last ? `Read ${first}.` : `Read between ${first} and ${last}.`;
}

/** What is missing from the list, in a sentence each. */
export function gaps(data: FilingsAnswer): string[] {
  const out: string[] = [];
  const names = (v: unknown) => (Array.isArray(v) ? v.filter((s) => typeof s === "string") : []);
  const waiting = names(data.waiting);
  const failed = data.unread && typeof data.unread === "object" ? Object.keys(data.unread) : [];
  const uncovered = names(data.not_covered);
  const at = readTimes(data);
  const unread = failed.filter((s) => !at[s]);
  const older = failed.filter((s) => at[s]);
  if (waiting.length > 0) out.push(`Not read yet since the server started: ${waiting.join(", ")}.`);
  if (unread.length > 0) out.push(`Could not be read just now: ${unread.join(", ")}.`);
  if (older.length > 0) {
    out.push(`Could not be read again, so newer filings may be missing: ${older.map((s) => `${s} (read ${newYorkTime(at[s])})`).join(", ")}.`);
  }
  if (uncovered.length > 0) out.push(`On the watchlist, but their filings are not read: ${uncovered.join(", ")}.`);
  return out;
}
