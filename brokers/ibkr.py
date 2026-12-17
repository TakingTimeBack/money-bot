"""
Interactive Brokers, through the Client Portal Web API.

How IBKR differs from the others: there are no API keys. Instead you run
IBKR's small "Client Portal Gateway" program on your PC and log in to it in
your browser; Money Bot then talks to that gateway at
https://localhost:5001/v1/api (you can change the address in Settings).

Beginner setup, step by step
  1. Install Java (from java.com) if you haven't already.
  2. Download the Client Portal Gateway from interactivebrokers.com
     (search "Client Portal API gateway"), unzip it somewhere like C:\\IBKR.
  3. Open a Command Prompt in that folder and run:  bin\\run.bat root\\conf.yaml
  4. Visit https://localhost:5001 in your browser, accept the security warning
     (it's your own PC), and log in with your IBKR PAPER username first.
  5. Back in Money Bot, press "Test Connection".
The gateway logs you out about once a day; just log in again in the browser.
Money Bot sends a "keep-alive" every minute so you stay logged in meanwhile.

Handled here: looking up IBKR's contract ID ("conid") for each ticker, price
snapshots, 5-minute history, buying power and positions, bracket orders
(market entry plus a stop-loss and a take-profit attached), and IBKR's
two-step order confirmations (IBKR sometimes asks "are you sure?" about an
order; Money Bot answers yes for its own small, protected orders).
"""
import datetime as dt
import math

import urllib3

