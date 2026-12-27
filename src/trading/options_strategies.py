"""Options Strategy Builder: what a strategy makes or loses at expiration.

The strikes lie at a distance from the stock's price, on round steps. The
premiums are estimates, not quotes (Black-Scholes, without interest or
dividends, from the days and the volatility given); the page says so.
"""

import math
from dataclasses import dataclass


@dataclass
class OptionLeg:
    type: str  # "call" | "put"
    strike: float
    premium: float
    side: str  # "buy" | "sell"


SHARES = 100  # in one contract

# strike_offset: how far the strike is from the stock's price, in percent of it.
STRATEGIES = {
    "long_call": {
        "name": "Long Call",
        "description": "Bullish bet with limited downside",
        "legs": [{"type": "call", "side": "buy", "strike_offset": 0}],
    },
    "long_put": {
        "name": "Long Put",
        "description": "Bearish bet with limited downside",
        "legs": [{"type": "put", "side": "buy", "strike_offset": 0}],
    },
    "covered_call": {
        "name": "Covered Call",
        "description": "Own shares + sell call for income",
        "legs": [{"type": "call", "side": "sell", "strike_offset": 5}],
        "shares": 100,
    },
    "protective_put": {
        "name": "Protective Put",
        "description": "Own shares + buy put for protection",
        "legs": [{"type": "put", "side": "buy", "strike_offset": -5}],
        "shares": 100,
    },
    "bull_call_spread": {
        "name": "Bull Call Spread",
        "description": "Buy lower call, sell higher call (bullish, limited risk)",
        "legs": [
            {"type": "call", "side": "buy", "strike_offset": 0},
            {"type": "call", "side": "sell", "strike_offset": 10},
        ],
    },
    "bear_put_spread": {
        "name": "Bear Put Spread",
        "description": "Buy higher put, sell lower put (bearish, limited risk)",
        "legs": [
            {"type": "put", "side": "buy", "strike_offset": 0},
            {"type": "put", "side": "sell", "strike_offset": -10},
        ],
    },
    "straddle": {
        "name": "Long Straddle",
        "description": "Buy call + put at same strike (bet on big move either way)",
        "legs": [
            {"type": "call", "side": "buy", "strike_offset": 0},
            {"type": "put", "side": "buy", "strike_offset": 0},
        ],
    },
    "strangle": {
        "name": "Long Strangle",
        "description": "Buy OTM call + OTM put (cheaper straddle)",
        "legs": [
            {"type": "call", "side": "buy", "strike_offset": 5},
            {"type": "put", "side": "buy", "strike_offset": -5},
        ],
    },
    "iron_condor": {
        "name": "Iron Condor",
        "description": "Sell OTM call spread + put spread (bet on low volatility)",
        "legs": [
            {"type": "put", "side": "buy", "strike_offset": -15},
            {"type": "put", "side": "sell", "strike_offset": -5},
            {"type": "call", "side": "sell", "strike_offset": 5},
            {"type": "call", "side": "buy", "strike_offset": 15},
        ],
    },
}


def build_strategy(strategy_key: str, stock_price: float, days: int = 45, volatility: float = 40) -> dict:
    """The strategy at this price of the stock: its legs, what it makes at most
    and at least (None: no limit), and where it breaks even.

    `days` to expiration, `volatility` in percent a year.
    """
    template = STRATEGIES.get(strategy_key)
    if not template:
        return {"error": f"Unknown strategy: {strategy_key}"}

    legs = []
    for leg in template["legs"]:
        strike = _strike(stock_price, leg["strike_offset"])
        legs.append(OptionLeg(leg["type"], strike, _premium(stock_price, strike, leg["type"], days, volatility), leg["side"]))
    shares = template.get("shares", 0)

    max_profit, max_loss, breakevens = _limits(legs, shares, stock_price)
    turns = [leg.strike for leg in legs] + breakevens + [stock_price]
    low, high = min(turns) * 0.8, max(turns) * 1.2
    prices = sorted({low + i * (high - low) / 50 for i in range(51)} | set(turns))      # every corner, every zero and today's price are drawn

    return {
        "strategy": template["name"],
        "description": template["description"],
        "stock_price": stock_price,
        "days": days,
        "volatility": volatility,
        "legs": [
            {
                "type": leg.type,
                "strike": leg.strike,
                "premium": leg.premium,
                "side": leg.side,
            }
            for leg in legs
        ],
        "shares": shares,
        "net_premium": round(sum(leg.premium * SHARES * (1 if leg.side == "sell" else -1) for leg in legs), 2),
        "max_profit": max_profit,
        "max_loss": max_loss,
        "breakevens": [round(x, 2) for x in breakevens],
        "pnl_data": [{"price": round(x, 4), "pnl": round(_pnl(x, legs, shares, stock_price), 2)} for x in prices],
    }


def _strike(stock_price: float, offset: float) -> float:
    """On a round step (1, 2.5 or 5 and their tenths and so on, 5 at most) that
    is never more than 5% of the price, so no two offsets meet at one strike."""
    most = stock_price * 0.05
    ten = 10.0 ** math.floor(math.log10(most))
    step = min(5.0, next(n * ten for n in (5, 2.5, 1) if n * ten <= most * (1 + 1e-9)))
    return round(math.floor(stock_price * (1 + offset / 100) / step + 0.5) * step, 6)


def _premium(stock_price: float, strike: float, opt_type: str, days: int, volatility: float) -> float:
    """Black-Scholes without interest or dividends, to the cent and at least one."""
    def normal(x: float) -> float:
        return (1 + math.erf(x / math.sqrt(2))) / 2

    move = volatility / 100 * math.sqrt(days / 365)
    d = math.log(stock_price / strike) / move + move / 2
    call = stock_price * normal(d) - strike * normal(d - move)
    return round(max(call if opt_type == "call" else call - stock_price + strike, 0.01), 2)


def _pnl(price: float, legs: list[OptionLeg], shares: int, entry_price: float) -> float:
    """What it has made with the stock at `price` at expiration."""
    pnl = (price - entry_price) * shares
    for leg in legs:
        worth = max(price - leg.strike if leg.type == "call" else leg.strike - price, 0)
        pnl += (worth - leg.premium) * SHARES * (1 if leg.side == "buy" else -1)
    return pnl


def _limits(legs: list[OptionLeg], shares: int, entry_price: float) -> tuple[float | None, float | None, list[float]]:
    """The most it can make and lose (None: no limit) and where it breaks even.

    The result runs in straight lines from a stock at zero to the lowest
    strike, from strike to strike, and on without end from the last one.
    """
    points = [0.0, *sorted({leg.strike for leg in legs})]
    results = [round(_pnl(x, legs, shares, entry_price), 6) for x in points]
    beyond = shares + sum(SHARES * (1 if leg.side == "buy" else -1) for leg in legs if leg.type == "call")  # for each dollar more
    even = [x for x, pnl in zip(points, results) if pnl == 0 and x > 0]
    for i in range(1, len(points)):
        a, b = results[i - 1], results[i]
        if a * b < 0:
            even.append(points[i - 1] + (points[i] - points[i - 1]) * a / (a - b))
    if results[-1] * beyond < 0:
        even.append(points[-1] - results[-1] / beyond)
    return (
        None if beyond > 0 else round(max(results), 2),
        None if beyond < 0 else round(min(results), 2),
        sorted(even),
    )


def list_strategies() -> list[dict]:
    """List all available strategies."""
    return [
        {"key": k, "name": v["name"], "description": v["description"], "legs": len(v["legs"])}
        for k, v in STRATEGIES.items()
    ]
