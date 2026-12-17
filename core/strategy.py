"""
Money Bot strategy: the rules that decide when to trade.

Every broker shares exactly the same decisions:
  * a short dip (or, for shorts, a short bounce) inside a 2-hour trend
  * a market-mood score out of 3 (SPY since the open, SPY right now, breadth)
  * a 0-100 confidence score for every possible trade (now with an optional
    news nudge)
  * stops and targets sized to each share's normal hourly movement
  * the "banking ratchet" that locks away part of every new high
  * 24/5 trading hours with a nightly pause and a US holiday calendar
Nothing in this file talks to a broker. That's the engine's job.
"""
import datetime as dt
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
UK = ZoneInfo("Europe/London")

SYMBOLS = [
    # Big tech
    "NVDA", "AAPL", "MSFT", "AMZN", "META", "GOOGL", "TSLA", "NFLX", "AVGO",
    # Chips
    "AMD", "INTC", "MU", "QCOM", "MRVL", "SMCI",
    # Software and internet
    "PLTR", "ORCL", "CRM", "ADBE", "UBER", "ABNB", "SHOP", "PANW", "CRWD", "COIN",
    # Banks and payments
    "JPM", "BAC", "PYPL",
    # Energy
    "XOM", "CVX",
    # Shops, consumer and travel
    "WMT", "COST", "NKE", "SBUX", "DIS", "BA",
    # Healthcare
    "LLY", "UNH",
    # Whole-market funds
    "QQQ", "SPY",
]

# Used to judge the whole market's mood. Leave as SPY (tracks the US market).
MARKET_SYMBOL = "SPY"

# Which area of the market each share is in. The bot won't hold more than
# MAX_PER_SECTOR trades in one area at once, so one bad move (say, all chip
# stocks dropping together) can't hit every open trade.
SECTORS = {
    "NVDA": "chips", "AMD": "chips", "INTC": "chips", "MU": "chips", "QCOM": "chips",
    "MRVL": "chips", "SMCI": "chips", "AVGO": "chips",
    "AAPL": "big tech", "MSFT": "big tech", "AMZN": "big tech", "META": "big tech",
    "GOOGL": "big tech", "NFLX": "big tech", "TSLA": "big tech",
    "PLTR": "software", "ORCL": "software", "CRM": "software", "ADBE": "software",
    "PANW": "software", "CRWD": "software", "SHOP": "software", "UBER": "software",
    "ABNB": "software", "COIN": "software",
    "JPM": "finance", "BAC": "finance", "PYPL": "finance",
    "XOM": "energy", "CVX": "energy",
    "WMT": "consumer", "COST": "consumer", "NKE": "consumer", "SBUX": "consumer",
    "DIS": "consumer", "BA": "consumer",
    "LLY": "healthcare", "UNH": "healthcare",
    "QQQ": "index", "SPY": "index",
}

# How much the bot is allowed to play with, in dollars. On the demo account
# this is a PRETEND pot; the bot never uses more than this.
# The bot works in US dollars (eToro's API only trades in dollars), and shows
# the pound value alongside using eToro's live GBP/USD rate.
GBP_TO_USD = 1.27           # starting guess; replaced by the live rate

# (pot size in £ from which this applies, trade size in £)
SIZE_TIERS_GBP = [
    (0, 5),
    (100, 20),
    (250, 50),
    (500, 100),
]
MIN_TRADE_USD = 10          # eToro rejects tiny positions; raise if needed

# --- Trading hours, in UK time ---
# "24/5": trade around the clock Monday to Friday (eToro offers these shares
#         24/5). Every night it sells everything by NIGHTLY_SELL and pauses
#         until NIGHTLY_RESUME, so nothing is open at eToro's 22:00 GMT overnight
#         fee. On Friday it sells everything before eToro's weekend close.
# "day":  the original 09:00 to 20:50 day.
TRADING_HOURS = "24/5"
NIGHTLY_STOP_BUYING = "21:00"
NIGHTLY_SELL = "21:45"
NIGHTLY_RESUME = "23:15"    # also covers 22:00 GMT when UK clocks are on summer time

