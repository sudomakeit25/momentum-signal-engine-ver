"""Paper trading via Alpaca - execute trades directly from the app."""

import logging
import math

from config.settings import settings

logger = logging.getLogger("mse.trading")

ORDER_STATUSES = ("open", "closed", "all")
SIDES = ("buy", "sell")
TIMES_IN_FORCE = ("day", "gtc")


def _get_trading_client():
    """The Alpaca PAPER account, whatever ALPACA_BASE_URL says.

    Hard-coded on purpose. The shared factory in src.data.client picks the
    host from that setting ("paper" in the URL), so an emptied or mistyped URL
    would send the orders placed by hand here to the LIVE host, and the
    auto-trader's own check does not cover these functions. With paper=True
    the SDK uses its paper host; live keys can only be refused there."""
    from alpaca.trading.client import TradingClient
    return TradingClient(settings.alpaca_api_key, settings.alpaca_secret_key, paper=True)


def raw_positions(client=None) -> list[dict]:
    """Open positions as Alpaca's own JSON rows (numbers arrive as strings).

    Not the SDK's Position model: it checks `exchange` against a fixed list
    and rejects the WHOLE answer when one row carries a code it does not know
    (TXSE, the Texas Stock Exchange, from November 2026). One such holding hid
    every position and stopped the auto-trader's end-of-day close.

    Raises unless the answer is a list of rows that each have a symbol and a
    finite quantity: a caller must never act on part of an account."""
    rows = (client or _get_trading_client()).get("/positions")
    if not isinstance(rows, list):
        raise ValueError(f"positions: expected a list, got {type(rows).__name__}")
    for row in rows:
        if not isinstance(row, dict) or not row.get("symbol"):
            raise ValueError("positions: a row has no symbol")
        try:
            qty = float(row.get("qty"))
        except (TypeError, ValueError):
            qty = math.nan
        if not math.isfinite(qty):
            raise ValueError(f"positions: {row.get('symbol')} has no usable quantity")
    return rows


def _num(value) -> float:
    """A display number. Alpaca sends strings and leaves some fields empty."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return 0.0
    return n if math.isfinite(n) else 0.0


def get_positions(strict: bool = False) -> list[dict]:
    """Get all open positions. With `strict`, a failed read raises instead of
    answering an empty list: the Trading page took that list for "No open
    positions"."""
    try:
        return [
            {
                "symbol": p["symbol"],
                "qty": _num(p.get("qty")),
                "side": "long" if _num(p.get("qty")) > 0 else "short",
                "entry_price": _num(p.get("avg_entry_price")),
                "current_price": _num(p.get("current_price")),
                "market_value": _num(p.get("market_value")),
                "unrealized_pnl": _num(p.get("unrealized_pl")),
                "unrealized_pnl_pct": _num(p.get("unrealized_plpc")) * 100,
                "change_today": _num(p.get("change_today")) * 100,
            }
            for p in raw_positions()
        ]
    except Exception as e:
        logger.warning("Failed to get positions: %s", e)
        if strict:
            raise
        return []


def get_account_info(strict: bool = False) -> dict:
    """Get paper trading account info. With `strict`, a failed read raises
    instead of answering {}: the Trading page drew "$NaN" tiles from it."""
    try:
        client = _get_trading_client()
        account = client.get_account()
        return {
            "equity": float(account.equity),
            "buying_power": float(account.buying_power),
            "cash": float(account.cash),
            "portfolio_value": float(account.portfolio_value),
            "day_trade_count": account.daytrade_count,
            "pattern_day_trader": account.pattern_day_trader,
        }
    except Exception as e:
        logger.warning("Failed to get account: %s", e)
        if strict:
            raise
        return {}


