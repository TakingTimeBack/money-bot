"""
Alpaca, through its Trading API v2 and Market Data API v2.

  * Paper trading: https://paper-api.alpaca.markets   (pretend money, the default)
  * Live trading:  https://api.alpaca.markets
  * Prices, 5-minute candles and news: https://data.alpaca.markets
    (the free "iex" price feed, which works on every account)

Things worth knowing about Alpaca, handled here:
  * Small trades are placed by dollar amount ("notional"), which buys a
    fraction of a share. Alpaca doesn't allow its built-in stop-loss /
    take-profit (a "bracket order") on fractional trades, so for those the
    Money Bot engine watches the price every minute and closes the trade
    itself. When a trade buys at least one whole share, a proper bracket
    order is used instead and Alpaca applies the stop and target.
  * Shorting needs whole shares (Alpaca can't short fractions), so a $10
    short on a $200 share is skipped with a clear message.
  * Market orders only work in normal US hours (14:30-21:00 UK), so the
    engine only opens Alpaca trades then.
"""
import datetime as dt
import math

from brokers.base import BrokerAdapter, BrokerError, iso

DATA_URL = "https://data.alpaca.markets"


def _parse_time(s):
    s = s.replace("Z", "+00:00")
    if "." in s:                       # trim nanoseconds to microseconds
        head, frac = s.split(".", 1)
        digits = "".join(ch for ch in frac if ch.isdigit())
        tz = frac[len(digits):]
        s = f"{head}.{digits[:6]}{tz}"
    return dt.datetime.fromisoformat(s)


