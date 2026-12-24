"""Simple event-driven backtester."""

from datetime import datetime

import pandas as pd

from src.data.models import BacktestResult, Signal, SignalAction
from src.signals.generator import generate_signals
from src.signals.indicators import add_all_indicators


def run_backtest(
    df: pd.DataFrame,
    symbol: str,
    initial_capital: float = 100_000,
    risk_pct: float = 2.0,
) -> BacktestResult:
    """Run a simple backtest over historical data.

    Walks forward through the data, generating signals and simulating trades.

    Args:
        df: DataFrame with OHLCV data.
        symbol: Ticker symbol.
        initial_capital: Starting capital.
        risk_pct: Risk per trade as percentage.

    Returns:
        BacktestResult with performance stats and trade log.
    """
    if len(df) < MIN_BARS:
        return _empty_result(symbol, df)

    capital = initial_capital
    peak_capital = initial_capital
    max_drawdown = 0.0
    trades: list[dict] = []
    position: dict | None = None

    # Walk forward starting from bar 50 (need indicator warmup)
    for i in range(50, len(df)):
        window = df.iloc[: i + 1].copy()
        bar = df.iloc[i]
        bar_time = df.index[i]

        # Check exit conditions first
        if position is not None:
            exit_price = _check_exit(bar, position)
            if exit_price is not None:
                pnl = (exit_price - position["entry"]) * position["shares"]
                capital += pnl
                peak_capital = max(peak_capital, capital)
                drawdown = (peak_capital - capital) / peak_capital
                max_drawdown = max(max_drawdown, drawdown)

                trades.append(
                    {
                        "symbol": symbol,
                        "entry_date": str(position["entry_date"]),
                        "exit_date": str(bar_time),
                        "entry_price": position["entry"],
                        "exit_price": round(exit_price, 2),
                        "shares": position["shares"],
                        "pnl": round(pnl, 2),
                        "return_pct": round(
                            (exit_price / position["entry"] - 1) * 100, 2
                        ),
                    }
                )
                position = None

        # Check entry conditions
        if position is None:
            signals = generate_signals(window, symbol)
            buy_signals = [s for s in signals if s.action == SignalAction.BUY]
            if buy_signals:
                # Take the highest confidence buy signal
                best = max(buy_signals, key=lambda s: s.confidence)
                dollar_risk = capital * (risk_pct / 100)
                risk_per_share = abs(best.entry - best.stop_loss)
                if risk_per_share > 0 and best.entry > 0:
                    # No more shares than the capital buys: with a tight stop
                    # the risk rule alone bought $106,401 of stock on $100,000.
                    shares = min(int(dollar_risk / risk_per_share), int(capital / best.entry))
                    if shares > 0:
                        position = {
                            "entry": best.entry,
                            "stop_loss": best.stop_loss,
                            "target": best.target,
                            "shares": shares,
                            "entry_date": bar_time,
                        }

    # Close any open position at the end
    if position is not None:
        last_price = df["close"].iloc[-1]
        pnl = (last_price - position["entry"]) * position["shares"]
        capital += pnl
        trades.append(
            {
                "symbol": symbol,
                "entry_date": str(position["entry_date"]),
                "exit_date": str(df.index[-1]),
                "entry_price": position["entry"],
                "exit_price": round(last_price, 2),
                "shares": position["shares"],
                "pnl": round(pnl, 2),
                "return_pct": round(
                    (last_price / position["entry"] - 1) * 100, 2
                ),
            }
        )

    # Compute stats
    winning = [t for t in trades if t["pnl"] > 0]
    losing = [t for t in trades if t["pnl"] <= 0]
    total = len(trades)
    win_rate = len(winning) / total if total > 0 else 0

    avg_win = sum(t["pnl"] for t in winning) / len(winning) if winning else 0
    avg_loss = abs(sum(t["pnl"] for t in losing) / len(losing)) if losing else 0
    avg_rr = avg_win / avg_loss if avg_loss > 0 else 0

    total_return = ((capital - initial_capital) / initial_capital) * 100

    return BacktestResult(
        strategy="momentum",
        start_date=df.index[50].to_pydatetime()
        if hasattr(df.index[50], "to_pydatetime")
        else df.index[50],
        end_date=df.index[-1].to_pydatetime()
        if hasattr(df.index[-1], "to_pydatetime")
        else df.index[-1],
        total_trades=total,
        winning_trades=len(winning),
        losing_trades=len(losing),
        win_rate=round(win_rate, 4),
        avg_rr=round(avg_rr, 2),
        total_return_pct=round(total_return, 2),
        max_drawdown_pct=round(max_drawdown * 100, 2),
        trades=trades,
    )


def _open_of(bar: pd.Series) -> float | None:
    """The bar's open, when it has a usable one."""
    try:
        value = float(bar["open"])
    except (KeyError, TypeError, ValueError):
        return None
    return value if value == value and value > 0 else None


def _check_exit(bar: pd.Series, position: dict) -> float | None:
    """Check if exit conditions are met for the current bar.

    Returns exit price if triggered, None otherwise. A bar that opens beyond
    a level is filled at its open, which is where the order would trade: a
    gap down through the stop sells at the open, not at the stop (a 30% gap
    was booked as the planned loss of $2,000 where the open gave $31,093),
    and a gap up through the target sells at the open.
    """
    open_ = _open_of(bar)

    # Opened beyond a level: the order fills at the open, whatever the bar
    # does afterwards (an open over the target that later trades under the
    # stop sold at the open, it was not stopped).
    if open_ is not None and (open_ <= position["stop_loss"] or open_ >= position["target"]):
        return open_

    # Stop loss hit
    if bar["low"] <= position["stop_loss"]:
        return position["stop_loss"]

    # Target hit
    if bar["high"] >= position["target"]:
        return position["target"]

    return None


MIN_BARS = 100      # bars a backtest needs: 50 of warm-up and something to walk through
MIN_CALENDAR_DAYS = 152     # calendar days that always hold MIN_BARS sessions (146 can hold only 97)


def _empty_result(symbol: str, df: pd.DataFrame) -> BacktestResult:
    """Return an empty backtest result when insufficient data, saying so."""
    now = datetime.now()
    bars = 0 if df is None else len(df)
    return BacktestResult(
        note=(f"No price history came back for {symbol}. Check the ticker." if bars == 0 else
              f"Not enough price history for {symbol}: {bars} daily bars, and the backtest needs {MIN_BARS} "
              f"(ask for at least {MIN_CALENDAR_DAYS} days)."),
        strategy="momentum",
        start_date=now,
        end_date=now,
        total_trades=0,
        winning_trades=0,
        losing_trades=0,
        win_rate=0,
        avg_rr=0,
        total_return_pct=0,
        max_drawdown_pct=0,
        trades=[],
    )