def place_order(
    symbol: str,
    qty: float,
    side: str,
    order_type: str = "market",
    limit_price: float | None = None,
    stop_price: float | None = None,
    time_in_force: str = "day",
) -> dict:
    """Place a paper trade order. Returns {"error": ...} when it was not
    placed; "invalid" is set when the request itself was wrong."""
    from alpaca.trading.requests import MarketOrderRequest, LimitOrderRequest, StopLimitOrderRequest
    from alpaca.trading.enums import OrderSide, TimeInForce

    # Anything but an exact "buy" used to be sent as a SELL, which opens a
    # short when nothing is held, and anything but "day" as good-till-cancelled.
    side = str(side or "").strip().lower()
    time_in_force = str(time_in_force or "").strip().lower()
    if side not in SIDES:
        return {"error": "side must be buy or sell", "invalid": True}
    if time_in_force not in TIMES_IN_FORCE:
        return {"error": "time_in_force must be day or gtc", "invalid": True}
    if not str(symbol or "").strip():
        return {"error": "symbol is required", "invalid": True}
    try:
        qty = float(qty)
    except (TypeError, ValueError):
        qty = math.nan
    if not math.isfinite(qty) or qty <= 0:
        return {"error": "qty must be a positive number", "invalid": True}

    try:
        client = _get_trading_client()
        order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
        tif = TimeInForce.DAY if time_in_force == "day" else TimeInForce.GTC

        if order_type == "market":
            request = MarketOrderRequest(
                symbol=symbol.strip().upper(),
                qty=qty,
                side=order_side,
                time_in_force=tif,
            )
        elif order_type == "limit" and limit_price:
            request = LimitOrderRequest(
                symbol=symbol.strip().upper(),
                qty=qty,
                side=order_side,
                time_in_force=tif,
                limit_price=limit_price,
            )
        elif order_type == "stop_limit" and limit_price and stop_price:
            request = StopLimitOrderRequest(
                symbol=symbol.strip().upper(),
                qty=qty,
                side=order_side,
                time_in_force=tif,
                limit_price=limit_price,
                stop_price=stop_price,
            )
        else:
            return {"error": f"Invalid order type or missing prices: {order_type}", "invalid": True}

        order = client.submit_order(request)
        logger.info("Order placed: %s %s %s @ %s", side, qty, symbol, order_type)

        return {
            "order_id": str(order.id),
            "symbol": order.symbol,
            "side": order.side.value,
            "qty": str(order.qty),
            "type": order.type.value,
            "status": order.status.value,
            "submitted_at": order.submitted_at.isoformat() if order.submitted_at else None,
        }
    except Exception as e:
        logger.warning("Order failed: %s", e)
        return {"error": str(e)}


def close_position(symbol: str) -> dict:
    """Close an open position."""
    try:
        client = _get_trading_client()
        client.close_position(symbol.upper())
        logger.info("Position closed: %s", symbol)
        return {"status": "closed", "symbol": symbol.upper()}
    except Exception as e:
        logger.warning("Close position failed: %s", e)
        return {"error": str(e)}


def get_orders(status: str = "open", limit: int = 20, strict: bool = False) -> list[dict]:
    """Recent orders: "open", "closed" or "all". Raises ValueError for any
    other status. With `strict`, a failed read raises instead of answering
    an empty list."""
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    status = str(status or "").strip().lower()
    if status not in ORDER_STATUSES:
        raise ValueError("status must be open, closed or all")
    try:
        client = _get_trading_client()
        # A request object, not a dict: the SDK calls to_request_fields() on
        # it, so a dict raised and this list was always empty.
        orders = client.get_orders(GetOrdersRequest(status=QueryOrderStatus(status), limit=limit))
        return [
            {
                "order_id": str(o.id),
                "symbol": o.symbol,
                "side": o.side.value,
                "qty": str(o.qty) if o.qty is not None else "",      # an order sized in dollars has none
                "filled_qty": str(o.filled_qty) if o.filled_qty else "0",
                "type": o.type.value,
                "status": o.status.value,
                "limit_price": str(o.limit_price) if o.limit_price else None,
                "stop_price": str(o.stop_price) if o.stop_price else None,
                "filled_avg_price": str(o.filled_avg_price) if o.filled_avg_price else None,
                "submitted_at": o.submitted_at.isoformat() if o.submitted_at else None,
                "filled_at": o.filled_at.isoformat() if o.filled_at else None,
            }
            for o in orders
        ]
    except Exception as e:
        logger.warning("Failed to get orders: %s", e)
        if strict:
            raise
        return []


def cancel_order(order_id: str) -> dict:
    """Cancel an open order."""
    try:
        client = _get_trading_client()
        client.cancel_order_by_id(order_id)
        return {"status": "cancelled", "order_id": order_id}
    except Exception as e:
        logger.warning("Cancel order failed: %s", e)
        return {"error": str(e)}