from brokers.base import BrokerAdapter, BrokerError, iso

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class IbkrAdapter(BrokerAdapter):
    key = "ibkr"
    label = "IBKR"
    supports_shorts = True
    min_trade_usd = 1.0
    regular_hours_only = True

    def __init__(self, settings, get_secret):
        super().__init__(settings, get_secret)
        if self.mode not in ("paper", "live"):
            self.mode = "paper"
        self.base = (self.settings.get("gateway_url") or "https://localhost:5001/v1/api").rstrip("/")
        self.verify = bool(self.settings.get("verify_ssl", False))
        self.account_id = self.settings.get("account_id") or ""

    def call(self, method, path, params=None, body=None, tries=None):
        return self.request(method, self.base + path, params=params, json_body=body,
                            tries=tries, verify=self.verify, timeout=20)

    def _account(self):
        if self.account_id:
            return self.account_id
        accts = self.call("GET", "/portfolio/accounts", tries=2) or []
        if not accts:
            raise BrokerError("IBKR: no account found. Are you logged in to the gateway?")
        self.account_id = accts[0].get("accountId") or accts[0].get("id")
        return self.account_id

    # ---- adapter methods ----

    def test_connection(self):
        try:
            status = self.call("POST", "/iserver/auth/status", tries=1)
        except BrokerError as e:
            return False, ("Couldn't reach the IBKR gateway at " + self.base + ". Is it running, and "
                           "have you logged in at https://localhost:5001 in your browser? (" + str(e)[:120] + ")")
        if not status.get("authenticated"):
            return False, ("The IBKR gateway is running but you're not logged in. Open "
                           "https://localhost:5001 in your browser and log in, then try again.")
        try:
            acct = self._account()
            cash = self.account()["cash"]
        except BrokerError as e:
            return False, str(e)
        paper = acct.upper().startswith("D")
        warn = ""
        if self.mode == "paper" and not paper:
            warn = " WARNING: this looks like a LIVE account but Money Bot is set to paper."
        return True, f"Connected to IBKR account {acct} ({'paper' if paper else 'live'}). Available ${cash:,.2f}.{warn}"

    def keepalive(self):
        try:
            self.call("POST", "/tickle", tries=1)
        except BrokerError:
            pass

    def resolve(self, symbols):
        out = {}
        for s in symbols:
            try:
                res = self.call("GET", "/iserver/secdef/search",
                                params={"symbol": s, "secType": "STK"}, tries=3) or []
                pick = None
                for item in res:
                    desc = str(item.get("description", "")).upper()
                    if desc in ("NASDAQ", "NYSE", "ARCA", "NYSE ARCA", "AMEX", "BATS") or not pick:
                        pick = item
                        if desc in ("NASDAQ", "NYSE", "ARCA", "NYSE ARCA"):
                            break
                if pick and pick.get("conid"):
                    out[s] = int(pick["conid"])
            except BrokerError as e:
                print(f"  IBKR: skipping {s}: {e}")
        self.symbol_ids = out
        self._conid_to_symbol = {v: k for k, v in out.items()}
        return out

    def prices(self, symbols):
        conids = [str(self.symbol_ids[s]) for s in symbols if s in self.symbol_ids]
        if not conids:
            return {}
        params = {"conids": ",".join(conids), "fields": "31,84,86"}
        data = self.call("GET", "/iserver/marketdata/snapshot", params=params) or []
        if not any("84" in d or "31" in d for d in data):
            # IBKR's first snapshot request only "subscribes"; the second returns prices.
            data = self.call("GET", "/iserver/marketdata/snapshot", params=params) or []
        out = {}

        def num(v):
            try:
                return float(str(v).replace(",", "").lstrip("CH"))
            except (TypeError, ValueError):
                return 0.0
        for d in data:
            sym = self._conid_to_symbol.get(int(d.get("conid", 0)))
            if not sym:
                continue
            bid, ask, last = num(d.get("84")), num(d.get("86")), num(d.get("31"))
            if bid > 0 and ask > 0:
                out[sym] = {"bid": bid, "ask": ask}
            elif last > 0:
                out[sym] = {"bid": last, "ask": last}
        return out

    def _history(self, symbol, period):
        conid = self.symbol_ids.get(symbol)
        if not conid:
            return []
        data = self.call("GET", "/iserver/marketdata/history",
                         params={"conid": conid, "period": period, "bar": "5min", "outsideRth": "true"})
        out = []
        for b in data.get("data", []) or []:
            t = dt.datetime.fromtimestamp(b["t"] / 1000, dt.timezone.utc)
            out.append({"time": iso(t), "open": float(b["o"]), "high": float(b["h"]),
                        "low": float(b["l"]), "close": float(b["c"]),
                        "volume": float(b.get("v") or 0) or None})
        return out

    def candles(self, symbol, hours):
        period = "1d" if hours <= 20 else "2d"
        now = dt.datetime.now(dt.timezone.utc)
        bars = self._history(symbol, period)
        cutoff = now - dt.timedelta(hours=hours)
        return [c for c in bars
                if cutoff <= dt.datetime.fromisoformat(c["time"].replace("Z", "+00:00"))
                and dt.datetime.fromisoformat(c["time"].replace("Z", "+00:00")) + dt.timedelta(minutes=5) <= now]

    def history(self, symbol, start, end):
        days = max(1, math.ceil((end - start).total_seconds() / 86400))
        period = f"{min(days, 30)}d" if days <= 30 else f"{min(12, math.ceil(days / 30))}m"
        bars = self._history(symbol, period)
        return [c for c in bars if start <= dt.datetime.fromisoformat(c["time"].replace("Z", "+00:00")) <= end]

    def account(self):
        acct = self._account()
        summary = self.call("GET", f"/portfolio/{acct}/summary") or {}
        cash = 0.0
        for key in ("availablefunds", "availablefunds-s", "totalcashvalue"):
            v = summary.get(key)
            if isinstance(v, dict) and v.get("amount") is not None:
                cash = float(v["amount"])
                break
        positions = []
        for p in self.call("GET", f"/portfolio/{acct}/positions/0") or []:
            qty = float(p.get("position") or 0)
            if qty == 0:
                continue
            conid = int(p.get("conid", 0))
            sym = getattr(self, "_conid_to_symbol", {}).get(conid) or p.get("contractDesc") or str(conid)
            entry = float(p.get("avgPrice") or p.get("avgCost") or 0)
            positions.append({"id": str(conid), "symbol": sym,
                              "side": "short" if qty < 0 else "long", "units": abs(qty),
                              "open_rate": entry, "amount": abs(qty) * entry, "conid": conid})
        return {"cash": cash, "positions": positions}

    def _place(self, orders):
        acct = self._account()
        res = self.call("POST", f"/iserver/account/{acct}/orders", body={"orders": orders}, tries=1)
        # Two-step confirmation: IBKR may reply with questions ("This order will be
        # placed outside regular hours...", "Are you sure?"). Answer yes, up to 5 times.
        for _ in range(5):
            if isinstance(res, list) and res and res[0].get("id") and res[0].get("message"):
                res = self.call("POST", f"/iserver/reply/{res[0]['id']}", body={"confirmed": True}, tries=1)
                continue
            break
        if isinstance(res, dict) and res.get("error"):
            raise BrokerError(f"IBKR refused the order: {res['error']}")
        if isinstance(res, list) and res and res[0].get("error"):
            raise BrokerError(f"IBKR refused the order: {res[0]['error']}")
        first = res[0] if isinstance(res, list) and res else (res or {})
        return first.get("order_id") or first.get("orderId")

    def open_trade(self, symbol, side, amount_usd, stop_loss, take_profit, price):
        conid = self.symbol_ids.get(symbol)
        if not conid:
            raise BrokerError(f"IBKR: no contract ID for {symbol}")
        acct = self._account()
        qty = math.floor(amount_usd / price) if price > 0 else 0
        entry_side, exit_side = ("SELL", "BUY") if side == "short" else ("BUY", "SELL")
        if qty >= 1:
            parent = f"mb-{self.new_request_id()[:12]}"
            orders = [
                {"acctId": acct, "conid": conid, "cOID": parent, "orderType": "MKT",
                 "side": entry_side, "quantity": qty, "tif": "DAY"},
                {"acctId": acct, "conid": conid, "parentId": parent, "orderType": "STP",
                 "price": round(stop_loss, 2), "side": exit_side, "quantity": qty, "tif": "GTC"},
                {"acctId": acct, "conid": conid, "parentId": parent, "orderType": "LMT",
                 "price": round(take_profit, 2), "side": exit_side, "quantity": qty, "tif": "GTC"},
            ]
            return {"order_id": self._place(orders), "server_exits": True}
        if side == "short":
            raise BrokerError(f"IBKR: ${amount_usd:.2f} doesn't cover one {symbol} share (${price:.2f}) to short.")
        # Smaller than one share: a fractional "cash quantity" order (needs fractional
        # trading switched on in your IBKR account). The engine watches the stop/target.
        orders = [{"acctId": acct, "conid": conid, "orderType": "MKT", "side": "BUY",
                   "cashQty": round(amount_usd, 2), "tif": "DAY"}]
        return {"order_id": self._place(orders), "server_exits": False}

    def close_trade(self, position):
        conid = int(position.get("conid") or self.symbol_ids.get(position["symbol"]) or 0)
        acct = self._account()
        live = self.call("GET", "/iserver/account/orders") or {}
        for o in live.get("orders", []) or []:
            if int(o.get("conid", 0)) == conid and o.get("status") in ("Submitted", "PreSubmitted"):
                try:
                    self.call("DELETE", f"/iserver/account/{acct}/order/{o['orderId']}", tries=1)
                except BrokerError:
                    pass
        side = "BUY" if position.get("side") == "short" else "SELL"
        qty = position.get("units") or 0
        order = {"acctId": acct, "conid": conid, "orderType": "MKT", "side": side, "tif": "DAY"}
        if qty and float(qty).is_integer():
            order["quantity"] = int(qty)
        else:
            order["quantity"] = float(qty)
        return self._place([order])