class AlpacaAdapter(BrokerAdapter):
    key = "alpaca"
    label = "Alpaca"
    supports_shorts = True
    min_trade_usd = 1.0
    regular_hours_only = True
    has_news = True

    def __init__(self, settings, get_secret):
        super().__init__(settings, get_secret)
        if self.mode not in ("paper", "live"):
            self.mode = "paper"
        self.trade_url = ("https://api.alpaca.markets" if self.mode == "live"
                          else "https://paper-api.alpaca.markets")
        self.feed = self.settings.get("data_feed", "iex")

    def _headers(self):
        from core.vault import secret_name
        key = self._get_secret(secret_name("alpaca", "key_id", self.mode))
        secret = self._get_secret(secret_name("alpaca", "secret", self.mode))
        if not key or not secret:
            raise BrokerError(f"Alpaca: no {self.mode} keys saved yet. Add them in Settings.")
        return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}

    def trade(self, method, path, params=None, body=None, tries=None):
        return self.request(method, self.trade_url + path, headers=self._headers(),
                            params=params, json_body=body, tries=tries)

    def data(self, path, params=None):
        return self.request("GET", DATA_URL + path, headers=self._headers(), params=params)

    # ---- adapter methods ----

    def test_connection(self):
        try:
            acct = self.trade("GET", "/v2/account", tries=2)
        except BrokerError as e:
            msg = str(e)
            if "401" in msg or "403" in msg:
                return False, ("Alpaca didn't accept these keys. Make sure they're the "
                               f"{self.mode.upper()} keys (paper and live keys are different).")
            return False, msg
        status = acct.get("status", "?")
        cash = float(acct.get("cash") or 0)
        note = "" if status == "ACTIVE" else f" (account status: {status})"
        return True, (f"Connected to Alpaca {'live (real money)' if self.is_real_money else 'paper'} "
                      f"account. Cash ${cash:,.2f}{note}.")

    def prices(self, symbols):
        if not symbols:
            return {}
        data = self.data("/v2/stocks/quotes/latest",
                         params={"symbols": ",".join(symbols), "feed": self.feed})
        out = {}
        for sym, q in (data.get("quotes") or {}).items():
            bid, ask = float(q.get("bp") or 0), float(q.get("ap") or 0)
            if bid > 0 and ask > 0 and ask >= bid:
                out[sym] = {"bid": bid, "ask": ask}
        missing = [s for s in symbols if s not in out]
        if missing:                    # quiet quote: fall back to the last trade price
            trades = self.data("/v2/stocks/trades/latest",
                               params={"symbols": ",".join(missing), "feed": self.feed})
            for sym, t in (trades.get("trades") or {}).items():
                p = float(t.get("p") or 0)
                if p > 0:
                    out[sym] = {"bid": p, "ask": p}
        return out

    def _bars(self, symbol, start, end):
        params = {"symbols": symbol, "timeframe": "5Min", "start": iso(start), "end": iso(end),
                  "limit": 10000, "feed": self.feed, "adjustment": "raw", "sort": "asc"}
        out = []
        while True:
            data = self.data("/v2/stocks/bars", params=params)
            for b in (data.get("bars") or {}).get(symbol, []) or []:
                out.append({"time": iso(_parse_time(b["t"])), "open": float(b["o"]),
                            "high": float(b["h"]), "low": float(b["l"]), "close": float(b["c"]),
                            "volume": float(b.get("v") or 0) or None})
            token = data.get("next_page_token")
            if not token:
                break
            params["page_token"] = token
        return out

    def candles(self, symbol, hours):
        now = dt.datetime.now(dt.timezone.utc)
        bars = self._bars(symbol, now - dt.timedelta(hours=hours), now)
        return [c for c in bars if _parse_time(c["time"]) + dt.timedelta(minutes=5) <= now]

    def history(self, symbol, start, end):
        return self._bars(symbol, start, end)

    def account(self):
        acct = self.trade("GET", "/v2/account")
        positions = []
        for p in self.trade("GET", "/v2/positions") or []:
            qty = abs(float(p.get("qty") or 0))
            entry = float(p.get("avg_entry_price") or 0)
            positions.append({
                "id": p["symbol"], "symbol": p["symbol"],
                "side": "short" if p.get("side") == "short" else "long",
                "units": qty, "open_rate": entry,
                "amount": abs(float(p.get("cost_basis") or qty * entry)),
            })
        return {"cash": float(acct.get("cash") or 0), "positions": positions}

    def open_trade(self, symbol, side, amount_usd, stop_loss, take_profit, price):
        whole = math.floor(amount_usd / price) if price > 0 else 0
        if side == "short":
            if whole < 1:
                raise BrokerError(f"Alpaca can't short fractions of a share: ${amount_usd:.2f} "
                                  f"doesn't cover one {symbol} share (${price:.2f}).")
        if whole >= 1 and whole * price >= amount_usd * 0.6:
            body = {"symbol": symbol, "qty": str(whole), "side": "sell" if side == "short" else "buy",
                    "type": "market", "time_in_force": "day", "order_class": "bracket",
                    "take_profit": {"limit_price": f"{take_profit:.2f}"},
                    "stop_loss": {"stop_price": f"{stop_loss:.2f}"}}
            res = self.trade("POST", "/v2/orders", body=body, tries=1)
            return {"order_id": res.get("id"), "server_exits": True}
        body = {"symbol": symbol, "notional": f"{amount_usd:.2f}", "side": "buy",
                "type": "market", "time_in_force": "day"}
        res = self.trade("POST", "/v2/orders", body=body, tries=1)
        return {"order_id": res.get("id"), "server_exits": False}

    def close_trade(self, position):
        symbol = position["symbol"]
        # Cancel any leftover stop / target orders first, then close the position.
        for o in self.trade("GET", "/v2/orders", params={"status": "open", "symbols": symbol}) or []:
            try:
                self.trade("DELETE", f"/v2/orders/{o['id']}", tries=1)
            except BrokerError:
                pass
        return self.trade("DELETE", f"/v2/positions/{symbol}", tries=2)

    def news(self, symbols, since):
        if not symbols:
            return []
        out = []
        for i in range(0, len(symbols), 20):
            chunk = symbols[i:i + 20]
            data = self.data("/v1beta1/news", params={"symbols": ",".join(chunk), "start": iso(since),
                                                      "limit": 50, "sort": "desc"})
            for n in data.get("news") or []:
                out.append({"id": f"alpaca:{n.get('id')}", "symbols": n.get("symbols") or [],
                            "headline": n.get("headline") or "", "summary": n.get("summary") or "",
                            "source": n.get("source") or "Alpaca", "url": n.get("url") or "",
                            "time": iso(_parse_time(n.get("created_at") or iso(since)))})
        return out
