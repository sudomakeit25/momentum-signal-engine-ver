// Small pure helpers shared by the screens.

/** A number typed on a decimal pad. A phone set to a comma locale types
 *  "152,30": parseFloat reads that as 152, and a trade was closed (or added)
 *  at the whole number. NaN for anything that is not a plain number. */
export function parseDecimal(text: string | null | undefined): number {
  const s = (text ?? "").replace(/\s/g, "");
  if (!s) return NaN;
  const normalized = s.includes(",") && !s.includes(".") ? s.replace(",", ".") : s.replace(/,/g, "");
  return /^-?(\d+\.?\d*|\.\d+)$/.test(normalized) ? Number(normalized) : NaN;
}

/** "Dec 23, 1:37 PM ET" for a server time stamp, in New York time whatever
 *  the phone's zone; "" when the stamp cannot be read. */
export function nyStamp(iso: string | null | undefined): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "";
  try {
    const text = new Date(t).toLocaleString("en-US", {
      timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    });
    return `${text.replace(/\u202f/g, " ")} ET`;        // (newer ICU data puts a narrow space before AM and PM)
  } catch {
    // an engine without that zone raises RangeError: UTC, said as such, not a crashed screen
    return `${new Date(t).toISOString().slice(0, 16).replace("T", " ")} UTC`;
  }
}
