"""What the Next Green Day page would have said over the last two years, and
what came.

Runs src/scanner/next_green_record.py itself, session by session: the run of
9:15 and the one after the close, each with the prices there were by then, and
its own marking. The page shows the totals beside its live record. Results
days are not known here, so they count as any other day.

Prices come from Yahoo's public chart addresses: daily ones, and hourly ones
with the trades before the open, which go back 730 days. One request every 0.8
seconds, kept in FOLDER: a second run reads them from there. Asks no broker
and writes nothing but, with --write, src/scanner/next_green_tested.json.

Usage, from the repo root (about a minute):
  .venv/bin/python scripts/next_green_check.py FOLDER [--write]
"""

import json
import sys
import time
from bisect import bisect_left, bisect_right
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

sys.path.insert(0, ".")

import pandas as pd  # noqa: E402
import requests  # noqa: E402

from src.scanner import btc_open, map_record  # noqa: E402
from src.scanner import next_green as ng  # noqa: E402
from src.scanner import next_green_record as rec  # noqa: E402

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}?period1={}&period2={}&interval={}&includePrePost={}"
DAY = 86400


def read(folder: Path, sym: str, interval: str, days: int) -> dict:
    path = folder / f"{sym}_{interval}.json"
    if not path.exists():
        now = int(time.time())
        got = requests.get(CHART.format(sym, now - days * DAY, now, interval, "true" if interval == "1h" else "false"),
                           headers={"User-Agent": "stock-feed-reader/1.0"}, timeout=30)
        if got.status_code != 200:
            sys.exit(f"{sym}: HTTP {got.status_code}. Try again later.")
        path.write_text(got.text, encoding="utf-8")
        time.sleep(0.8)
    return json.loads(path.read_text(encoding="utf-8"))["chart"]["result"][0]


def daily(folder: Path, sym: str) -> pd.DataFrame:
    """Finished sessions, adjusted for splits and dividends as the app's are; "factor": the dividends' part."""
    x = read(folder, sym, "1d", 11 * 365)
    d = pd.DataFrame({**{k: x["indicators"]["quote"][0][k] for k in ("open", "high", "low", "close")}, "adj": x["indicators"]["adjclose"][0]["adjclose"]},
                     index=[datetime.fromtimestamp(s, rec.ET).date() for s in x["timestamp"]]).dropna(subset=["close"])
    d = d[(d["close"] > 0) & (d.index < datetime.now(rec.ET).date()) & ~d.index.duplicated(keep="last")]
    d["factor"] = d.pop("adj") / d["close"]
    for k in ("open", "high", "low", "close"):
        d[k] *= d["factor"]
    return d


def before_nine(folder: Path, sym: str) -> dict[date, float]:
    """The last price from 4:00 to 9:00 of each day: what the free feed gives at 9:15."""
    x = read(folder, sym, "1h", 729)
    out = {}
    for s, price in zip(x["timestamp"], x["indicators"]["quote"][0]["close"]):
        at = datetime.fromtimestamp(s, rec.ET)
        if price and rec.PRE_OPEN <= at.time() < dtime(9, 0):
            out[at.date()] = price
    return out