# US market holidays (closed all day) and early-close days (13:00 New York).
# From the NYSE calendar; check nyse.com once a year and add the next year's.
US_HOLIDAYS = {
    "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}
US_EARLY_CLOSE = {"2026-11-27", "2026-12-24", "2027-11-26"}

# eToro lets you trade big US shares 24 hours a day on weekdays, so the bot
# can start in the UK morning. The official US market opens at 14:30 UK;
# before that ("pre-market") prices move less and the buy/sell gap is wider.
START_BUYING = "09:00"
# (the time it stops buying is "stop_buying" in STRATEGY below)
SELL_EVERYTHING = "20:50"   # also never later than 10 minutes before the US
                            # close, for the odd weeks when UK and US clocks
                            # change on different dates

# --- The strategy ---
CANDLE = "5m"
CANDLE_MINUTES = {"1m": 1, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1h": 60}[CANDLE]
WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# --- Banking ratchet: build the fund instead of gambling it ---
# Once a pot first reaches BANK_FROM_GBP, every time it hits a new high,
# BANK_SHARE_PCT of that new gain is locked away and never traded again.
BANK_FROM_GBP = 100
BANK_SHARE_PCT = 50

# --- Safety limits ---
STOP_BUYING_BELOW_PCT = 50  # pot halves -> no new trades
MAX_LOSS_PER_DAY_PCT = 10   # pot down 10% today -> no new trades today
STRATEGY = {
    "trend_candles": 24,      # the "big picture": average of the last 2 hours
    "pullback_candles": 6,    # the "short dip": average of the last 30 minutes
    "pullback_pct": 0.15,     # buy when price is 0.15% below the 30-min average
    "min_range_pct": 0.3,     # the last hour must have moved at least 0.3%
    "use_trend": True,        # only buy dips while the 2-hour trend is upwards
    "use_market": True,       # judge the whole market's mood (see below)
    "market_score_needed": 2, # out of 3 (set by the stance you choose)
    "use_volume": False,      # only buy on above-average volume (off: too strict)
    "volume_mult": 1.2,
    "take_profit_pct": 0.8,
    "stop_loss_pct": 0.5,
    "max_hold_min": 90,

    # --- Smarter selling ---
    # Break-even guard: once a trade has been up 0.4%, don't let it turn into
    # a loss: sell if it falls back to +0.1%.
    "use_breakeven": False,     # tested: cut winners short as often as it saved losers
    "breakeven_at_pct": 0.4,
    "breakeven_lock_pct": 0.1,
    # Wind-down: after buying stops, sell any trade the moment it's at least
    # 0.1% up after costs, instead of waiting for the full take-profit.
    "use_wind_down": True,
    "wind_down_min_gain_pct": 0.1,
    # Stop opening new trades at this UK time.
    "stop_buying": "20:00",

    # Shorting: also bet on falls, using the mirror image of the buy rules
    # (a FALLING share that briefly bounces UP, on a market that's weak).
    # On eToro, short trades are CFDs. Asked at start-up; off by default.
    "allow_shorts": False,

    # --- Phase 1: insight-based decisions ---
    # Exits sized to each share's normal movement ("volatility"), or the
    # fixed take_profit_pct / stop_loss_pct above ("fixed").
    "exit_mode": "volatility",
    "sl_vol_mult": 1.0,       # stop  = 1.0 x the share's typical 1-hour move
    "tp_vol_mult": 1.5,       # target = 1.5 x the share's typical 1-hour move
    "min_exit_pct": 0.25,     # never tighter than 0.25%...
    "max_exit_pct": 2.0,      # ...or wider than 2%
    # Confidence score (0-100) every possible trade gets; only trades at or
    # above this are taken (set by the stance). Best scores go first.
    "min_confidence": 50,
    "max_per_sector": 1,
    # Don't open trades in the first hour after the US open (14:30-15:30 UK):
    # backtests showed it was the worst hour (prices jump around most).
    "skip_after_open_min": 60,
}

# --- Market mood ---
# Every minute the bot scores the whole market out of 3:
#   1. SPY (the US market) is up since the US open (14:30 UK; before that, 09:00)
#   2. SPY is rising right now (above its average for the last hour)
#   3. Breadth: more than half of your watchlist is up since the same time
# It only buys when the score reaches "market_score_needed".

# --- Stances: chosen each time you start the bot ---
STANCES = {
    "cautious": {"label": "Cautious", "market_score_needed": 3, "min_confidence": 65,
                 "pullback_pct": 0.25, "min_range_pct": 0.4,
                 "blurb": "needs a fully positive market (3/3) and a deeper dip"},
    "balanced": {"label": "Balanced", "market_score_needed": 2, "min_confidence": 50,
                 "pullback_pct": 0.15, "min_range_pct": 0.3,
                 "blurb": "needs 2 of 3 market signals and a normal dip"},
    "bold":     {"label": "Bold", "market_score_needed": 1, "min_confidence": 35,
                 "pullback_pct": 0.08, "min_range_pct": 0.2,
                 "blurb": "trades on 1 of 3 market signals and smaller dips"},
}
DEFAULT_STANCE = "balanced"
STANCE_KEYS = ("market_score_needed", "pullback_pct", "min_range_pct", "min_confidence")
STANCE = DEFAULT_STANCE




def apply_stance(name):
    """Copy a stance's settings into STRATEGY."""
    global STANCE
    STANCE = name
    st = STANCES[name]
    STRATEGY.update({k: st[k] for k in STANCE_KEYS})


apply_stance(DEFAULT_STANCE)


def set_fx(rate):
    """Update the pound-to-dollar rate used for sizing and banking."""
    global GBP_TO_USD
    if rate and 1.0 < rate < 2.0:
        GBP_TO_USD = rate



def hhmm(text):
    h, m = text.split(":")
    return dt.time(int(h), int(m))


def iso(t):
    return t.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def reference_time(when):
    """What 'today' is measured from: the US open (09:30 New York = 14:30 UK)
    once it has happened, otherwise the bot's morning start time."""
    ny = when.astimezone(NEW_YORK)
    us_open = dt.datetime.combine(ny.date(), dt.time(9, 30), NEW_YORK)
    if us_open <= ny and trading_day(when) == trading_day(us_open):
        return us_open.astimezone(dt.timezone.utc), "the US open"
    uk = when.astimezone(UK)
    if TRADING_HOURS == "24/5":
        day = trading_day(when) - dt.timedelta(days=1)
        start = dt.datetime.combine(day, hhmm(NIGHTLY_RESUME), UK)
        return start.astimezone(dt.timezone.utc), f"{NIGHTLY_RESUME} last night"
    start = dt.datetime.combine(uk.date(), hhmm(START_BUYING), UK)
    return start.astimezone(dt.timezone.utc), START_BUYING


def price_at(candles, ref_dt):
    """Opening price of the first candle at or after ref_dt (same day)."""
    for c in candles:
        t = parse_time(c["time"])
        if ref_dt <= t < ref_dt + dt.timedelta(hours=24):
            return c["open"]
    return None


def market_mood(spy_last, spy_ref, spy_hour_avg, breadth_up, breadth_total):
    """Score the whole market out of 3. Returns (score, parts) where parts
    is a list of (description, passed) for the status line."""
    parts = []
    if spy_last is not None and spy_ref:
        move = (spy_last / spy_ref - 1) * 100
        parts.append((f"SPY {move:+.2f}%", move > 0))
    else:
        parts.append(("SPY ?", False))
    if spy_last is not None and spy_hour_avg:
        parts.append(("SPY rising now" if spy_last > spy_hour_avg else "SPY falling now",
                      spy_last > spy_hour_avg))
    else:
        parts.append(("SPY trend ?", False))
    if breadth_total:
        parts.append((f"{breadth_up} of {breadth_total} shares up",
                      breadth_up / breadth_total > 0.5))
    else:
        parts.append(("breadth ?", False))
    return sum(ok for _, ok in parts), parts


def should_buy(completed, price, s, market_up=True):
    """completed: finished candles, oldest first. price: current price.

    The idea: in a share that's rising over the last 2 hours, wait for a
    short dip below its 30-minute average, then buy when a candle closes up.
    """
    need = max(s["trend_candles"], s["pullback_candles"], 12)
    if len(completed) < need:
        return False
    hour = completed[-12:]
    low = min(c["low"] for c in hour)
    high = max(c["high"] for c in hour)
    if low <= 0 or (high - low) / low * 100 < s["min_range_pct"]:
        return False
    short_avg = sum(c["close"] for c in completed[-s["pullback_candles"]:]) / s["pullback_candles"]
    if price > short_avg * (1 - s["pullback_pct"] / 100):
        return False
    last = completed[-1]
    if last["close"] <= last["open"]:
        return False
    if s["use_trend"]:
        long_avg = sum(c["close"] for c in completed[-s["trend_candles"]:]) / s["trend_candles"]
        if price <= long_avg:
            return False
    if s["use_market"] and not market_up:
        return False
    if s["use_volume"]:
        vols = [c["volume"] for c in hour[:-1] if c.get("volume")]
        if last.get("volume") and vols and last["volume"] < s["volume_mult"] * sum(vols) / len(vols):
            return False
    return True


def mirror(candles):
    """Flip price history upside down (1 / price). A falling share becomes a
    rising one, a bounce becomes a dip, a red candle becomes green. Running
    the BUY rules on the mirror gives the SHORT rules for free."""
    return [{"time": c["time"], "open": 1 / c["open"], "high": 1 / c["low"],
             "low": 1 / c["high"], "close": 1 / c["close"], "volume": c.get("volume")}
            for c in candles]


def should_short(completed, price, s, market_down=True):
    return should_buy(mirror(completed), 1 / price, s, market_down)


def bear_score(parts):
    """How many market signals are clearly negative (unknowns don't count)."""
    return sum((not ok) and "?" not in d for d, ok in parts)


def trade_features(completed, price, s, side, mood, rs_pct, when):
    """Describe the situation behind a possible trade, so we can score it now
    and learn from it later. For shorts, the candles are already mirrored,
    so every number reads as 'in the trade's favour'."""
    hour = completed[-12:]
    ranges = sorted((c["high"] - c["low"]) / c["close"] for c in hour if c["close"] > 0)
    vol1h = (ranges[len(ranges) // 2] * 12 ** 0.5 * 100) if ranges else 0.5
    vol1h = max(vol1h, 0.05)
    long_avg = sum(c["close"] for c in completed[-s["trend_candles"]:]) / s["trend_candles"]
    short_avg = sum(c["close"] for c in completed[-s["pullback_candles"]:]) / s["pullback_candles"]
    last = completed[-1]
    vols = [c["volume"] for c in hour[:-1] if c.get("volume")]
    vol_ratio = (last["volume"] / (sum(vols) / len(vols))) if (last.get("volume") and vols) else None
    us_open = dt.datetime.combine(when.astimezone(NEW_YORK).date(), dt.time(9, 30), NEW_YORK)
    return {
        "side": side,
        "vol1h_pct": round(vol1h, 3),
        "trend_pct": round((price / long_avg - 1) * 100, 3),
        "dip_pct": round((short_avg / price - 1) * 100, 3),
        "mood": mood,
        "rs_pct": None if rs_pct is None else round(rs_pct, 3),
        "vol_ratio": None if vol_ratio is None else round(vol_ratio, 2),
        "mins_since_open": int((when - us_open).total_seconds() / 60),
        "uk_hour": when.astimezone(UK).hour,
    }


def confidence(f):
    """0-100: how good this setup looks. Starting weights are educated guesses;
    the journal will show which parts actually matter."""
    v = f["vol1h_pct"]
    trend = max(0.0, min(1.0, f["trend_pct"] / v)) * 25           # trend strong for its volatility
    dip_v = f["dip_pct"] / v
    dip = max(0.0, 1 - abs(dip_v - 0.5) / 0.5) * 25                 # dip of about half a normal hour's move
    mood = 12.5 if f["mood"] is None else f["mood"] / 3 * 25       # market on our side (unknown = neutral)
    rs = 7.5 if f["rs_pct"] is None else max(0.0, min(1.0, f["rs_pct"] / 1.0 + 0.5)) * 15  # beating SPY
    vr = f["vol_ratio"]
    volume = 5 if vr is None else (10 if vr >= 1.2 else 5 if vr >= 1.0 else 0)
    # Optional news nudge: up to +/-8 points when recent headlines lean with
    # (or against) the trade. "news_score" is already from the trade's side.
    news = max(-1.0, min(1.0, f.get("news_score") or 0.0)) * 8
    # Optional learning nudge (see learn_table): up to +/-10 points from how
    # similar past trades went. Zero until the journal has enough trades.
    learned = max(-10.0, min(10.0, f.get("learn_points") or 0.0))
    return round(max(0.0, min(100.0, trend + dip + mood + rs + volume + news + learned)), 1)


def exit_levels(price, f, s, side):
    """Stop-loss and take-profit prices for a new trade."""
    if s.get("exit_mode") == "volatility":
        clamp = lambda x: max(s["min_exit_pct"], min(s["max_exit_pct"], x))
        sl_pct = clamp(s["sl_vol_mult"] * f["vol1h_pct"])
        tp_pct = clamp(s["tp_vol_mult"] * f["vol1h_pct"])
    else:
        sl_pct, tp_pct = s["stop_loss_pct"], s["take_profit_pct"]
    if side == "short":
        return price * (1 + sl_pct / 100), price * (1 - tp_pct / 100), sl_pct, tp_pct
    return price * (1 - sl_pct / 100), price * (1 + tp_pct / 100), sl_pct, tp_pct


def rule_checks(completed, price, s):
    """Which buy rules pass right now, plus how far the price is from a 'dip'."""
    need = max(s["trend_candles"], s["pullback_candles"], 12)
    if len(completed) < need:
        return None
    hour = completed[-12:]
    low = min(c["low"] for c in hour)
    high = max(c["high"] for c in hour)
    short_avg = sum(c["close"] for c in completed[-s["pullback_candles"]:]) / s["pullback_candles"]
    long_avg = sum(c["close"] for c in completed[-s["trend_candles"]:]) / s["trend_candles"]
    dip_line = short_avg * (1 - s["pullback_pct"] / 100)
    last = completed[-1]
    return {
        "rising": (not s["use_trend"]) or price > long_avg,
        "moving": low > 0 and (high - low) / low * 100 >= s["min_range_pct"],
        "dipped": price <= dip_line,
        "bouncing": last["close"] > last["open"],
        "gap_pct": (price / dip_line - 1) * 100,   # how much further it must fall
    }


def trade_size_usd(pot_usd, min_trade=None):
    pot_gbp = pot_usd / GBP_TO_USD
    size_gbp = SIZE_TIERS_GBP[0][1]
    for threshold, size in SIZE_TIERS_GBP:
        if pot_gbp >= threshold:
            size_gbp = size
    return max(size_gbp * GBP_TO_USD, MIN_TRADE_USD if min_trade is None else min_trade)


def session_state(when, s=None):
    """Where we are in the trading week: "closed", "buying", "winding" (no new
    buys, bank gains) or "sell" (close everything now)."""
    s = s or STRATEGY
    uk = when.astimezone(UK)
    ny = when.astimezone(NEW_YORK)
    t = uk.time()
    nyd = ny.date().isoformat()
    if nyd in US_HOLIDAYS:
        return "sell"
    if nyd in US_EARLY_CLOSE:
        if ny.time() >= dt.time(12, 50):
            return "sell"
        if ny.time() >= dt.time(12, 0):
            return "winding"
    if TRADING_HOURS == "24/5":
        if ny.weekday() >= 5 or (ny.weekday() == 4 and ny.time() >= dt.time(15, 50)):
            return "sell"                                   # weekend (and Friday close)
        if ny.weekday() == 4 and ny.time() >= dt.time(15, 0):
            return "winding"
        if hhmm(NIGHTLY_SELL) <= t < hhmm(NIGHTLY_RESUME):
            return "sell"
        if hhmm(NIGHTLY_STOP_BUYING) <= t < hhmm(NIGHTLY_SELL):
            return "winding"
        return "buying"
    if ny.weekday() >= 5:
        return "closed"
    if t >= hhmm(SELL_EVERYTHING) or ny.time() >= dt.time(15, 50):
        return "sell"
    if t < hhmm(START_BUYING):
        return "closed"
    if t >= hhmm(s["stop_buying"]) or ny.time() >= dt.time(15, 30):
        return "winding"
    return "buying"


def trading_day(when):
    """Which trading day a moment belongs to. In 24/5 mode a day runs from
    23:15 the night before until 21:45, so it's keyed by the later date."""
    uk = when.astimezone(UK)
    if TRADING_HOURS == "24/5" and uk.time() >= hhmm(NIGHTLY_RESUME):
        return uk.date() + dt.timedelta(days=1)
    return uk.date()


def opening_rush(when, s=None):
    s = s or STRATEGY
    ny = when.astimezone(NEW_YORK)
    since_open = (ny.hour * 60 + ny.minute) - (9 * 60 + 30)
    return 0 <= since_open < s.get("skip_after_open_min", 0)


def in_buying_window(when, s=None):
    return session_state(when, s) == "buying" and not opening_rush(when, s)


def winding_down(when, s=None):
    return session_state(when, s) in ("winding", "sell")


def before_us_open(when):
    return when.astimezone(NEW_YORK).time() < dt.time(9, 30)


def outside_us_hours(when):
    t = when.astimezone(NEW_YORK).time()
    return t < dt.time(9, 30) or t >= dt.time(16, 0)


def past_sell_time(when):
    return session_state(when) in ("sell", "closed")


def exit_reason(entry, buy_cost, price, peak, s, winding_down):
    """Bot-managed exits (on top of eToro's own take-profit / stop-loss).
    entry: price when bought.  buy_cost: entry plus buying cost.
    price: price we'd sell at now.  peak: highest price seen since buying."""
    if s["use_breakeven"] and peak >= entry * (1 + s["breakeven_at_pct"] / 100):
        if price <= entry * (1 + s["breakeven_lock_pct"] / 100):
            return "break-even guard"
    if s["use_wind_down"] and winding_down:
        if price >= buy_cost * (1 + s["wind_down_min_gain_pct"] / 100):
            return "banked gain"
    return None


def update_bank(bank, pot_usd):
    """bank = {"banked": usd, "high": usd}. Lock a share of each new high."""
    start = BANK_FROM_GBP * GBP_TO_USD
    if pot_usd < start:
        return 0.0
    high = max(bank.get("high", 0.0), start)
    if pot_usd > high:
        locked = (pot_usd - high) * BANK_SHARE_PCT / 100
        bank["banked"] = bank.get("banked", 0.0) + locked
        bank["high"] = pot_usd
        return locked
    bank["high"] = high
    return 0.0


def phase_text(now):
    st = session_state(now)
    ny = now.astimezone(NEW_YORK)
    if st == "closed":
        return "Closed: waiting for trading hours", False
    if st == "sell":
        if ny.date().isoformat() in US_HOLIDAYS:
            return "US market holiday: closed today", False
        if (ny.date().isoformat() in US_EARLY_CLOSE and ny.time() >= dt.time(12, 50)
                and ny.weekday() != 4):
            return "US early close today: done until tonight's restart", False
        if ny.weekday() >= 5 or (ny.weekday() == 4 and ny.time() >= dt.time(15, 50)):
            return "Weekend: market closed until Monday", False
        if TRADING_HOURS == "24/5":
            return f"Nightly pause until {NIGHTLY_RESUME} (avoids eToro's overnight fee)", False
        return "Selling up for the day", True
    if st == "winding":
        return "Winding down: no new trades, banking gains", True
    t = ny.time()
    if t < dt.time(4, 0) or t >= dt.time(20, 0):
        return "Trading: overnight session (thin, pricier)", True
    if t < dt.time(9, 30):
        return "Trading: US pre-market (thin, pricier)", True
    if t >= dt.time(16, 0):
        return "Trading: US after-hours (thin, pricier)", True
    return "Trading: US market open", True


def plan_text():
    if TRADING_HOURS == "24/5":
        return (f"24/5 · buys all day Mon-Fri · nightly sell {NIGHTLY_SELL}, "
                f"pause to {NIGHTLY_RESUME} · Friday sell 20:50")
    return f"buys {START_BUYING}–{STRATEGY['stop_buying']} · sells everything {SELL_EVERYTHING}"


# =====================================================================
# Loss-cutting rules (Dec 2026)
#
# Built from 63 real trades (27 Nov - 7 Dec): the typical target was 1.36%
# away, but the typical trade only ever got +0.13% in our favour; only 3 of
# 63 hit their target, and 12 of the 44 losers had been up 0.15%+ first.
# Each rule has its own switch, and the backtester uses exactly the same
# rules, so "Compare" shows whether each one actually helps.
# =====================================================================

STRATEGY.update({
    # 1. "Worth it?" check: the target must be at least this many times the
    #    round-trip cost (spread, plus eToro's CFD fee for shorts and for
    #    trades outside US hours). Small moves that can't beat costs are skipped.
    "use_cost_check": True,
    "cost_edge_mult": 2.0,
    "cfd_fee_pct": 0.15,          # eToro CFD fee, per side (check your eToro fee page)

    # 2. Smarter exits.
    "use_smart_exits": True,
    "smart_tp_vol_mult": 1.0,     # target = 1x the share's typical hourly move (was 1.5x)
    "be_arm_pct": 0.15,           # once a trade has been this far up (and past its costs)...
    "be_lock_pct": 0.02,          # ...sell if it falls back to break-even after costs
    "stale_min": 45,              # after 45 minutes...
    "stale_best_pct": 0.10,       # ...if it has never been up 0.10%, get out

    # 3. Market weather: skip new trades while SPY is choppy (lots of movement,
    #    little direction). 1.0 = moved in a straight line, 0 = went nowhere.
    "use_weather": True,
    "weather_candles": 24,        # judged over the last 2 hours
    "min_market_direction": 0.15,

    # 4. Learning from the journal: nudges confidence up or down (max 10 points)
    #    from how similar past trades went. Stays off until there are enough.
    "use_learning": True,
    "learn_min_trades": 150,
    "learn_max_points": 10,

    # 5. Earnings days: no new trades in a share on the day it reports.
    "use_earnings_block": True,

    # 6. The daily brief (see core/brief.py): avoid-today shares and
    #    market events to sit out. Live only; it has no effect on backtests.
    "use_daily_brief": False,                 # on once you set up a brief (docs/DAILY_BRIEF.md)
})

LOSS_CUTTING_KEYS = ("use_cost_check", "use_smart_exits", "use_weather", "use_learning", "use_earnings_block",
                     "use_daily_brief")


def round_trip_cost_pct(spread_pct, side, outside_hours, s, cfd_broker=True):
    """What a trade costs to open and close, as a % of the trade."""
    cost = max(0.0, spread_pct or 0.0)
    if cfd_broker and (side == "short" or outside_hours):
        cost += 2 * s["cfd_fee_pct"]
    return cost


def worth_it(tp_pct, cost_pct, s):
    """(ok, reason) for the cost check."""
    if not s.get("use_cost_check"):
        return True, ""
    need = s["cost_edge_mult"] * cost_pct
    if tp_pct >= need:
        return True, ""
    return False, f"target {tp_pct:.2f}% can't beat costs {cost_pct:.2f}% (needs {need:.2f}%)"


def target_pct(f, s):
    """The take-profit distance, smart or classic."""
    if s.get("use_smart_exits") and s.get("exit_mode") == "volatility":
        return max(s["min_exit_pct"], min(s["max_exit_pct"], s["smart_tp_vol_mult"] * f["vol1h_pct"]))
    return None


_exit_levels_classic = exit_levels


def exit_levels(price, f, s, side):           # noqa: F811 - wraps the original
    sl, tp, sl_pct, tp_pct = _exit_levels_classic(price, f, s, side)
    smart = target_pct(f, s)
    if smart is not None:
        tp_pct = smart
        tp = price * (1 - tp_pct / 100) if side == "short" else price * (1 + tp_pct / 100)
    return sl, tp, sl_pct, tp_pct


def favour_pct(side, entry, price):
    """How far the trade has moved in our favour, in % (negative = against)."""
    if not entry or not price:
        return 0.0
    return (entry / price - 1) * 100 if side == "short" else (price / entry - 1) * 100


def smart_exit(side, entry, price, best_price, held_min, cost_pct, s):
    """Extra loss-cutting exits. Returns a reason, or None to keep holding."""
    if not s.get("use_smart_exits"):
        return None
    now = favour_pct(side, entry, price)
    best = favour_pct(side, entry, best_price)
    arm = max(s["be_arm_pct"], cost_pct + 0.05)
    if best >= arm and now <= cost_pct + s["be_lock_pct"]:
        return "break-even guard"
    if held_min >= s["stale_min"] and best < s["stale_best_pct"]:
        return "no progress"
    return None


def market_direction(closes):
    """0..1: how much of the market's movement went somewhere. Low = choppy."""
    if len(closes) < 3:
        return None
    path = sum(abs(b - a) for a, b in zip(closes, closes[1:]))
    if path <= 0:
        return 0.0
    return abs(closes[-1] - closes[0]) / path


def weather_ok(spy_closes, s):
    """(ok, direction, text) for the market weather check."""
    d = market_direction(list(spy_closes)[-s["weather_candles"]:])
    if d is None:
        return True, None, "Market weather: not enough data yet"
    word = "steady" if d >= 0.35 else "mixed" if d >= s["min_market_direction"] else "choppy"
    ok = (not s.get("use_weather")) or d >= s["min_market_direction"]
    return ok, round(d, 2), f"Market weather: {word} ({d:.2f}, needs {s['min_market_direction']:.2f})"


def learn_table(rows, s=None):
    """From journal rows, a small table of how similar trades went.
    Groups: side x (US hours or not) x volatility band. Each group's average
    profit is shrunk towards zero when it has few trades, so a lucky handful
    can't swing the score."""
    s = s or STRATEGY
    groups = {}
    n_all = 0
    for r in rows:
        try:
            p = float(r["profit_pct"])
            v = float(r.get("vol1h_pct") or 0)
            m = int(float(r.get("mins_since_open") or 0))
        except (KeyError, TypeError, ValueError):
            continue
        n_all += 1
        key = learn_key(r.get("side") or "long", m, v)
        g = groups.setdefault(key, [0, 0.0])
        g[0] += 1
        g[1] += p
    if n_all < s["learn_min_trades"]:
        return {"active": False, "trades": n_all, "need": s["learn_min_trades"], "groups": {}}
    out = {}
    for key, (n, total) in groups.items():
        shrunk = (total / n) * n / (n + 20)
        out[key] = {"n": n, "avg_pct": round(total / n, 3),
                    "points": round(max(-1, min(1, shrunk / 0.3)) * s["learn_max_points"], 1)}
    return {"active": True, "trades": n_all, "need": s["learn_min_trades"], "groups": out}


def learn_key(side, mins_since_open, vol1h):
    us = 0 <= mins_since_open < 390
    band = "calm" if vol1h < 0.5 else "normal" if vol1h < 1.0 else "lively"
    return f"{side}|{'US hours' if us else 'outside US hours'}|{band}"


def learn_points(table, f):
    if not table or not table.get("active") or not STRATEGY.get("use_learning"):
        return 0.0
    g = table["groups"].get(learn_key(f.get("side") or "long", f.get("mins_since_open") or 0, f.get("vol1h_pct") or 0))
    return g["points"] if g else 0.0
