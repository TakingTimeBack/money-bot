"""
The shape every broker adapter follows.

The engine never talks to eToro, Alpaca or IBKR directly. It calls these
methods, and each adapter translates them into that platform's own API.
That's what lets the same strategy run on one platform, or several at once.

Shared conventions
  * Money is always in US dollars.
  * A "candle" is a dict: {"time": ISO-8601 UTC, "open", "high", "low",
    "close", "volume"} (volume may be None), oldest first.
  * A "position" is a dict: {"id", "symbol", "side" ("long"/"short"),
    "units", "open_rate", "amount"} where amount is the dollars put in.
"""
import collections
import datetime as dt
import threading
import time
import uuid

import requests

# Every request any adapter sends, for the dashboard's data-stream chart.
API_TIMES = collections.deque(maxlen=5000)
_API_LOCK = threading.Lock()


class BrokerError(Exception):
    """Something went wrong talking to a platform. The message is shown to the user."""


def iso(t):
    return t.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class BrokerAdapter:
    key = "base"
    label = "Broker"
    supports_shorts = True
    min_trade_usd = 1.0
    regular_hours_only = False   # True: only open trades 09:30-16:00 New York
    has_news = False

    def __init__(self, settings, get_secret):
        self.settings = settings or {}
        self.mode = self.settings.get("mode", "demo")
        self._get_secret = get_secret
        self.session = requests.Session()
        self.symbol_ids = {}

    # ---- helpers every adapter can use ----

    @property
    def is_real_money(self):
        return self.mode in ("real", "live")

    def request(self, method, url, *, headers=None, params=None, json_body=None,
                tries=None, verify=True, timeout=30, idempotent=None):
        """Send one HTTP request, waiting politely and retrying when the platform is busy."""
        tries = tries or (8 if method == "GET" else 3)
        last = None
        for attempt in range(tries):
            with _API_LOCK:
                API_TIMES.append(time.time())
            try:
                r = self.session.request(method, url, headers=headers, params=params,
                                         json=json_body, timeout=timeout, verify=verify)
            except requests.RequestException as e:
                last = f"network problem ({type(e).__name__})"
                time.sleep(min(30, 3 * (attempt + 1)))
                continue
            if r.status_code == 429:
                try:
                    wait = float(r.headers.get("Retry-After", 5 * (attempt + 1)))
                except ValueError:
                    wait = 5 * (attempt + 1)
                time.sleep(min(60, wait))
                last = "the platform asked us to slow down"
                continue
            if r.status_code >= 500:
                last = f"the platform's server is busy ({r.status_code})"
                time.sleep(min(60, 5 * 2 ** attempt))
                continue
            if r.status_code >= 400:
                text = r.text[:300].replace("\n", " ")
                raise BrokerError(f"{self.label}: {method} {url.split('?')[0].rsplit('/', 2)[-2:]} "
                                  f"refused ({r.status_code}): {text}")
            if not r.text.strip():
                return {}
            try:
                return r.json()
            except ValueError:
                return {"raw": r.text}
        raise BrokerError(f"{self.label}: gave up after {tries} tries ({last})")

    def new_request_id(self):
        return str(uuid.uuid4())

    # ---- methods each adapter provides ----

    def test_connection(self):
        """Return (ok: bool, message: str) in plain English."""
        raise NotImplementedError

    def resolve(self, symbols):
        """Look up the platform's ID for each ticker. Returns {symbol: id}."""
        self.symbol_ids = {s: s for s in symbols}
        return self.symbol_ids

    def prices(self, symbols):
        """Latest prices: {symbol: {"bid": float, "ask": float}}."""
        raise NotImplementedError

    def candles(self, symbol, hours):
        """Recent finished 5-minute candles for the last few hours."""
        raise NotImplementedError

    def history(self, symbol, start, end):
        """Older 5-minute candles between two UTC datetimes (for backtests)."""
        raise NotImplementedError

    def account(self):
        """{"cash": dollars available, "positions": [position, ...]}."""
        raise NotImplementedError

    def open_trade(self, symbol, side, amount_usd, stop_loss, take_profit, price):
        """Place a trade. Returns {"order_id": ..., "server_exits": bool}.
        server_exits=True means the platform itself will apply the stop-loss and
        take-profit; False means the engine must watch and close the trade."""
        raise NotImplementedError

    def close_trade(self, position):
        raise NotImplementedError

    def fx_gbp_usd(self):
        """Live pound-to-dollar rate, if this platform offers one."""
        return None

    def news(self, symbols, since):
        """Recent headlines: [{"id","symbols","headline","summary","source","time","url"}]."""
        return []

    def keepalive(self):
        """Called every minute; some platforms need a nudge to stay logged in."""
        return None