def run(folder: Path) -> tuple[dict, dict[int, dict], list[date]]:
    """The record's totals, those of each year on its own, and the sessions."""
    folder.mkdir(parents=True, exist_ok=True)
    bars, nine = {s: daily(folder, s) for s in ("SPY", *ng.TRACKED)}, {s: before_nine(folder, s) for s in ng.TRACKED}
    cal, kept, today = list(bars["SPY"].index), {}, {}
    for s in ng.FIRST_DAY:
        bars[s] = bars[s][bars[s].index >= date.fromisoformat(ng.FIRST_DAY[s])]
    at = {s: list(d.index) for s, d in bars.items()}

    def upto(symbols, as_of):
        return {s: bars[s].iloc[bisect_left(at[s], as_of - timedelta(days=rec.HISTORY_DAYS)):bisect_right(at[s], as_of)] for s in symbols}

    def after(day, count):
        """The sessions after a day; past the last one there is, the weekdays."""
        days = cal[bisect_right(cal, day):][:count]
        d = days[-1] if days else day
        while len(days) < count:
            d += timedelta(days=1)
            if d.weekday() < 5:
                days.append(d)
        return days

    # only where the prices, the calendar and the storage are: everything else is the app's own
    rec._load = lambda: json.loads(kept["state"]) if kept else None
    rec._save = lambda state, now: kept.update(state=json.dumps(state))
    rec._results, rec._bars, rec.sessions_after = lambda symbols, *a: dict.fromkeys(symbols), upto, after
    map_record.sessions = lambda now: cal[:bisect_right(cal, now.date())]
    btc_open._ext_trades = lambda symbols: today

    test = [d for d in cal if d >= min(min(x) for x in nine.values())]
    totals, years = {}, {}
    for i, day in enumerate([cal[cal.index(test[0]) - 1], *test]):
        before = cal[cal.index(day) - 1]
        today = {s: (nine[s][day] * float(bars[s]["factor"].get(before, 1.0)), datetime.combine(day, dtime(8, 59), tzinfo=rec.ET)) for s in ng.TRACKED if day in nine[s]}
        if i:
            rec.run_morning(datetime.combine(day, dtime(9, 26), tzinfo=rec.ET))
        rec.run_evening(datetime.combine(day, dtime(16, 30), tzinfo=rec.ET))
        now = json.loads(kept["state"])["totals"]
        years[day.year] = less(now, totals)
        if i + 1 < len(test) and test[i].year != day.year:
            totals = now
    return now, years, test


def less(a: dict, b: dict) -> dict:
    """The totals that came on top of earlier ones."""
    def sub(x, y):
        return [round(p - q, 5) for p, q in zip(x, y)]
    out: dict = {}
    for kind, events in a.items():
        for e, of in events.items():
            was = b.get(kind, {}).get(e, {"stocks": {}, "bins": [[0, 0, 0]] * 10})
            out.setdefault(kind, {})[e] = {"stocks": {s: sub(t, was["stocks"].get(s, [0] * 5)) for s, t in of["stocks"].items()},
                                           "bins": [sub(x, y) for x, y in zip(of["bins"], was["bins"])]}
    return out


def show(title: str, s: dict) -> None:
    print(title)
    for kind, events in s.items():
        print(f"  {kind:8}" + "; ".join(f"{e}: said {100 * x['said']:.1f}% came {100 * x['came']:.1f}%, {x['better']:+.1f}% (n {x['n']})" for e, x in events.items()))


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--write"]
    if len(args) != 1:
        sys.exit(__doc__)
    t0 = time.time()
    totals, years, test = run(Path(args[0]))
    everything = rec.summary(totals)
    show(f"{test[0]} to {test[-1]}, {len(test)} sessions, {len(ng.TRACKED)} stocks; the last figure: squared misses smaller than the usual share's", everything)
    for year, t in years.items():
        show(str(year), rec.summary(t))
    for sym in ("CLSK", "NVDA"):
        show(sym, rec.summary(totals, sym))
    for kind, events in everything.items():
        for e, x in events.items():
            print(f"  {kind} {e}: " + ", ".join(f"{100 * b['said']:.0f} -> {100 * b['came']:.0f} (n {b['n']})" for b in x["bins"]))
    if "--write" in sys.argv:
        out = {"version": rec.VERSION, "from": str(test[0]), "to": str(test[-1]), "sessions": len(test), "all": everything, "stocks": {s: rec.summary(totals, s) for s in ng.TRACKED}}
        rec.TESTED.write_text(json.dumps(out, separators=(",", ":")) + "\n", encoding="utf-8")
        print("written:", rec.TESTED)
    print(f"{time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
