"""Replay recent sessions to choose the chop score's Choppy thresholds.

For every stock in the intraday universe (plus the crypto miners) over the
last few weeks of 5-minute bars: each time the close breaks the prior 60
minutes' high (or low), between 10:30 and 15:15, record the chop readings
just before (src/scanner/chop.py, same code as live) and what followed in
the next 30 minutes: did price close back through the breakout level
(failed), and the move from the breakout close (signed with the breakout).
One breakout per stock per 30 minutes. Read-only.

Usage (repo root): scripts/chop_replay.py [calendar_days]   default 30
"""
import sys

sys.path.insert(0, ".")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit  # noqa: E402

from src.data import client  # noqa: E402
from src.scanner import chop  # noqa: E402

AHEAD = 6           # bars: 30 minutes
COOLDOWN = 6


def universe() -> list[str]:
    from src.scanner import intraday_movers as m
    from src.scanner.spike_reversal import EXTRA_GROUPS
    syms = m._intraday_universe(None) + list(EXTRA_GROUPS["crypto_miners"])
    return [s for s in dict.fromkeys(syms) if s.isalpha()]


def events_for(df: pd.DataFrame) -> list[dict]:
    out = []
    df = df.copy()
    idx = pd.to_datetime(df.index)
    df.index = (idx.tz_localize("UTC") if idx.tz is None else idx).tz_convert(chop.ET)
    for day in sorted(set(df.index.date)):
        ses = chop.session_frame(df, day)
        if len(ses) < 40:
            continue
        f = chop.chop_frame(ses)
        h, lo, c = ses["high"].to_numpy(), ses["low"].to_numpy(), ses["close"].to_numpy()
        times = ses.index
        last = -99
        for t in range(chop.WINDOW, len(ses) - AHEAD):
            if t - last < COOLDOWN:
                continue
            tt = times[t].time()
            if not (pd.Timestamp("10:30").time() <= tt <= pd.Timestamp("15:15").time()):
                continue
            hi12, lo12 = h[t - chop.WINDOW:t].max(), lo[t - chop.WINDOW:t].min()
            side = 1 if c[t] > hi12 else -1 if c[t] < lo12 else 0
            if not side:
                continue
            level = hi12 if side == 1 else lo12
            nxt = c[t + 1:t + 1 + AHEAD]
            failed = bool((nxt < level).any()) if side == 1 else bool((nxt > level).any())
            fwd = (c[t + AHEAD] / c[t] - 1) * 100 * side
            row = f.iloc[t]
            out.append({"day": day, "price": c[t], "side": side, "failed": failed, "fwd": fwd,
                        "eff": row["efficiency"], "crosses": row["vwap_crosses"], "spike": row["spike"]})
            last = t
    return out


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    syms = universe()
    rows = []
    for i in range(0, len(syms), 20):
        chunk = syms[i:i + 20]
        bars = client.get_multi_bars(chunk, timeframe=TimeFrame(5, TimeFrameUnit.Minute), days=days)
        for s in chunk:
            df = bars.get(s)
            if df is not None and not df.empty:
                for e in events_for(df):
                    rows.append({"symbol": s, **e})
    ev = pd.DataFrame(rows).dropna(subset=["eff", "crosses", "spike"])
    ev["spike"] = ev["spike"].replace(np.inf, 99)
    n_days = ev["day"].nunique()
    print(f"{len(ev)} breakouts, {ev['symbol'].nunique()} stocks, {n_days} sessions "
          f"({min(ev['day'])} to {max(ev['day'])})")
    print(f"all breakouts: failed {ev['failed'].mean()*100:.1f}%, next 30 min {ev['fwd'].mean():+.3f}%\n")

    def show(label, mask):
        a, b = ev[mask], ev[~mask]
        if len(a) < 30:
            print(f"  {label:<38} too few ({len(a)})")
            return
        print(f"  {label:<38} share {mask.mean()*100:5.1f}% | failed {a['failed'].mean()*100:5.1f}% vs {b['failed'].mean()*100:5.1f}% "
              f"| next 30 min {a['fwd'].mean():+.3f}% vs {b['fwd'].mean():+.3f}%")

    print("efficiency (last 60 min):")
    for lo_, hi_ in ((0, .15), (.15, .25), (.25, .35), (.35, .5), (.5, .7), (.7, 1.01)):
        show(f"{lo_:.2f} to {hi_:.2f}", (ev["eff"] >= lo_) & (ev["eff"] < hi_))
    print("VWAP crosses (last 60 min):")
    for k in (0, 1, 2, 3, 4):
        show(f"{k}", ev["crosses"] == k)
    show("5 or more", ev["crosses"] >= 5)
    print("spike ratio (largest bar / median bar, last 60 min):")
    for lo_, hi_ in ((0, 2), (2, 3), (3, 4), (4, 6), (6, 100)):
        show(f"{lo_} to {hi_}", (ev["spike"] >= lo_) & (ev["spike"] < hi_))
    print("candidate rules:")
    for e_ in (0.2, 0.25, 0.3, 0.35):
        for k in (2, 3, 4):
            show(f"eff <= {e_} and crosses >= {k}", (ev["eff"] <= e_) & (ev["crosses"] >= k))
    for s_ in (3.0, 4.0, 5.0, 6.0):
        show(f"spike >= {s_}", ev["spike"] >= s_)
    for e_, k, s_ in ((0.25, 3, 4.0), (0.3, 3, 4.0), (0.25, 3, 5.0), (0.3, 2, 5.0)):
        show(f"(eff<={e_} & crosses>={k}) or spike>={s_}",
             ((ev["eff"] <= e_) & (ev["crosses"] >= k)) | (ev["spike"] >= s_))
    show(f"current rule: efficiency <= {chop.CHOPPY_MAX_EFFICIENCY}", ev["eff"] <= chop.CHOPPY_MAX_EFFICIENCY)
    print("by price, current rule:")
    flag = ev["eff"] <= chop.CHOPPY_MAX_EFFICIENCY
    for label, m in (("under $10", ev["price"] < 10), ("$10 and over", ev["price"] >= 10)):
        sub = ev[m]; fl = flag[m]
        if len(sub):
            print(f"  {label:<14} {len(sub)} breakouts, flagged {fl.mean()*100:.1f}% | failed {sub[fl]['failed'].mean()*100:.1f}% flagged vs "
                  f"{sub[~fl]['failed'].mean()*100:.1f}% not")


if __name__ == "__main__":
    main()
