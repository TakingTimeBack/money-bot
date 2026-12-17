"""
eToro, through its public API (public-api.etoro.com).

These are the same calls the original Money Bot made, unchanged:
  * shares are looked up by ticker to get eToro's instrument ID
  * every request carries a unique request ID, reused on retries, so a retried
    order can never be placed twice
  * orders are in US dollars (eToro's API only supports USD), at 1x leverage,
    with eToro's own stop-loss and take-profit attached
  * shorts are "sellShort" orders, which eToro runs as CFDs
  * the live GBP/USD rate comes from eToro's own GBPUSD price
eToro offers the S&P 500 and Nasdaq 100 shares 24 hours a day on weekdays.
"""
import datetime as dt
import time

from brokers.base import BrokerAdapter, BrokerError, iso

BASE_URL = "https://public-api.etoro.com"


def _pick(d, *names):
    for n in names:
        if isinstance(d, dict) and d.get(n) is not None:
            return d[n]
    return None


def _parse_time(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


class EtoroAdapter(BrokerAdapter):
    key = "etoro"
    label = "eToro"
    supports_shorts = True
    min_trade_usd = 10.0          # eToro rejects positions under about $10
    regular_hours_only = False    # 24/5 on S&P 500 / Nasdaq 100 shares

    def __init__(self, settings, get_secret):
        super().__init__(settings, get_secret)
        if self.mode not in ("demo", "real"):
            self.mode = "demo"
        self._fx_id = None
        self._id_to_symbol = {}

    # ---- low-level ----

    def _keys(self):
        from core.vault import secret_name
        api = self._get_secret(secret_name("etoro", "api_key", self.mode))
        user = self._get_secret(secret_name("etoro", "user_key", self.mode))
        if not api or not user:
            raise BrokerError(f"eToro: no {self.mode} keys saved yet. Add them in Settings.")
        return api, user

    def call(self, method, path, params=None, body=None, tries=None):
        api, user = self._keys()
        headers = {"x-api-key": api, "x-user-key": user, "x-request-id": self.new_request_id()}
        # The same request ID is reused if the request is retried, so eToro
        # recognises a retry and never places the same order twice.
        return self.request(method, BASE_URL + path, headers=headers, params=params,
                            json_body=body, tries=tries)

    # ---- adapter methods ----

    def test_connection(self):
        try:
            self._keys()
        except BrokerError as e:
            return False, str(e)
        try:
            iid = self._find_id("SPY")
            acct = self.account()
        except BrokerError as e:
            msg = str(e)
            if "401" in msg or "403" in msg:
                return False, ("eToro didn't accept these keys. Check you copied both keys in full, "
                               f"and that the key was made for {self.mode.upper()} with Trading and "
                               "Market Data permissions.")
            return False, msg
        return True, (f"Connected to eToro ({'real money' if self.is_real_money else 'demo'}). "
                      f"Found SPY (ID {iid}); available cash ${acct['cash']:.2f}.")

    def _find_id(self, symbol):
        data = self.call("GET", "/api/v1/market-data/search", params={"internalSymbolFull": symbol})
        for item in data.get("items", []):
            if str(item.get("internalSymbolFull", "")).upper() == symbol.upper():
                return int(_pick(item, "instrumentId", "instrumentID"))
        raise BrokerError(f"eToro: couldn't find the ticker '{symbol}'.")

    def resolve(self, symbols):
        out = {}
        for s in symbols:
            try:
                out[s] = self._find_id(s)
            except BrokerError as e:
                print(f"  eToro: skipping {s}: {e}")
        self.symbol_ids = out
        self._id_to_symbol = {v: k for k, v in out.items()}
        try:
            self._fx_id = self._find_id("GBPUSD")
        except BrokerError:
            self._fx_id = None
        return out

    def _rates(self, ids):
        if not ids:
            return {}
        data = self.call("GET", "/api/v2/market-data/rates",
                         params={"instrumentIds": ",".join(map(str, ids))})
        out = {}
        for r in data.get("results", []):
            iid = int(_pick(r, "instrumentId", "instrumentID"))
            if r.get("bid") and r.get("ask"):
                out[iid] = {"bid": float(r["bid"]), "ask": float(r["ask"])}
        return out

    def prices(self, symbols):
        ids = [self.symbol_ids[s] for s in symbols if s in self.symbol_ids]
        if self._fx_id:
            ids.append(self._fx_id)
        rates = self._rates(ids)
        self._last_fx = None
        if self._fx_id in rates:
            q = rates[self._fx_id]
            self._last_fx = (q["bid"] + q["ask"]) / 2
        return {self._id_to_symbol[i]: q for i, q in rates.items() if i in self._id_to_symbol}

    def fx_gbp_usd(self):
        return getattr(self, "_last_fx", None)

    def candles(self, symbol, hours):
        iid = self.symbol_ids.get(symbol)
        if iid is None:
            return []
        count = min(1000, int(hours * 12) + 2)
        data = self.call("GET", f"/api/v1/market-data/instruments/{iid}"
                                f"/history/candles/desc/FiveMinutes/{count}")
        groups = data.get("candles") or []
        rows = groups[0].get("candles", []) if groups else []
        out = []
        for c in rows:
            try:
                out.append({"time": c["fromDate"], "open": float(c["open"]), "high": float(c["high"]),
                            "low": float(c["low"]), "close": float(c["close"]),
                            "volume": float(c["volume"]) if c.get("volume") not in (None, "") else None})
            except (KeyError, TypeError, ValueError):
                continue
        out.sort(key=lambda c: c["time"])
        now = dt.datetime.now(dt.timezone.utc)
        return [c for c in out if _parse_time(c["time"]) + dt.timedelta(minutes=5) <= now]

    def history(self, symbol, start, end):
        iid = self.symbol_ids.get(symbol) or self._find_id(symbol)
        out = {}
        t = start
        while t < end:
            t2 = min(t + dt.timedelta(days=30), end)
            params = {"interval": "5m", "from": iso(t), "to": iso(t2), "limit": 2000}
            while True:
                time.sleep(1.0)        # gentle: about one request a second
                data = self.call("GET", f"/api/v1/data/instruments/{iid}/candles", params=params)
                for c in data.get("results", []) or []:
                    if None in (c.get("open"), c.get("high"), c.get("low"), c.get("close")):
                        continue
                    vol = c.get("volume")
                    out[c["time"]] = {"time": c["time"], "open": float(c["open"]),
                                      "high": float(c["high"]), "low": float(c["low"]),
                                      "close": float(c["close"]),
                                      "volume": float(vol) if vol not in (None, "") else None}
                page = data.get("pagination") or {}
                if page.get("hasNext") and page.get("nextCursor"):
                    params = {"interval": "5m", "cursor": page["nextCursor"], "limit": 2000}
                else:
                    break
            t = t2
        return [out[k] for k in sorted(out)]

    def account(self):
        path = ("/api/v1/trading/info/demo/portfolio" if self.mode == "demo"
                else "/api/v1/trading/info/portfolio")
        cp = self.call("GET", path).get("clientPortfolio", {})
        positions = []
        for p in cp.get("positions", []) or []:
            iid = int(_pick(p, "instrumentID", "instrumentId") or 0)
            is_buy = p.get("isBuy")
            positions.append({
                "id": str(p.get("positionID")),
                "symbol": self._id_to_symbol.get(iid, str(iid)),
                "side": "short" if is_buy is False else "long",
                "units": float(p.get("units") or 0),
                "open_rate": float(p.get("openRate") or 0),
                "amount": float(p.get("amount") or 0),
                "instrument_id": iid,
            })
        return {"cash": float(cp.get("credit", 0) or 0), "positions": positions}

    def open_trade(self, symbol, side, amount_usd, stop_loss, take_profit, price):
        iid = self.symbol_ids.get(symbol)
        if iid is None:
            raise BrokerError(f"eToro: no instrument ID for {symbol}")
        path = ("/api/v2/trading/execution/demo/orders" if self.mode == "demo"
                else "/api/v2/trading/execution/orders")
        body = {
            "action": "open", "transaction": "sellShort" if side == "short" else "buy",
            "instrumentId": iid, "orderType": "mkt", "leverage": 1,
            "amount": round(amount_usd, 2), "orderCurrency": "usd",
            "stopLossRate": round(stop_loss, 4), "takeProfitRate": round(take_profit, 4),
            "stopLossType": "fixed",
        }
        res = self.call("POST", path, body=body, tries=3)
        return {"order_id": _pick(res, "orderId", "orderID", "id"), "server_exits": True}

    def close_trade(self, position):
        iid = position.get("instrument_id") or self.symbol_ids.get(position["symbol"])
        if self.mode == "demo":
            path = f"/api/v1/trading/execution/demo/market-close-orders/positions/{position['id']}"
            body = {"InstrumentID": iid, "UnitsToDeduct": None}
        else:
            path = f"/api/v1/trading/execution/market-close-orders/positions/{position['id']}"
            body = {"InstrumentId": iid, "UnitsToDeduct": None}
        return self.call("POST", path, body=body, tries=3)
