"""
The engine: runs the strategy once a minute on every platform you've switched on.

How it's organised
  * Signals are worked out ONCE per minute, from one platform's price data
    (the "data platform": eToro if it's on, otherwise Alpaca, otherwise IBKR):
    market mood, which shares have dipped, confidence scores, news.
  * Each platform then has its own isolated "pot": its own cash, trades,
    daily loss limit and banking. A loss on one never touches another.
    Each platform buys at its own prices and respects its own rules (Alpaca
    and IBKR only open trades in normal US hours; shorts need whole shares
    there; eToro's minimum trade is $10).
  * Pause: no new trades on any platform. Open trades keep their stop-loss
    and take-profit, and the engine keeps watching them. You can also choose
    "pause and close everything". Paused stays paused after a restart.

Files (all in %APPDATA%\\MoneyBot): bot_state.json, bot_log.csv,
trade_journal.csv, news_cache.json.
"""
import collections
import csv
import datetime as dt
import json
import os
import threading
import time
import traceback

import core.strategy as S
from brokers import BrokerError, make_adapter
from brokers.base import API_TIMES
from core import vault
from core.backtester import write_journal
from core.config import APP_VERSION, PLATFORM_LABELS, data_file, load_config
from core.brief import DailyBrief
from core.earnings import EarningsCalendar
from core.news import NewsRadar

STATE_NAME = "bot_state.json"
LOG_NAME = "bot_log.csv"
JOURNAL_NAME = "trade_journal.csv"
CHECK_EVERY_SECONDS = 60
DATA_PREFERENCE = ("etoro", "alpaca", "ibkr")


def money(usd):
    return f"${usd:,.2f} (£{usd / S.GBP_TO_USD:,.2f})"


def now_ms():
    return int(time.time() * 1000)


def new_pot(start_usd):
    return {"start_usd": start_usd, "cash_usd": start_usd, "positions": {}, "pending": [],
            "closed": 0, "wins": 0, "day": None, "day_start_usd": start_usd,
            "bank": {"banked": 0.0}}


class Runner:
    """One platform: its adapter, its isolated pot and its live view."""

    def __init__(self, key, settings, engine):
        self.key = key
        self.label = PLATFORM_LABELS[key]
        self.settings = settings
        self.mode = settings.get("mode")
        self.engine = engine
        self.adapter = make_adapter(key, settings, vault.get_secret)
        self.state_key = f"{key}:{self.adapter.mode}"
        self.pot = engine.state["brokers"].setdefault(self.state_key, new_pot(float(settings.get("pot_usd") or 36)))
        untouched = self.pot["closed"] == 0 and not self.pot["positions"] and not self.pot["pending"]
        wanted = float(settings.get("pot_usd") or self.pot["start_usd"])
        if untouched and abs(self.pot["start_usd"] - wanted) > 0.005:
            self.pot.update(start_usd=wanted, cash_usd=wanted, day_start_usd=wanted)
        self.ready = False
        self.status = "starting"
        self.error = None
        self.prices = {}
        self.cash_reported = None
        self.pot_history = collections.deque(maxlen=1500)
        self.why = ""

    # ---- money ----

    def position_value(self, p):
        q = self.prices.get(p["symbol"], {})
        if p.get("side") == "short":
            return p["amount"] + p["units"] * (p["open_rate"] - q.get("ask", p["open_rate"]))
        return p["units"] * q.get("bid", p["open_rate"])

    def pot_value(self):
        return self.pot["cash_usd"] + sum(self.position_value(p) for p in self.pot["positions"].values())

    def start(self):
        try:
            self.adapter.resolve(self.engine.symbols())
            self.ready = True
            self.status = "connected"
            self.error = None
        except Exception as e:
            self.ready = False
            self.status = "error"
            self.error = str(e)[:300]

    def view(self):
        pot = self.pot_value()
        views = []
        for p in self.pot["positions"].values():
            short = p.get("side") == "short"
            q = self.prices.get(p["symbol"], {})
            px = q.get("ask" if short else "bid", p["open_rate"])
            pl = self.position_value(p) - p["amount"]
            views.append({"symbol": p["symbol"], "bid": px, "open_rate": p["open_rate"],
                          "side": p.get("side", "long"), "confidence": p.get("confidence"),
                          "sl": p["sl"], "tp": p["tp"], "amount_usd": p["amount"],
                          "pl_usd": pl, "pl_pct": pl / p["amount"] * 100 if p["amount"] else 0,
                          "held_min": int((time.time() - p["opened"]) / 60),
                          "news": p.get("news_takeaway"), "platform": self.key})
        return {"key": self.key, "label": self.label, "mode": self.adapter.mode,
                "real_money": self.adapter.is_real_money, "status": self.status, "error": self.error,
                "pot_usd": round(pot, 4), "start_usd": self.pot["start_usd"],
                "day_start_usd": self.pot["day_start_usd"], "banked_usd": self.pot["bank"].get("banked", 0.0),
                "cash_reported": self.cash_reported, "closed": self.pot["closed"], "wins": self.pot["wins"],
                "positions": views, "pending": len(self.pot["pending"]), "why": self.why,
                "pot_history": list(self.pot_history), "regular_hours_only": self.adapter.regular_hours_only}


