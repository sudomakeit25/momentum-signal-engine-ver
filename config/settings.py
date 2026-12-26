from pydantic import field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    alpaca_api_key: str = ""
    alpaca_secret_key: str = ""
    alpaca_base_url: str = "https://paper-api.alpaca.markets"

    # CORS
    cors_origins: str = "http://localhost:3000"

    # Cache
    cache_dir: str = ".cache"
    cache_ttl_minutes: int = 15

    # Tonight's overnight picks: what one trade costs, in basis points (0.01%),
    # on each buy at the close and each sell at the open: half the spread,
    # slippage and fees. The picks show each average night and record after
    # two of these. Market-on-close and market-on-open orders trade at the
    # auction prices, so liquid stocks can cost less; thin ones more.
    overnight_cost_bp: float = 2.0

    @field_validator("overnight_cost_bp", mode="before")
    @classmethod
    def _cost_bp_or_default(cls, v):
        """A blank, non-numeric or out-of-range value means the default (2),
        never a server that fails to start."""
        try:
            bp = float(v)
        except (TypeError, ValueError):
            return 2.0
        return bp if 0 <= bp <= 100 else 2.0              # NaN and infinity fail this too

    # Scanner defaults
    scan_min_price: float = 5.0
    scan_max_price: float = 500.0
    scan_min_volume: int = 500_000
    scan_top_n: int = 20

    # Risk defaults
    default_risk_pct: float = 2.0
    min_rr_ratio: float = 2.0

    # Intraday movers screener defaults (0.5-1% scalp framework)
    intraday_min_price: float = 20.0          # tighter spreads above $20
    intraday_min_avg_volume: int = 2_000_000  # 20-day average daily volume
    intraday_min_change_pct: float = 2.0      # |today's % change| — movement begets movement
    intraday_min_rvol: float = 1.5            # time-adjusted relative volume
    intraday_max_spread_pct: float = 0.1      # spread + slippage must stay < 0.1%
    intraday_min_rr: float = 1.5              # checklist: risk/reward at least 1:1.5
    intraday_box_bars: int = 8                # 8 x 5min = 40 min consolidation box
    intraday_top_n: int = 25
    # Add today's most active stocks (Alpaca's free screener, by number of
    # trades) to the movers screen's universe, on top of the watchlist and
    # the daily scan's top names. The screen's own filters still apply.
    intraday_include_most_active: bool = True
    intraday_most_active_top: int = 100       # 1-100 (Alpaca's limit)
    # Forming-setup watches (alert before the trigger, with levels)
    intraday_box_min_day_range_mult: float = 2.2  # box must follow a real move
    intraday_watch_box_atr_frac: float = 0.12     # watch box height <= this share of ATR%
    intraday_watch_box_max_pct: float = 1.0       # and never taller than this % of price
    intraday_watch_min_prior_bars: int = 12       # 1h of session before the box (skip the opening range)
    intraday_vwap_near_pct: float = 0.15          # "at VWAP" threshold
    intraday_vwap_far_pct: float = 0.60           # must have been this far away earlier

    # Auto-trader: turns confirmed intraday setups into Alpaca PAPER bracket
    # orders. Master switch is off by default and can only be turned on
    # here (env var AUTO_TRADE_ENABLED); the API can pause it, never enable it.
    auto_trade_enabled: bool = False
    auto_trade_risk_per_trade_usd: float = 50.0    # dollars lost if the stop fills
    auto_trade_max_position_usd: float = 5000.0    # cap on position value
    auto_trade_max_trades_per_day: int = 5
    auto_trade_max_open_positions: int = 3
    auto_trade_daily_loss_limit_usd: float = 150.0  # account day P&L at which it halts
    auto_trade_allow_shorts: bool = False
    auto_trade_min_confidence: float = 0.6
    auto_trade_max_chase_frac: float = 0.25        # live price may drift this share of risk past entry
    auto_trade_min_rr_at_quote: float = 1.2        # reward:risk recomputed at the live quote
    auto_trade_min_stop_buffer_pct: float = 0.1    # price must be at least this % of itself away from the stop
    # Trading safety (src/scanner/chop.py, src/trading/auto_trader.py)
    auto_trade_skip_choppy: bool = True            # no paper entry on a Choppy tape (chop score 85+)
    alerts_skip_choppy: bool = True                # no setup or pattern alert on a Choppy tape
    auto_trade_limit_buffer_risk_frac: float = 0.10  # entry limit: this share of the stop distance past the quote
    auto_trade_limit_buffer_max_pct: float = 0.30    # ... but at most this % of the price
    auto_trade_entry_ttl_seconds: int = 180         # cancel an entry limit not filled within this long
    auto_trade_min_stop_atr_frac: float = 0.25      # stop at least this share of the daily ATR away
    auto_trade_low_price_usd: float = 10.0          # below this price ...
    auto_trade_low_price_max_position_usd: float = 1500.0  # ... positions are capped at this value
    auto_trade_require_earnings_check: bool = True  # no trade if the earnings calendar could not be read
    auto_trade_require_persistent_store: bool = True  # refuse to run without Redis (pause/halt must survive restarts)
    auto_trade_resume_key: str = ""                # secret (16+ chars) needed to resume a paused bot via the API
    auto_trade_last_entry_et: str = "15:30"        # no new entries from this time
    auto_trade_flatten_et: str = "15:45"           # close the bot's positions from this time

    # Keep-alive: a host that sleeps when idle (Render free plan) stops every
    # background loop. On weekdays inside this New York time window the app
    # requests its own public address so the host stays awake. It cannot
    # wake a sleeping host; the web app's /api/wake does that (frontend/vercel.json).
    keep_alive_enabled: bool = True
    keep_alive_url: str = ""                 # blank = RENDER_EXTERNAL_URL (set by Render); no address = off
    keep_alive_start_et: str = "04:00"       # pre-market data starts at 4:00
    keep_alive_end_et: str = "16:45"         # after the close, the 15:45 auto-trader flatten and the map record (about 16:25-16:40)
    keep_alive_interval_seconds: int = 300   # the host sleeps after 15 idle minutes

    # Pre-load the Stock Screener page's Yahoo Finance data at startup and on
    # every refresh cycle. Off: on the 512 MB host it held about 110 MB, and
    # Yahoo often refuses the host anyway. The page still loads on demand.
    profile_warmup_enabled: bool = False

    # Telegram status messages (sent only when Telegram is set up):
    # a morning check before the open, and a notice when the server restarts
    # while it is supposed to be awake (weekdays inside the keep-alive window).
    heartbeat_enabled: bool = True
    heartbeat_et: str = "09:25"             # New York time, weekdays that are trading days
    restart_notice_enabled: bool = True

    # Secret (16+ characters) needed to change alert settings or send test
    # messages through the API. Without it those requests are refused, and the
    # saved phone number and webhook address are shown only partly.
    settings_key: str = ""

    # Telegram alerts (bot over HTTPS; works where outbound email ports are
    # blocked). Kept in the environment, not in the saved notification
    # config, because that config is readable through a public endpoint.
    telegram_bot_token: str = ""   # from @BotFather
    telegram_chat_id: str = ""     # the chat the bot sends to

    # Twilio SMS
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""  # e.g. "+15551234567"

    # Email-to-SMS gateway (free alternative to Twilio)
    smtp_email: str = ""  # e.g. "yourname@gmail.com"
    smtp_password: str = ""  # Gmail app password (not your login password)
    # Email-to-SMS over HTTPS, for hosts that block outbound email ports
    # (Render's free plan). When BREVO_API_KEY is set, gateway texts go
    # through Brevo's transactional email API instead of SMTP. The sender
    # must be verified in Brevo; blank uses SMTP_EMAIL.
    brevo_api_key: str = ""
    brevo_sender_email: str = ""

    # Probability map alerts (src/notifications/map_alerts.py): evening
    # digest, price levels, big-open and volatility-shift alerts, sent to
    # Telegram and SMS when auto alerts are on (Notifications page).
    map_alerts_enabled: bool = True
    map_alert_symbols: str = ""          # extra tickers besides CLSK, RIOT, MARA, NVDA, AVGO, TSLA
    map_open_alert_ratio: float = 2.0    # 10%-close odds from the open at least this many times usual
    map_vol_shift_ratio: float = 1.5     # moving this many times its usual (or 1/x as much)

    # Alerts on company filings with the SEC and on trading halts
    # (src/notifications/event_alerts.py): CLSK, the coin stocks, the map's
    # six and the watchlist. Sent to Telegram when auto alerts are on.
    event_alerts_enabled: bool = True

    # One Telegram message before the open with what the app's pages say about
    # the day (src/notifications/morning_message.py). New York time, from 04:00
    # to 09:25 (another time is taken as 08:30); trading days, while auto
    # alerts are on.
    morning_message_enabled: bool = True
    morning_message_et: str = "08:30"

    # Upstash Redis (persistent config storage)
    upstash_redis_rest_url: str = ""
    upstash_redis_rest_token: str = ""

    # Polygon.io (Options Flow)
    polygon_api_key: str = ""

    # Financial Modeling Prep (Earnings)
    fmp_api_key: str = ""

    # Auth
    jwt_secret: str = "mse-default-secret-change-in-production"
    jwt_expiry_hours: int = 72

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
