// Which rows of a price-by-volume profile to mark: the busiest row (the
// point of control) and the row the price is in now.
//
// The screen marked the point of control with `poc >= low && poc < high`.
// For a stock that closed at one price for the whole window every row has
// low == high, so no row was marked; under a dollar several rows round to
// the same cents and the wrong one could be. The server now names the row.

export type ProfileRow = {
  price_low: number;
  price_high: number;
  price_mid: number;
  volume: number;
};

/** The row whose price range holds `price`, or null. The top row takes its
 *  top edge too (the highest close in the window sits exactly on it). */
export function rowHolding(profile: ProfileRow[], price: number | null | undefined): number | null {
  if (price == null || !Number.isFinite(price)) return null;
  for (let i = 0; i < profile.length; i++) {
    const row = profile[i];
    const top = i === profile.length - 1;
    if (price >= row.price_low && (price < row.price_high || (top && price <= row.price_high))) return i;
  }
  return null;
}

/** The point-of-control row: the one the server names (`poc_index`); null
 *  when it says there is none (no volume traded); from a server that sends
 *  no index, the row holding the POC price. */
export function pocRow(
  profile: ProfileRow[],
  poc: number | null | undefined,
  pocIndex?: number | null,
): number | null {
  if (pocIndex === null) return null;
  if (typeof pocIndex === "number") {
    return Number.isInteger(pocIndex) && pocIndex >= 0 && pocIndex < profile.length ? pocIndex : null;
  }
  return rowHolding(profile, poc);
}