class Engine:
    def __init__(self, cfg=None):
        self.lock = threading.RLock()
        self.cfg = cfg or load_config()
        self.state = self._load_state()
        self.events = collections.deque(maxlen=120)
        self.trades_today = collections.deque(maxlen=200)
        self.mood = {}
        self.mood_history = collections.deque(maxlen=1500)
        self.sectors = {}
        self.candidates = []
        self.price_history = {}
        self.ticks = 0
        self.errors = 0
        self.last_tick_ms = 0
        self.started_ms = now_ms()
        self.phase = ("Starting...", False)
        self.runners = {}
        self._candle_cache = {}
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.thread = None
        self.earnings = EarningsCalendar()
        self.brief = DailyBrief(self.symbols())
        self.weather = {"ok": True, "direction": None, "text": "Market weather: waiting for data"}
        self.learning = {"active": False, "trades": 0, "need": 150, "groups": {}}
        self._learn_at = 0.0
        self.news = NewsRadar(vault.get_secret, self.cfg.get("llm_model", "claude-haiku-5-5"),
                              self.cfg.get("news_rss_feeds"))
        self.apply_settings()

    # ---------- settings & state ----------

    def symbols(self):
        return list(dict.fromkeys([S.MARKET_SYMBOL] + list(self.cfg.get("symbols") or S.SYMBOLS)))

    def watchlist(self):
        return [s for s in (self.cfg.get("symbols") or S.SYMBOLS)]

    def apply_settings(self, cfg=None):
        with self.lock:
            if cfg is not None:
                self.cfg = cfg
            S.apply_stance(self.cfg.get("stance", "cautious"))
            S.STRATEGY["allow_shorts"] = bool(self.cfg.get("allow_shorts"))
            for k, v in (self.cfg.get("loss_cutting") or {}).items():
                if k in S.LOSS_CUTTING_KEYS:
                    S.STRATEGY[k] = bool(v)
            self.news.feeds = self.cfg.get("news_rss_feeds") or []
            self.news.model = self.cfg.get("llm_model", "claude-haiku-5-5")
            wanted = {k for k, v in self.cfg["platforms"].items() if v.get("enabled")}
            for k in list(self.runners):
                r = self.runners[k]
                if k not in wanted or r.settings != self.cfg["platforms"][k]:
                    del self.runners[k]
            for k in DATA_PREFERENCE:
                if k in wanted and k not in self.runners:
                    try:
                        self.runners[k] = Runner(k, dict(self.cfg["platforms"][k]), self)
                    except Exception as e:
                        self.event(f"{PLATFORM_LABELS[k]}: couldn't start ({e})")
            self.save_state()

    def _load_state(self):
        path = data_file(STATE_NAME)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    st = json.load(f)
                if isinstance(st.get("brokers"), dict):
                    st.setdefault("paused", False)
                    return st
            except (OSError, ValueError):
                pass
        return {"version": 1, "paused": False, "brokers": {}}

    def save_state(self):
        path = data_file(STATE_NAME)
        with self.lock:
            text = json.dumps(self.state, indent=2)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(path + ".tmp", path)

    @property
    def paused(self):
        return bool(self.state.get("paused"))

    # ---------- events & logs ----------

    def event(self, text, platform="", symbol="", amount=None, price=None, pot=None):
        stamp = dt.datetime.now(S.UK)
        with self.lock:
            self.events.append({"t": now_ms(), "text": f"{PLATFORM_LABELS.get(platform, '')} {text} {symbol}".strip(),
                                "platform": platform})
        path = data_file(LOG_NAME)
        new = not os.path.exists(path)
        try:
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["uk_time", "platform", "mode", "event", "symbol", "amount_usd",
                                "price", "pot_usd", "pot_gbp", "gbp_usd_rate"])
                r = self.runners.get(platform)
                w.writerow([stamp.strftime("%Y-%m-%d %H:%M"), platform, r.adapter.mode if r else "",
                            text, symbol, "" if amount is None else f"{amount:.2f}",
                            "" if price is None else price, "" if pot is None else f"{pot:.2f}",
                            "" if pot is None else f"{pot / S.GBP_TO_USD:.2f}", f"{S.GBP_TO_USD:.4f}"])
        except OSError:
            pass
        print(f"[{stamp:%H:%M}] {PLATFORM_LABELS.get(platform, '')} {text} {symbol}".replace("  ", " "))

    # ---------- pause / resume ----------

    def pause(self, close_all=False):
        with self.lock:
            self.state["paused"] = True
        self.save_state()
        self.event("PAUSED: no new trades" + (" - closing all open trades" if close_all else
                                                " - open trades keep their stop-loss and take-profit"))
        if close_all:
            for r in list(self.runners.values()):
                for pid, p in list(r.pot["positions"].items()):
                    try:
                        q = r.prices.get(p["symbol"], {})
                        px = q.get("ask" if p.get("side") == "short" else "bid", p["open_rate"])
                        r.adapter.close_trade(dict(p, id=pid))
                        self.record_close(r, pid, self._proceeds(p, px), "paused by you")
                    except Exception as e:
                        self.event(f"COULDN'T CLOSE ({str(e)[:120]}) - close it on {r.label}", r.key, p["symbol"])
            self.save_state()

    def resume(self):
        with self.lock:
            self.state["paused"] = False
        self.save_state()
        self.event("RESUMED: looking for trades again")
        self._wake.set()

    # ---------- trades ----------

    @staticmethod
    def _proceeds(p, px):
        if p.get("side") == "short":
            return p["amount"] + p["units"] * (p["open_rate"] - px)
        return p["units"] * px

    def record_close(self, r, pid, proceeds, reason):
        with self.lock:
            p = r.pot["positions"].pop(pid)
            r.pot["cash_usd"] += proceeds
            r.pot["closed"] += 1
            profit = proceeds - p["amount"]
            if profit > 0:
                r.pot["wins"] += 1
            self.trades_today.append({"t": now_ms(), "symbol": p["symbol"], "profit": round(profit, 4),
                                      "reason": reason, "side": p.get("side", "long"), "platform": r.key})
        if p.get("features"):
            e = p["open_rate"]
            hi, lo = p.get("hi", e), p.get("lo", e)
            fav, adv = ((e / lo - 1), (e / hi - 1)) if p.get("side") == "short" else ((hi / e - 1), (lo / e - 1))
            try:
                write_journal(data_file(JOURNAL_NAME), [dict(
                    p["features"], symbol=p["symbol"], sector=S.SECTORS.get(p["symbol"], "other"),
                    opened=dt.datetime.fromtimestamp(p["opened"], S.UK).strftime("%Y-%m-%d %H:%M"),
                    confidence=p.get("confidence"), sl_pct=p.get("sl_pct"), tp_pct=p.get("tp_pct"),
                    news_score=p.get("features", {}).get("news_score"),
                    news_catalyst=p.get("news_catalyst"), news_takeaway=p.get("news_takeaway"),
                    reason=reason, hold_min=int((time.time() - p["opened"]) / 60),
                    best_pct=round(fav * 100, 3), worst_pct=round(adv * 100, 3),
                    profit_usd=round(profit, 4), profit_pct=round(profit / p["amount"] * 100, 3),
                    won=int(profit > 0))], platform=r.label, trade_mode=r.adapter.mode)
            except OSError:
                pass
        verb = "CLOSED SHORT" if p.get("side") == "short" else "SOLD"
        self.event(f"{verb} ({reason}) {'+' if profit >= 0 else '-'}{money(abs(profit))}", r.key,
                   p["symbol"], proceeds)

    def start_new_day_if_needed(self, r, now):
        today = S.trading_day(now).isoformat()
        if r.pot["day"] == today:
            return
        r.pot["day"] = today
        r.pot["day_start_usd"] = r.pot["cash_usd"] + sum(p["amount"] for p in r.pot["positions"].values())
        r.pot_history.clear()
        with self.lock:
            self.trades_today = collections.deque((t for t in self.trades_today if t["platform"] != r.key),
                                                  maxlen=200)
        self.event(f"New trading day {today}: pot {money(r.pot['day_start_usd'])}", r.key)

    # ---------- shared signals ----------

    def data_runner(self):
        for k in DATA_PREFERENCE:
            r = self.runners.get(k)
            if r and r.ready:
                return r
        return None

    def candles(self, r, sym, hours=24):
        bucket = int(time.time() // 300)
        key = (r.key, sym)
        hit = self._candle_cache.get(key)
        if hit and hit[0] == bucket:
            return hit[1]
        try:
            cs = r.adapter.candles(sym, hours)
        except Exception:
            cs = hit[1] if hit else []
        self._candle_cache[key] = (bucket, cs)
        return cs

    def compute_signals(self, now_utc):
        """Market mood + every possible trade, worked out once per minute."""
        dr = self.data_runner()
        if dr is None:
            return None
        s = S.STRATEGY
        ref_dt, ref_label = S.reference_time(now_utc)
        all_c = {sym: self.candles(dr, sym) for sym in self.symbols()}
        prices = dr.prices
        up = total = 0
        moves = {}
        for sym, cs in all_c.items():
            if sym == S.MARKET_SYMBOL or not cs or sym not in prices:
                continue
            ref = S.price_at(cs, ref_dt)
            if ref:
                total += 1
                up += prices[sym]["bid"] > ref
                moves[sym] = (prices[sym]["bid"] / ref - 1) * 100
        spy = all_c.get(S.MARKET_SYMBOL) or []
        w_ok, w_dir, w_text = S.weather_ok([c["close"] for c in spy], s)
        self.weather = {"ok": w_ok, "direction": w_dir, "text": w_text, "on": bool(s.get("use_weather"))}
        if time.time() - self._learn_at > 1800:
            self._learn_at = time.time()
            self.learning = S.learn_table(self._journal_rows(), s)
        spy_last = prices.get(S.MARKET_SYMBOL, {}).get("bid")
        spy_ref = S.price_at(spy, ref_dt)
        hour = spy[-12:]
        spy_avg = sum(c["close"] for c in hour) / len(hour) if hour else None
        score, parts = S.market_mood(spy_last, spy_ref, spy_avg, up, total)
        needed = s["market_score_needed"]
        bears = S.bear_score(parts)
        market_up = (not s["use_market"]) or score >= needed
        market_down = (not s["use_market"]) or bears >= needed
        mood_text = (f"Market mood {score}/3" + (f", {bears}/3 negative" if s["allow_shorts"] else "")
                     + f" (needs {needed}): " + " · ".join(f"{d} {'✓' if ok else '✗'}" for d, ok in parts)
                     + f" (since {ref_label})")
        sectors = collections.defaultdict(list)
        for sym, mv in moves.items():
            sectors[S.SECTORS.get(sym, "other")].append((sym, mv))
        spy_move = (spy_last / spy_ref - 1) * 100 if (spy_last and spy_ref) else None

        counts = {"checked": 0, "rising": 0, "moving": 0, "dipped": 0, "bouncing": 0}
        closest = None
        cands = []
        news_on = self.cfg.get("news_enabled", True)
        for sym in self.watchlist():
            cs = all_c.get(sym) or []
            if sym not in prices or not cs:
                continue
            if (now_utc - S.parse_time(cs[-1]["time"])).total_seconds() > 20 * 60:
                continue          # stale prices: market closed for this share
            ask, bid = prices[sym]["ask"], prices[sym]["bid"]
            recent = cs[-60:]
            chk = S.rule_checks(recent, ask, s)
            if chk:
                counts["checked"] += 1
                for k in ("rising", "moving", "dipped", "bouncing"):
                    counts[k] += chk[k]
                if chk["rising"] and chk["moving"] and not chk["dipped"]:
                    if closest is None or chk["gap_pct"] < closest[1]:
                        closest = (sym, chk["gap_pct"])
            ref = S.price_at(cs, ref_dt)
            rs = ((bid / ref) - (spy_last / spy_ref)) * 100 if (ref and spy_ref and spy_last) else None
            side = f = None
            if S.should_buy(recent, ask, s, market_up):
                side, entry = "long", ask
                f = S.trade_features(recent, ask, s, side, score, rs, now_utc)
            elif s["allow_shorts"] and S.should_short(recent, bid, s, market_down):
                side, entry = "short", bid
                f = S.trade_features(S.mirror(recent), 1 / bid, s, side, bears, None if rs is None else -rs, now_utc)
            if not side:
                continue
            f["learn_points"] = S.learn_points(self.learning, f)
            guard = None
            if news_on:
                f["news_score"] = self.news.news_score(sym, side, now_utc)
                guard = self.news.guard(sym, now_utc)
                latest = (self.news.for_symbol(sym, 24, now_utc) or [None])[0]
            else:
                latest = None
            cands.append({"symbol": sym, "side": side, "entry": entry, "features": f,
                          "confidence": S.confidence(f), "sector": S.SECTORS.get(sym, "other"),
                          "guard": guard["key_takeaway"] if guard else None,
                          "news_takeaway": latest["key_takeaway"] if latest else None,
                          "news_catalyst": latest["catalyst"] if latest else None})
        cands.sort(key=lambda c: -c["confidence"])
        with self.lock:
            self.mood = {"score": score, "needed": needed, "text": mood_text, "bears": bears,
                         "parts": [[d, ok] for d, ok in parts], "since": ref_label,
                         "market_up": market_up, "market_down": market_down}
            self.mood_history.append([now_ms(), score, bears, up, total,
                                      None if spy_move is None else round(spy_move, 3)])
            self.sectors = {k: {"avg": round(sum(m for _, m in v) / len(v), 3),
                                "shares": sorted([[a, round(m, 2)] for a, m in v], key=lambda x: -x[1])}
                            for k, v in sectors.items()}
            self.candidates = [{k: c[k] for k in ("symbol", "side", "confidence", "sector", "guard",
                                                  "news_takeaway")} | {"news_score": c["features"].get("news_score")}
                               for c in cands[:8]]
        return {"cands": cands, "counts": counts, "closest": closest, "mood_text": mood_text,
                "market_up": market_up, "market_down": market_down, "weather_ok": w_ok, "weather_text": w_text}

    def _journal_rows(self):
        path = data_file(JOURNAL_NAME)
        if not os.path.exists(path):
            return []
        try:
            with open(path, newline="", encoding="utf-8") as f:
                return list(csv.DictReader(f))
        except OSError:
            return []

    # ---------- one platform's minute ----------

    def manage_positions(self, r, now_utc):
        s = S.STRATEGY
        acct = r.adapter.account()
        r.cash_reported = acct["cash"]
        live_by_id = {str(p["id"]): p for p in acct["positions"]}
        for pid, p in list(r.pot["positions"].items()):
            q = r.prices.get(p["symbol"], {})
            short = p.get("side") == "short"
            px = q.get("ask" if short else "bid", p["open_rate"])
            if pid not in live_by_id:
                if (px <= p["tp"] * 1.001) if short else (px >= p["tp"] * 0.999):
                    sold, why = p["tp"], "take-profit"
                elif (px >= p["sl"] * 0.999) if short else (px <= p["sl"] * 1.001):
                    sold, why = p["sl"], "stop-loss"
                else:
                    sold, why = px, f"closed on {r.label}"
                self.record_close(r, pid, self._proceeds(p, sold), why)
                continue
            p["peak"] = min(p.get("peak", p["open_rate"]), px) if short else max(p.get("peak", p["open_rate"]), px)
            p["hi"] = max(p.get("hi", p["open_rate"]), px)
            p["lo"] = min(p.get("lo", p["open_rate"]), px)
            held = (time.time() - p["opened"]) / 60
            smart = S.smart_exit(p.get("side", "long"), p["open_rate"], px, p["peak"], held,
                                 p.get("cost_rt", 0.1), s)
            why = None
            end_of_day = S.past_sell_time(now_utc) or (
                r.adapter.regular_hours_only and now_utc.astimezone(S.NEW_YORK).time() >= dt.time(15, 50))
            if end_of_day:
                why = "end of day"
            elif held >= s["max_hold_min"]:
                why = "time limit"
            elif smart:
                why = smart
            elif not p.get("server_exits", True) and ((px >= p["sl"]) if short else (px <= p["sl"])):
                why = "stop-loss"
            elif not p.get("server_exits", True) and ((px <= p["tp"]) if short else (px >= p["tp"])):
                why = "take-profit"
            elif short:
                why = S.exit_reason(1 / p["open_rate"], 1 / p["open_rate"], 1 / px, 1 / p["peak"], s,
                                    S.winding_down(now_utc))
            else:
                why = S.exit_reason(p["open_rate"], p["open_rate"], px, p["peak"], s, S.winding_down(now_utc))
            if why:
                try:
                    r.adapter.close_trade(dict(p, id=pid))
                    self.record_close(r, pid, self._proceeds(p, px), why)
                except BrokerError as e:
                    self.event(f"CLOSE FAILED ({str(e)[:120]})", r.key, p["symbol"])

        # Orders that haven't turned into positions yet
        tracked = set(r.pot["positions"])
        for order in list(r.pot["pending"]):
            match = next((lp for k, lp in live_by_id.items()
                          if k not in tracked and lp["symbol"] == order["symbol"]), None)
            if match:
                pid = str(match["id"])
                amount = float(match.get("amount") or order["amount"]) or order["amount"]
                rate = float(match.get("open_rate") or order["entry"])
                units = float(match.get("units") or amount / rate)
                r.pot["positions"][pid] = {
                    "symbol": order["symbol"], "units": units, "open_rate": rate, "amount": amount,
                    "sl": order["sl"], "tp": order["tp"], "opened": time.time(), "peak": rate,
                    "side": order.get("side", "long"), "features": order.get("features"),
                    "confidence": order.get("confidence"), "sl_pct": order.get("sl_pct"),
                    "tp_pct": order.get("tp_pct"), "hi": rate, "lo": rate,
                    "server_exits": order.get("server_exits", True),
                    "news_takeaway": order.get("news_takeaway"), "news_catalyst": order.get("news_catalyst"),
                    "cost_rt": order.get("cost_rt", 0.1),
                    "instrument_id": match.get("instrument_id"), "conid": match.get("conid")}
                r.pot["cash_usd"] -= amount
                r.pot["pending"].remove(order)
                tracked.add(pid)
                self.event("OPENED SHORT" if order.get("side") == "short" else "BOUGHT", r.key,
                           order["symbol"], amount, rate)
            elif time.time() - order["sent"] > 10 * 60:
                r.pot["pending"].remove(order)
                self.event(f"ORDER NEVER FILLED - check {r.label}", r.key, order["symbol"])
        return acct

    def open_new_trades(self, r, sig, now_utc, acct):
        s = S.STRATEGY
        pot = r.pot_value()
        if self.paused:
            r.why = "Paused: no new trades. Press Resume when you're ready."
            return
        if not S.in_buying_window(now_utc, s):
            r.why = ("Sitting out the first hour after the US open (worst hour in backtests)"
                     if S.opening_rush(now_utc) else S.phase_text(now_utc)[0])
            return
        if r.adapter.regular_hours_only and S.outside_us_hours(now_utc):
            r.why = f"{r.label} only trades in normal US hours (14:30-21:00 UK)."
            return
        if pot < r.pot["start_usd"] * S.STOP_BUYING_BELOW_PCT / 100:
            r.why = "Pot is below the safety level (half the start): no new trades."
            return
        if pot < r.pot["day_start_usd"] * (1 - S.MAX_LOSS_PER_DAY_PCT / 100):
            r.why = "Today's loss limit reached: no new trades today."
            return
        if sig is None:
            r.why = "Waiting for price data."
            return
        if not sig.get("weather_ok", True):
            r.why = f"Sitting out: the market is choppy, so no new trades. {sig['weather_text']}"
            return
        ev = self.brief.event_block(now_utc) if s.get("use_daily_brief") else None
        if ev:
            r.why = (f"Sitting out: {ev['name']} at {ev['time_uk']} UK (no new trades {ev['before']} min before "
                     f"to {ev['after']} min after, from the daily brief).")
            return
        size = S.trade_size_usd(pot, r.adapter.min_trade_usd)
        spare = r.pot["cash_usd"] - r.pot["bank"].get("banked", 0.0) - sum(o["amount"] for o in r.pot["pending"])
        if r.adapter.is_real_money:
            spare = min(spare, acct["cash"])
        busy = {p["symbol"] for p in r.pot["positions"].values()} | {o["symbol"] for o in r.pot["pending"]}
        open_sectors = collections.Counter(S.SECTORS.get(p["symbol"], "other")
                                           for p in list(r.pot["positions"].values()) + r.pot["pending"])
        best_skipped = None
        for c in sig["cands"]:
            sym, side = c["symbol"], c["side"]
            if sym in busy or sym not in r.prices:
                continue
            if side == "short" and not r.adapter.supports_shorts:
                continue
            if c["confidence"] < s["min_confidence"]:
                best_skipped = best_skipped or (sym, side, c["confidence"], "score too low")
                continue
            if c["guard"]:
                best_skipped = best_skipped or (sym, side, c["confidence"], f"risky news: {c['guard'][:60]}")
                continue
            avoid = self.brief.avoid(sym, now_utc) if s.get("use_daily_brief") else None
            if avoid:
                best_skipped = best_skipped or (sym, side, c["confidence"], f"The daily brief says avoid today: {avoid[:60]}")
                continue
            if s.get("use_earnings_block") and self.earnings.reporting_today(sym, now_utc):
                best_skipped = best_skipped or (sym, side, c["confidence"],
                                                f"reports results today ({self.earnings.reporting_today(sym, now_utc)})")
                continue
            if open_sectors[c["sector"]] >= s["max_per_sector"]:
                best_skipped = best_skipped or (sym, side, c["confidence"], f"already holding {c['sector']}")
                continue
            if spare < size:
                break
            q = r.prices[sym]
            entry = q["ask"] if side == "long" else q["bid"]
            sl, tp, sl_pct, tp_pct = S.exit_levels(entry, c["features"], s, side)
            mid = (q["ask"] + q["bid"]) / 2
            spread_pct = (q["ask"] - q["bid"]) / mid * 100 if mid else 0.0
            cost_rt = S.round_trip_cost_pct(spread_pct, side, S.outside_us_hours(now_utc), s,
                                            cfd_broker=(r.key == "etoro"))
            ok, why_not = S.worth_it(tp_pct, cost_rt, s)
            if not ok:
                best_skipped = best_skipped or (sym, side, c["confidence"], why_not)
                continue
            try:
                res = r.adapter.open_trade(sym, side, size, sl, tp, entry)
            except BrokerError as e:
                self.event(f"ORDER REJECTED ({side}): {str(e)[:160]}", r.key, sym)
                continue
            r.pot["pending"].append({"symbol": sym, "amount": size, "side": side, "entry": entry,
                                     "sl": round(sl, 4), "tp": round(tp, 4), "sent": time.time(),
                                     "features": c["features"], "confidence": c["confidence"],
                                     "sl_pct": sl_pct, "tp_pct": tp_pct,
                                     "server_exits": bool(res.get("server_exits", True)),
                                     "news_takeaway": c.get("news_takeaway"),
                                     "news_catalyst": c.get("news_catalyst"), "cost_rt": round(cost_rt, 3)})
            spare -= size
            busy.add(sym)
            open_sectors[c["sector"]] += 1
            self.event(f"{'SHORT ORDER SENT' if side == 'short' else 'ORDER SENT'} (confidence {c['confidence']:.0f})",
                       r.key, sym, size, entry)
        counts = sig["counts"]
        if spare < size:
            r.why = f"Not enough spare cash for a {money(size)} trade (bot has {money(max(spare, 0))})."
        elif not sig.get("weather_ok", True):
            r.why = f"Sitting out: the market is choppy. {sig['weather_text']}"
        elif not sig["market_up"] and not (s["allow_shorts"] and sig["market_down"]):
            r.why = "Holding off. " + sig["mood_text"]
        else:
            r.why = (f"Watching {counts['checked']} shares: {counts['rising']} rising, {counts['moving']} moving "
                     f"enough, {counts['dipped']} dipped, {counts['bouncing']} bouncing")
            if best_skipped:
                r.why += (f". Best setup: {best_skipped[0]} {best_skipped[1]}, confidence {best_skipped[2]:.0f} "
                          f"({best_skipped[3]}; needs {s['min_confidence']})")
            elif sig["closest"]:
                cl = sig["closest"]
                r.why += (f". Closest: {cl[0]}, needs to dip {cl[1]:.2f}% more" if cl[1] >= 0.01
                          else f". Closest: {cl[0]}, right on the edge")

    # ---------- the minute loop ----------

    def tick(self):
        now_utc = dt.datetime.now(dt.timezone.utc)
        self.phase = S.phase_text(now_utc)
        runners = [r for r in self.runners.values()]
        for r in runners:
            if not r.ready:
                r.start()
            if r.ready:
                try:
                    r.adapter.keepalive()
                    r.prices = r.adapter.prices(self.symbols())
                    fx = r.adapter.fx_gbp_usd()
                    if fx:
                        S.set_fx(fx)
                    stamp = now_ms()
                    if r is self.data_runner():
                        for sym, q in r.prices.items():
                            series = self.price_history.setdefault(sym, [])
                            series.append([stamp, q["bid"]])
                            del series[:-400]
                except Exception as e:
                    r.status, r.error = "error", str(e)[:300]
                    self.errors += 1
        try:
            self.brief.refresh()
            if S.STRATEGY.get("use_daily_brief") and self.brief.today(now_utc) and self.brief.fed_to_news != self.brief.path_key():
                self.news.add_analysed(self.brief.news_items(now_utc))
                self.brief.fed_to_news = self.brief.path_key()
                b = self.brief.summary(now_utc)
                self.event(f"Daily brief loaded: {b['shares']} shares"
                           + (f", avoid {', '.join(b['avoid'])}" if b["avoid"] else "")
                           + (f", sitting out {', '.join(e['name'] + ' ' + e['time_uk'] for e in b['events'])}" if b["events"] else ""))
        except Exception as e:
            self.errors += 1
            self.brief.problem = f"Daily brief problem: {str(e)[:100]}"
        if S.STRATEGY.get("use_earnings_block") and runners:
            try:
                self.earnings.refresh()
            except Exception:
                self.errors += 1
        if self.cfg.get("news_enabled", True) and runners:
            try:
                self.news.refresh(self.watchlist(), [r.adapter for r in runners if r.ready])
            except Exception:
                self.errors += 1
        try:
            sig = self.compute_signals(now_utc)
        except Exception as e:
            sig = None
            self.errors += 1
            self.event(f"Signal error: {str(e)[:120]}")
        for r in runners:
            if not r.ready:
                r.why = f"Not connected: {r.error or 'checking...'}"
                continue
            try:
                self.start_new_day_if_needed(r, now_utc)
                acct = self.manage_positions(r, now_utc)
                pot = r.pot_value()
                if not r.pot["positions"] and not r.pot["pending"]:
                    locked = S.update_bank(r.pot["bank"], pot)
                    if locked > 0:
                        self.event(f"LOCKED AWAY {money(locked)} (total {money(r.pot['bank']['banked'])})",
                                   r.key, pot=pot)
                self.open_new_trades(r, sig, now_utc, acct)
                r.pot_history.append([now_ms(), round(r.pot_value(), 4)])
                r.status, r.error = "connected", None
            except Exception as e:
                r.status, r.error = "error", str(e)[:300]
                self.errors += 1
                traceback.print_exc()
        self.ticks += 1
        self.last_tick_ms = now_ms()
        self.save_state()

    def loop(self):
        self.event("Money Bot started" + (" (PAUSED - press Resume to trade)" if self.paused else ""))
        while not self._stop.is_set():
            started = time.time()
            try:
                self.tick()
            except Exception as e:
                self.errors += 1
                self.event(f"Problem this minute: {str(e)[:160]} (trying again next minute)")
            self._wake.wait(max(5, CHECK_EVERY_SECONDS - (time.time() - started)))
            self._wake.clear()

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self.loop, name="engine", daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def nudge(self):
        self._wake.set()

    # ---------- dashboard snapshot ----------

    def alltime(self):
        path = data_file(JOURNAL_NAME)
        out = {"trades": 0, "wins": 0, "profit": 0.0, "curve": [], "days": [], "stance": {}, "side": {},
               "hours": {}, "platform": {}}
        if not os.path.exists(path):
            return out
        try:
            with open(path, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except OSError:
            return out
        run = 0.0
        days = collections.OrderedDict()
        for r in rows:
            try:
                p = float(r["profit_usd"])
            except (KeyError, ValueError, TypeError):
                continue
            won = r.get("won") == "1"
            run += p
            out["trades"] += 1
            out["wins"] += won
            out["curve"].append([r.get("opened", ""), round(run, 4)])
            d = days.setdefault((r.get("opened") or "")[:10], [0.0, 0])
            d[0] += p
            d[1] += 1
            try:
                m = int(float(r.get("mins_since_open") or 0))
                when = "US hours" if 0 <= m < 390 else "outside US hours"
            except ValueError:
                when = "?"
            for key, val in (("stance", r.get("stance") or "?"), ("side", r.get("side") or "long"),
                             ("hours", when), ("platform", r.get("platform") or "eToro")):
                g = out[key].setdefault(val, [0, 0, 0.0])
                g[0] += 1
                g[1] += won
                g[2] += p
        out["profit"] = round(run, 4)
        out["days"] = [[k, round(v[0], 4), v[1]] for k, v in days.items()]
        return out

    def snapshot(self):
        now = time.time()
        with self.lock:
            runners = [r.view() for r in self.runners.values()]
            per_min = collections.Counter(int(t // 60) for t in API_TIMES if t > now - 3600)
            cur = int(now // 60)
            snap = {
                "version": APP_VERSION, "paused": self.paused, "phase": self.phase[0], "live": self.phase[1],
                "plan": S.plan_text(), "stance": S.STANCE, "stance_label": S.STANCES[S.STANCE]["label"],
                "shorts": bool(S.STRATEGY["allow_shorts"]), "fx": S.GBP_TO_USD,
                "bank_from_gbp": S.BANK_FROM_GBP, "min_confidence": S.STRATEGY["min_confidence"],
                "started_ms": self.started_ms, "runners": runners,
                "platform_keys": [r["key"] for r in runners],
                "any_real_money": any(r["real_money"] for r in runners),
                "events": list(self.events)[-60:], "trades": list(self.trades_today),
                "mood": self.mood, "mood_history": list(self.mood_history), "sectors": self.sectors,
                "candidates": self.candidates, "prices": self.price_history,
                "guards": {"weather": self.weather,
                           "learning": {k: self.learning.get(k) for k in ("active", "trades", "need")},
                           "earnings": self.earnings.today_list(self.watchlist()),
                           "earnings_error": self.earnings.error,
                           "brief": self.brief.summary(),
                           "rules": {k: bool(S.STRATEGY.get(k)) for k in S.LOSS_CUTTING_KEYS}},
                "news": self.news.radar(self.watchlist()) if self.cfg.get("news_enabled", True) else [],
                "news_method": self.news.method, "news_error": self.news.last_error,
                "news_enabled": self.cfg.get("news_enabled", True),
                "system": {"ticks": self.ticks, "errors": self.errors, "last_tick_ms": self.last_tick_ms,
                           "api_per_min": [per_min.get(m, 0) for m in range(cur - 59, cur + 1)],
                           "api_total": len(API_TIMES)},
                "setup_done": bool(self.cfg.get("setup_done")),
            }
        snap["alltime"] = self.alltime()
        return snap
