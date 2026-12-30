// How the line of news at the top of every page says when something is. The server has the items (src/scanner/news_line.py).

export interface NewsItem {
  kind: "date" | "closed" | "note" | "news";
  title: string;
  day: string | null; // New York's date, "2026-12-30"
  at: string | null; // the instant, where there is one
  url: string | null;
  source: string | null;
}

const DAY = 86_400_000;
const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
const clock = (at: Date, zone: boolean) =>
  at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZoneName: zone ? "short" : undefined });

/** Days from the viewer's today to it, also for a whole day without a session: at 11 PM in Chicago it is tomorrow in New York,
 * and "tomorrow" would be read a day too early. Rounded, since a day has 23 or 25 hours when the clocks change. */
export function daysAhead(item: NewsItem, now: number): number | null {
  if (!item.at && !item.day) return null;
  return Math.round((midnight(new Date(item.at ?? `${item.day}T00:00:00`)) - midnight(new Date(now))) / DAY);
}

/** When something is, in the viewer's own time: "Today, 1:00 PM CST", "Fri, Jan 8, 7:30 AM CST", "Fri, Jan 1".
 * For a headline, when it came out: "8:41 AM", or "Tue 8:41 PM" before today. */
export function whenText(item: NewsItem, now: number): string {
  const ahead = daysAhead(item, now);
  if (ahead === null) return "";
  const then = new Date(item.at ?? `${item.day}T00:00:00`);
  if (item.kind === "news") {
    return `${ahead === 0 ? "" : `${then.toLocaleDateString("en-US", { weekday: "short" })} `}${clock(then, false)}`;
  }
  const day = ahead === 0 ? "Today" : ahead === 1 ? "Tomorrow" : then.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
  return item.at ? `${day}, ${clock(then, true)}` : day;
}

/** Seconds for one turn of the line: about eight letters pass in a second, so it can be read and clicked on. */
export function turnSeconds(items: NewsItem[]): number {
  const letters = items.reduce((n, i) => n + i.title.length + (i.source?.length ?? 0) + 20, 0); // 20: the time, and the space around it
  return Math.max(30, Math.round(letters / 8));
}
