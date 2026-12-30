"""The dates that move the whole market: the Fed's decisions and minutes, and
the reports on jobs, prices, retail sales and growth.

Taken on 2026-12-30 from the official schedules,
  https://www.whitehouse.gov/wp-content/uploads/2026/10/FY2027-PFEI.pdf          the reports of 2027
  https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm  the Fed's meetings of 2027
and compared with the calendars of the BEA, the Census Bureau and the BLS.
They stand here, and are not asked for, because the BLS, whose jobs and
inflation reports matter most, answers programs with 403.

A government shutdown can move a date, as in 2025 and 2026: change it here.
The schedules of 2028 come out in the autumn of 2027. Until they are added,
the news line says from December 2027 on that they are missing (KNOWN_UNTIL).
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
KNOWN_UNTIL = date(2027, 12, 31)


class MarketDate(NamedTuple):
    at: datetime            # New York time
    title: str
    url: str                # the official page that has the result


_REPORT, _FED = time(8, 30), time(14, 0)
_FED_PAGE = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
# What it is about ({}: the month before its release), its page, and the days
# of its release, January to December 2027.
_REPORTS_2027 = (
    ("Jobs report for {}", "https://www.bls.gov/news.release/empsit.nr0.htm", (8, 5, 5, 2, 7, 4, 2, 6, 3, 8, 5, 3)),
    ("Inflation report (CPI) for {}", "https://www.bls.gov/news.release/cpi.nr0.htm", (13, 11, 10, 13, 12, 10, 14, 11, 14, 14, 10, 10)),
    ("Producer prices (PPI) for {}", "https://www.bls.gov/news.release/ppi.nr0.htm", (14, 12, 12, 14, 13, 11, 15, 10, 10, 15, 12, 15)),
    ("Retail sales for {}", "https://www.census.gov/retail/sales.html", (15, 17, 16, 16, 14, 16, 16, 16, 16, 15, 16, 15)),
    ("GDP and PCE inflation", "https://www.bea.gov/news/glance", (28, 25, 31, 29, 27, 25, 29, 25, 30, 28, 24, 22)),
)
# The second day of each meeting that ends with a decision. The one of October
# 26-27, 2027 is about strategy and has none.
_DECISIONS = (date(2026, 12, 9), date(2027, 1, 27), date(2027, 3, 17), date(2027, 4, 28), date(2027, 6, 9),
              date(2027, 7, 28), date(2027, 9, 15), date(2027, 11, 17))
_MINUTES_AFTER = timedelta(days=21)         # "three weeks after the date of the policy decision"


def _all() -> tuple[MarketDate, ...]:
    out = [MarketDate(datetime.combine(date(2027, month, day), _REPORT, ET), title.format(calendar.month_name[(month - 2) % 12 + 1]), url)
           for title, url, days in _REPORTS_2027 for month, day in enumerate(days, 1)]
    for d in _DECISIONS:
        out.append(MarketDate(datetime.combine(d, _FED, ET), "Fed interest rate decision", _FED_PAGE))
        out.append(MarketDate(datetime.combine(d + _MINUTES_AFTER, _FED, ET), f"Fed minutes of the {d:%B} {d.day - 1}-{d.day} meeting", _FED_PAGE))
    return tuple(sorted(out))


DATES = _all()              # oldest first
