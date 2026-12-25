// Words for the "What followed" card (components/chart/what-followed-panel.tsx).
// Kept apart from the component so they can be checked on their own.

// The stocks the card is for: those that follow a coin on the crypto-open
// page (src/scanner/btc_open.py DRIVERS, bitcoin's and ether's). For any
// other stock the chart page draws nothing and asks nothing. A server test
// keeps this list equal to the server's.
export const COIN_STOCKS = [
  "CLSK", "MSTR", "COIN", "MARA", "RIOT", "HUT", "IREN", "CIFR", "WULF", "CORZ", "BTDR", "BTBT", "GLXY", "HOOD",
  "BMNR", "SBET",
];

export type Cuts = { deep_fall: number; fall: number; rise: number; sharp_rise: number };

/** A percent with its sign: "+3.5%", "-7.7%", "0.0%". */
export function signed(v: number, digits = 1): string {
  const text = Math.abs(v).toFixed(digits);
  if (Number(text) === 0) return `${text}%`;
  return `${v > 0 ? "+" : "-"}${text}%`;
}

/** What a group means in the stock's own numbers, e.g. "-7.7% or lower". */
export function groupRange(bucket: string, cuts: Cuts): string {
  switch (bucket) {
    case "deep_fall":
      return `${signed(cuts.deep_fall)} or lower`;
    case "fall":
      return `${signed(cuts.deep_fall)} to ${signed(cuts.fall)}`;
    case "middle":
      return `${signed(cuts.fall)} to ${signed(cuts.rise)}`;
    case "rise":
      return `${signed(cuts.rise)} to ${signed(cuts.sharp_rise)}`;
    case "sharp_rise":
      return `${signed(cuts.sharp_rise)} or higher`;
    default:
      return "";
  }
}

const GROUP_NAMES: Record<string, string> = {
  deep_fall: "Deep fall",
  fall: "Fall",
  middle: "Little change",
  rise: "Rise",
  sharp_rise: "Sharp rise",
};

export function groupName(bucket: string | null | undefined): string {
  return (bucket && GROUP_NAMES[bucket]) || "Unknown";
}

/** The coin's move over the same sessions, in words: "bitcoin down 3% or more". */
export function coinMoveText(coin: string | null | undefined, coinName: string, line: number): string {
  const n = Number.isInteger(line) ? String(line) : line.toFixed(1);
  if (coin === "down") return `${coinName} down ${n}% or more`;
  if (coin === "up") return `${coinName} up ${n}% or more`;
  if (coin === "flat") return `${coinName} within ${n}%`;
  return `${coinName} not known`;
}

/** The check's finding as one sentence fragment after "these groups did". */
export function verdictText(verdict: string | null | undefined): string {
  if (verdict === "better") return "better than";
  if (verdict === "worse") return "worse than";
  if (verdict === "no better") return "no better than";
  return "";
}

/** How a group's own checked days compare with the plain share on those days, after "against a usual N%". */
export function againstUsualText(v: string | null | undefined, needed: number): string {
  if (v === "above") return "more often than chance alone would usually give";
  if (v === "below") return "less often than chance alone would usually give";
  if (v === "within") return "within what chance alone would give";
  return `too few sessions to say more (${needed} are needed)`;
}

/** Colour for a verdict: only "better" is good news; "worse" is a warning. */
export function verdictClass(verdict: string | null | undefined): string {
  if (verdict === "better") return "text-emerald-400";
  if (verdict === "worse") return "text-red-400";
  return "text-amber-400";
}

/** A share with its plausible range: "58% (41 to 73)". "--" when it is not known. */
export function shareWithRange(pct: number | null | undefined, low?: number, high?: number): string {
  if (pct == null) return "--";
  const range = low != null && high != null ? ` (${low.toFixed(0)} to ${high.toFixed(0)})` : "";
  return `${pct.toFixed(0)}%${range}`;
}
