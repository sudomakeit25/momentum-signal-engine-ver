// What an insider filing row is: an open-market buy, an open-market sale, or
// something else (a stock grant, an option exercise, a gift, shares withheld
// for tax). The screen called everything that was not a purchase a SELL and
// added its value to "Sells": a grant and an option exercise read as selling.

export type InsiderKind = "buy" | "sell" | "other";

export type InsiderLike = {
  transaction_type?: string | null;   // FMP: "P-Purchase", "S-Sale", "A-Award", "M-Exempt", "G-Gift", "F-InKind"
  acquired_disposed?: string | null;  // FMP: "A" or "D"
  filing_date?: string | null;
  value?: number | null;
};

export function insiderKind(t: InsiderLike): InsiderKind {
  const type = (t.transaction_type ?? "").trim();
  // a code is one letter before the dash; "Open-market purchase" has none
  const head = type.includes("-") ? type.split("-")[0].trim().toUpperCase() : "";
  const code = /^[A-Z]$/.test(head) ? head : "";
  if (code === "P") return "buy";
  if (code === "S") return "sell";
  if (code) return "other";                         // a coded row that is neither: award, exercise, gift, tax
  if (/purchase|\bbuy\b|bought/i.test(type)) return "buy";
  if (/\bsale\b|\bsell\b|sold/i.test(type)) return "sell";
  return "other";
}

/** The label for a row that is neither a buy nor a sale. */
export function otherLabel(t: InsiderLike): string {
  const letter = (t.acquired_disposed ?? "").trim().toUpperCase();
  return letter === "A" ? "ACQUIRED" : letter === "D" ? "DISPOSED" : "OTHER";
}

/** Open-market buys and sales filed in the `days` before `now`. */
export function insiderTotals(trades: InsiderLike[], now: Date, days = 90): { buys: number; sells: number; net: number } {
  const since = now.getTime() - days * 24 * 60 * 60 * 1000;
  let buys = 0;
  let sells = 0;
  for (const t of trades ?? []) {
    const filed = Date.parse(t.filing_date ?? "");
    if (!Number.isFinite(filed) || filed < since) continue;
    const value = typeof t.value === "number" && Number.isFinite(t.value) ? t.value : 0;
    const kind = insiderKind(t);
    if (kind === "buy") buys += value;
    else if (kind === "sell") sells += value;
  }
  return { buys, sells, net: buys - sells };
}
