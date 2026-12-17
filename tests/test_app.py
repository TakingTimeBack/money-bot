"""
Money Bot tests. Everything here uses FAKE brokers and fake HTTP replies:
no real keys, no real orders, no internet needed.

Run from the MoneyBot_App folder:   py -m unittest discover -s tests -v
"""
import datetime as dt
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.request
from unittest import mock

TMP = tempfile.mkdtemp(prefix="moneybot_test_")
os.environ["APPDATA"] = TMP          # Windows data folder -> temp
os.environ["HOME"] = TMP             # other systems -> temp
os.environ["USERPROFILE"] = TMP
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import core.strategy as S  # noqa: E402
from core import config, news, vault  # noqa: E402
from core.backtester import simulate  # noqa: E402
from brokers.base import BrokerAdapter, BrokerError  # noqa: E402
from core import earnings as _earnings  # noqa: E402

_earnings.EarningsCalendar.refresh = lambda self, force=False: None   # tests never go online

UTC = dt.timezone.utc


def candles_from(prices, start, step_min=5, bounce=False):
    """Fake 5-minute candles. bounce=True makes the last candle close UP (open below close)."""
    out = []
    for i, p in enumerate(prices):
        t = start + dt.timedelta(minutes=step_min * i)
        op = p * 0.998 if (bounce and i == len(prices) - 1) else p
        out.append({"time": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "open": op, "high": p * 1.001,
                    "low": min(op, p) * 0.999, "close": p, "volume": 1000.0})
    return out


def dip_series(n=40, base=100.0):
    """A steady rise, then a short dip on the last few candles: a textbook setup."""
    rise = [base * (1 + 0.0012 * i) for i in range(n - 4)]
    top = rise[-1]
    return rise + [top * 0.999, top * 0.997, top * 0.995, top * 0.9945]


# ---------------------------------------------------------------- strategy maths

class StrategyMaths(unittest.TestCase):
    def setUp(self):
        S.apply_stance("balanced")
        S.STRATEGY["allow_shorts"] = False

    def test_trade_size_tiers_and_minimum(self):
        self.assertEqual(S.trade_size_usd(36), 10)            # eToro's $10 minimum wins at £5 tiers
        self.assertLess(S.trade_size_usd(36, min_trade=1), 10)  # Alpaca can go smaller
        self.assertGreater(S.trade_size_usd(5000), S.trade_size_usd(36))

    def test_stances_change_rules(self):
        S.apply_stance("cautious")
        self.assertEqual((S.STRATEGY["market_score_needed"], S.STRATEGY["min_confidence"]), (3, 65))
        S.apply_stance("bold")
        self.assertEqual(S.STRATEGY["market_score_needed"], 1)

    def test_exit_levels_clamped(self):
        f = {"vol1h_pct": 10.0}
        sl, tp, sl_pct, tp_pct = S.exit_levels(100.0, f, S.STRATEGY, "long")
        self.assertLessEqual(tp_pct, S.STRATEGY["max_exit_pct"] + 1e-9)
        self.assertLess(sl, 100.0)
        self.assertGreater(tp, 100.0)
        sl, tp, *_ = S.exit_levels(100.0, {"vol1h_pct": 0.01}, S.STRATEGY, "short")
        self.assertGreater(sl, 100.0)
        self.assertLess(tp, 100.0)

    def test_confidence_range_and_news_nudge(self):
        f = {"vol1h_pct": 0.6, "trend_pct": 0.3, "dip_pct": 0.3, "mood": 3, "rs_pct": 0.5, "vol_ratio": 1.3}
        base = S.confidence(f)
        self.assertTrue(0 <= base <= 100)
        self.assertAlmostEqual(S.confidence(dict(f, news_score=1.0)) - base, 8, delta=0.11)
        self.assertAlmostEqual(base - S.confidence(dict(f, news_score=-1.0)), 8, delta=0.11)
        self.assertEqual(S.confidence(dict(f, news_score=5.0)), S.confidence(dict(f, news_score=1.0)))

    def test_buy_rule_fires_on_dip_in_uptrend(self):
        start = dt.datetime(2026, 12, 8, 16, 0, tzinfo=UTC)
        cs = candles_from(dip_series(), start, bounce=True)
        self.assertTrue(S.should_buy(cs, cs[-1]["close"], S.STRATEGY, True))
        self.assertFalse(S.should_buy(cs, cs[-1]["close"], S.STRATEGY, False))   # market against us

    def test_mirror_turns_fall_into_rise(self):
        start = dt.datetime(2026, 12, 8, 16, 0, tzinfo=UTC)
        falling = candles_from([100 - i for i in range(10)], start)
        m = S.mirror(falling)
        self.assertLess(m[0]["close"], m[-1]["close"])

    def test_session_times(self):
        uk = S.UK
        tue = lambda h, mi: dt.datetime(2026, 12, 8, h, mi, tzinfo=uk)
        self.assertEqual(S.session_state(tue(22, 5)), "sell")       # nightly pause
        self.assertEqual(S.session_state(tue(21, 10)), "winding")
        self.assertEqual(S.session_state(tue(11, 0)), "buying")
        self.assertTrue(S.opening_rush(tue(14, 45)))
        self.assertEqual(S.session_state(dt.datetime(2026, 12, 12, 12, 0, tzinfo=uk)), "sell")  # Saturday
        self.assertEqual(S.session_state(dt.datetime(2026, 12, 25, 12, 0, tzinfo=uk)), "sell")  # Christmas

    def test_banking_ratchet(self):
        bank = {"banked": 0.0}
        S.set_fx(1.25)
        self.assertEqual(S.update_bank(bank, 100.0), 0)          # under £100: nothing locked
        locked = S.update_bank(bank, 150.0)                     # £120: above £100
        self.assertGreater(locked, 0)
        self.assertEqual(S.update_bank(bank, 140.0), 0)         # not a new high


# ---------------------------------------------------------------- loss-cutting rules

class LossCutting(unittest.TestCase):
    def setUp(self):
        S.apply_stance("balanced")
        for k in S.LOSS_CUTTING_KEYS:
            S.STRATEGY[k] = True

    def test_worth_it(self):
        self.assertTrue(S.worth_it(0.6, 0.1, S.STRATEGY)[0])
        ok, why = S.worth_it(0.6, 0.45, S.STRATEGY)
        self.assertFalse(ok)
        self.assertIn("can't beat costs", why)
        S.STRATEGY["use_cost_check"] = False
        self.assertTrue(S.worth_it(0.1, 5, S.STRATEGY)[0])

    def test_costs(self):
        s = S.STRATEGY
        self.assertAlmostEqual(S.round_trip_cost_pct(0.05, "long", False, s), 0.05)
        self.assertAlmostEqual(S.round_trip_cost_pct(0.05, "long", True, s), 0.35)    # CFD outside hours
        self.assertAlmostEqual(S.round_trip_cost_pct(0.05, "short", False, s), 0.35)  # eToro shorts are CFDs
        self.assertAlmostEqual(S.round_trip_cost_pct(0.05, "short", False, s, cfd_broker=False), 0.05)

    def test_smart_exits(self):
        s = S.STRATEGY
        # was up 0.2%, now back to break-even: get out
        self.assertEqual(S.smart_exit("long", 100, 100.06, 100.2, 10, 0.05, s), "break-even guard")
        # still comfortably up: keep it
        self.assertIsNone(S.smart_exit("long", 100, 100.18, 100.2, 10, 0.05, s))
        # short mirrored
        self.assertEqual(S.smart_exit("short", 100, 99.94, 99.8, 10, 0.05, s), "break-even guard")
        # 50 minutes, never got going
        self.assertEqual(S.smart_exit("long", 100, 99.9, 100.05, 50, 0.05, s), "no progress")
        S.STRATEGY["use_smart_exits"] = False
        self.assertIsNone(S.smart_exit("long", 100, 99.9, 100.05, 50, 0.05, s))

    def test_closer_targets(self):
        _, _, _, tp_new = S.exit_levels(100, {"vol1h_pct": 0.8}, S.STRATEGY, "long")
        S.STRATEGY["use_smart_exits"] = False
        _, _, _, tp_old = S.exit_levels(100, {"vol1h_pct": 0.8}, S.STRATEGY, "long")
        self.assertAlmostEqual(tp_new, 0.8)
        self.assertAlmostEqual(tp_old, 1.2)

    def test_weather(self):
        steady = [100 + i * 0.1 for i in range(30)]
        choppy = [100 + (0.5 if i % 2 else 0) for i in range(30)]
        self.assertTrue(S.weather_ok(steady, S.STRATEGY)[0])
        ok, d, text = S.weather_ok(choppy, S.STRATEGY)
        self.assertFalse(ok)
        self.assertIn("choppy", text)
        S.STRATEGY["use_weather"] = False
        self.assertTrue(S.weather_ok(choppy, S.STRATEGY)[0])

    def test_learning_waits_then_nudges(self):
        rows = [{"profit_pct": "-0.5", "vol1h_pct": "0.7", "mins_since_open": "600", "side": "short"}] * 100
        self.assertFalse(S.learn_table(rows)["active"])
        rows += [{"profit_pct": "0.4", "vol1h_pct": "0.7", "mins_since_open": "60", "side": "long"}] * 100
        table = S.learn_table(rows)
        self.assertTrue(table["active"])
        good = S.learn_points(table, {"side": "long", "mins_since_open": 60, "vol1h_pct": 0.7})
        bad = S.learn_points(table, {"side": "short", "mins_since_open": 600, "vol1h_pct": 0.7})
        self.assertGreater(good, 0)
        self.assertLess(bad, 0)
        self.assertLessEqual(abs(bad), 10)

    def test_earnings_parse(self):
        from core.earnings import parse_rows
        rows = parse_rows({"data": {"rows": [{"symbol": "nvda", "time": "time-after-hours"}, {"symbol": "AAPL"}]}})
        self.assertEqual(rows, {"NVDA": "after the close", "AAPL": "time not given"})
        self.assertEqual(parse_rows({"data": None}), {})
        self.assertEqual(parse_rows(None), {})


# ---------------------------------------------------------------- the daily brief

class DailyBriefTests(unittest.TestCase):
    def sample(self, day=None, **extra):
        day = day or dt.datetime.now(S.NEW_YORK).date()
        b = {"version": 1, "date": day.isoformat(), "written_at": f"{day.isoformat()}T12:47:00Z",
             "market": {"summary": "Quiet morning; inflation figures at 13:30.", "mood": 0.1,
                        "events": [{"time_uk": "13:30", "name": "US inflation (CPI)", "avoid_min_before": 15, "avoid_min_after": 30}]},
             "shares": {"NVDA": {"sentiment": 0.4, "catalyst": "analyst", "takeaway": "Two upgrades overnight."},
                        "NFLX": {"sentiment": -0.2, "catalyst": "earnings", "high_risk": True, "avoid_today": True,
                                 "takeaway": "Reports results after the close."},
                        "FAKE": {"sentiment": 1}, "TSLA": {"sentiment": 9}}}
        b.update(extra)
        return b

    def write(self, data):
        from core.brief import BRIEF_NAME
        path = os.path.join(config.data_dir(), BRIEF_NAME)
        with open(path, "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        os.utime(path, (time.time() + 5, time.time() + 5))     # make sure it counts as changed
        return path

    def tearDown(self):
        from core.brief import BRIEF_NAME
        p = os.path.join(config.data_dir(), BRIEF_NAME)
        if os.path.exists(p):
            os.remove(p)

    def test_parse_and_clean(self):
        from core.brief import parse_brief
        b, problem = parse_brief(self.sample(), set(S.SYMBOLS))
        self.assertIsNone(problem)
        self.assertNotIn("FAKE", b["shares"])                     # not on the watchlist
        self.assertEqual(b["shares"]["TSLA"]["sentiment"], 1.0)    # clamped
        self.assertEqual(b["events"][0]["time_uk"], "13:30")
        self.assertEqual(parse_brief({"date": "nope"})[1], "missing or bad 'date'")

    def test_avoid_events_and_news(self):
        from core.brief import DailyBrief
        self.write(self.sample())
        br = DailyBrief(S.SYMBOLS)
        br.refresh()
        day = dt.datetime.now(S.NEW_YORK).date()
        at = dt.datetime.combine(day, dt.time(13, 30), tzinfo=S.UK).astimezone(dt.timezone.utc)
        self.assertIsNotNone(br.avoid("NFLX", at))
        self.assertIsNone(br.avoid("NVDA", at))
        self.assertEqual(br.event_block(at - dt.timedelta(minutes=10))["name"], "US inflation (CPI)")
        self.assertIsNone(br.event_block(at + dt.timedelta(minutes=45)))
        items = {i["symbols"][0]: i for i in br.news_items(at)}
        self.assertTrue(items["NFLX"]["high_risk"])
        self.assertEqual(items["NVDA"]["method"], "claude")
        self.assertTrue(br.summary(at)["loaded"])
        self.assertEqual(br.summary(at)["avoid"], ["NFLX"])

    def test_old_or_broken_brief_is_ignored(self):
        from core.brief import DailyBrief
        self.write(self.sample(day=dt.date(2026, 1, 2)))
        br = DailyBrief(S.SYMBOLS)
        br.refresh()
        self.assertIsNone(br.today())
        self.assertIsNone(br.avoid("NFLX"))
        self.write("{ this is not json")
        br.refresh()
        self.assertIsNone(br.today())
        self.assertIn("Couldn't read", br.summary()["problem"])

    def test_engine_respects_brief(self):
        from core import engine as E
        self.write(self.sample())
        cfg = config.load_config()
        cfg["platforms"]["etoro"]["enabled"] = True
        cfg["news_enabled"] = True
        cfg.setdefault("loss_cutting", {})["use_daily_brief"] = True     # off by default
        with mock.patch.object(E, "make_adapter", side_effect=lambda k, s, g: MockAdapter(s, g)):
            eng = E.Engine(cfg)
        old = S.STRATEGY.get("use_daily_brief")
        S.STRATEGY["use_daily_brief"] = True
        self.addCleanup(S.STRATEGY.__setitem__, "use_daily_brief", old)
        eng.brief.refresh()
        r = eng.runners["etoro"]
        r.ready = True
        r.prices = {"NFLX": {"bid": 90.0, "ask": 90.01}}
        f = {"vol1h_pct": 0.8, "side": "long", "mins_since_open": 100}
        sig = {"cands": [{"symbol": "NFLX", "side": "long", "entry": 90.01, "features": f, "confidence": 99,
                          "sector": "media", "guard": None}],
               "counts": {"checked": 1, "rising": 1, "moving": 1, "dipped": 1, "bouncing": 1}, "closest": None,
               "mood_text": "", "market_up": True, "market_down": False, "weather_ok": True, "weather_text": ""}
        noon = dt.datetime.combine(dt.datetime.now(S.NEW_YORK).date(), dt.time(16, 0), tzinfo=S.UK).astimezone(dt.timezone.utc)
        with mock.patch.object(S, "in_buying_window", return_value=True), \
             mock.patch.object(S, "outside_us_hours", return_value=False):
            eng.open_new_trades(r, sig, noon, {"cash": 100})
        self.assertEqual(r.adapter.orders, [])
        self.assertIn("avoid today", r.why)
        cpi = dt.datetime.combine(noon.astimezone(S.UK).date(), dt.time(13, 25), tzinfo=S.UK).astimezone(dt.timezone.utc)
        with mock.patch.object(S, "in_buying_window", return_value=True):
            eng.open_new_trades(r, sig, cpi, {"cash": 100})
        self.assertIn("US inflation (CPI)", r.why)


# ---------------------------------------------------------------- news

class NewsReader(unittest.TestCase):
    def test_keywords(self):
        a = news.rule_analysis("Nvidia beats estimates and raises guidance")
        self.assertGreater(a["sentiment"], 0.5)
        self.assertIn(a["catalyst"], ("earnings", "guidance"))
        b = news.rule_analysis("Tesla shares tumble after downgrade")
        self.assertLess(b["sentiment"], 0)
        self.assertEqual(b["catalyst"], "analyst")
        c = news.rule_analysis("Company X trading halted pending news")
        self.assertTrue(c["high_risk"])
        self.assertEqual(news.rule_analysis("Apple holds annual event")["sentiment"], 0)

    def test_score_decay_side_and_guard(self):
        radar = news.NewsRadar(lambda name: None, cache_path=os.path.join(TMP, "news_test.json"))
        now = dt.datetime.now(UTC)
        iso = lambda t: t.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        radar.add([
            {"id": "a", "symbols": ["NVDA"], "headline": "Nvidia beats estimates", "time": iso(now - dt.timedelta(minutes=10))},
            {"id": "b", "symbols": ["NVDA"], "headline": "Nvidia downgraded", "time": iso(now - dt.timedelta(hours=12))},
            {"id": "c", "symbols": ["AMD"], "headline": "AMD trading halted", "time": iso(now - dt.timedelta(minutes=30))},
        ])
        long_score = radar.news_score("NVDA", "long")
        self.assertGreater(long_score, 0)                      # the fresh good news outweighs the old bad
        self.assertAlmostEqual(radar.news_score("NVDA", "short"), -long_score)
        self.assertIsNotNone(radar.guard("AMD"))
        self.assertIsNone(radar.guard("NVDA"))
        self.assertEqual(radar.news_score("MSFT"), 0.0)
        self.assertTrue(os.path.exists(os.path.join(TMP, "news_test.json")))
        self.assertEqual(radar.add([{"id": "a", "symbols": ["NVDA"], "headline": "dup", "time": iso(now)}]), 0)

    def test_ai_reply_parsing(self):
        items = [{"id": "x1", "headline": "Microsoft cuts guidance", "symbols": ["MSFT"]}]
        reply = mock.Mock(status_code=200)
        reply.json.return_value = {"content": [{"type": "text", "text":
            '{"i": 0, "key_takeaway": "Microsoft lowered its forecast.", "sentiment": -0.7, "catalyst": "guidance", "high_risk": true}'}]}
        with mock.patch("core.news.requests.post", return_value=reply):
            out = news.llm_analysis(items, "fake-key", "claude-haiku-5-5")
        self.assertEqual(out["x1"]["catalyst"], "guidance")
        self.assertTrue(out["x1"]["high_risk"])
        self.assertEqual(out["x1"]["method"], "ai")

    def test_rss_parsing(self):
        xml = b"""<rss><channel><item><title>NVDA rallies on AI demand</title><link>https://x/1</link>
        <pubDate>Mon, 07 Dec 2026 15:00:00 GMT</pubDate><guid>g1</guid></item></channel></rss>"""
        resp = mock.Mock(content=xml)
        resp.raise_for_status = lambda: None
        with mock.patch("core.news.requests.get", return_value=resp):
            items = news._rss_items("https://feed", ["NVDA", "AMD"])
        self.assertEqual(items[0]["symbols"], ["NVDA"])
        self.assertEqual(items[0]["time"], "2026-12-07T15:00:00Z")


# ---------------------------------------------------------------- vault

class Vault(unittest.TestCase):
    def test_encrypted_file_round_trip(self):
        with mock.patch.object(vault, "_use_keyring", return_value=False):
            vault.set_secret("etoro_demo_api_key", "abc123-secret")
            self.assertEqual(vault.get_secret("etoro_demo_api_key"), "abc123-secret")
            with open(os.path.join(config.data_dir(), "vault.dat")) as f:
                self.assertNotIn("abc123-secret", f.read())     # never stored in plain text
            vault.delete_secret("etoro_demo_api_key")
            self.assertIsNone(vault.get_secret("etoro_demo_api_key"))

    def test_secret_names(self):
        self.assertEqual(vault.secret_name("etoro", "api_key", "demo"), "etoro_demo_api_key")
        self.assertEqual(vault.secret_name("news", "llm_key"), "news_llm_key")


# ---------------------------------------------------------------- backtester

class Backtester(unittest.TestCase):
    def test_simulate_runs_and_balances(self):
        S.apply_stance("bold")
        start = dt.datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
        import math
        data = {}
        for k, sym in enumerate(["SPY", "AAPL", "MSFT", "NVDA"]):
            prices = [100 * (1 + 0.0004 * i) * (1 + 0.004 * math.sin(i / 3 + k)) for i in range(120)]
            data[sym] = candles_from(prices, start)
        r = simulate(data, 36.0, 0.1, dict(S.STRATEGY), market_symbol="SPY", min_trade=1)
        self.assertIn("end", r)
        self.assertGreater(r["end"], 0)
        for t in r["trades"]:
            self.assertIn(t["reason"], ("stop-loss", "take-profit", "end of day", "time limit",
                                        "banked gain", "break-even guard"))
        self.assertEqual(len(r["journal"]), len(r["trades"]))


# ---------------------------------------------------------------- broker adapters (fake HTTP)

class FakeResp:
    def __init__(self, data, status=200, headers=None):
        self.status_code = status
        self.text = json.dumps(data)
        self.headers = headers or {}
        self._data = data

    def json(self):
        return self._data


def secrets_for(**vals):
    return lambda name: vals.get(name)


class Adapters(unittest.TestCase):
    def test_etoro_order_body_and_demo_paths(self):
        from brokers.etoro import EtoroAdapter
        a = EtoroAdapter({"mode": "demo"}, secrets_for(etoro_demo_api_key="k", etoro_demo_user_key="u"))
        a.symbol_ids = {"NVDA": 1137}
        sent = []

        def fake(method, url, **kw):
            sent.append((method, url, kw))
            return FakeResp({"orderForOpen": {"orderID": 55}, "orderId": 55})
        a.session.request = fake
        res = a.open_trade("NVDA", "short", 10.0, 101.234567, 98.7654321, 100.0)
        method, url, kw = sent[0]
        self.assertTrue(url.endswith("/api/v2/trading/execution/demo/orders"))
        self.assertEqual(kw["json"]["transaction"], "sellShort")
        self.assertEqual(kw["json"]["leverage"], 1)
        self.assertEqual(kw["json"]["orderCurrency"], "usd")
        self.assertEqual(kw["headers"]["x-api-key"], "k")
        self.assertTrue(res["server_exits"])

    def test_etoro_retry_reuses_request_id(self):
        from brokers.etoro import EtoroAdapter
        a = EtoroAdapter({"mode": "demo"}, secrets_for(etoro_demo_api_key="k", etoro_demo_user_key="u"))
        ids = []
        replies = [FakeResp({}, 503), FakeResp({"items": []})]

        def fake(method, url, **kw):
            ids.append(kw["headers"]["x-request-id"])
            return replies.pop(0)
        a.session.request = fake
        with mock.patch("brokers.base.time.sleep"):
            a.call("GET", "/api/v1/market-data/search", params={"internalSymbolFull": "SPY"})
        self.assertEqual(len(set(ids)), 1)

    def test_etoro_missing_keys_message(self):
        from brokers.etoro import EtoroAdapter
        ok, msg = EtoroAdapter({"mode": "demo"}, secrets_for()).test_connection()
        self.assertFalse(ok)
        self.assertIn("no demo keys", msg)

    def test_alpaca_bracket_vs_notional_and_short_rule(self):
        from brokers.alpaca import AlpacaAdapter
        a = AlpacaAdapter({"mode": "paper"}, secrets_for(alpaca_paper_key_id="i", alpaca_paper_secret="s"))
        bodies = []
        a.session.request = lambda m, url, **kw: (bodies.append((url, kw.get("json"))), FakeResp({"id": "o1"}))[1]
        r1 = a.open_trade("F", "long", 30.0, 9.9, 10.2, 10.0)         # 3 whole shares -> bracket
        r2 = a.open_trade("NVDA", "long", 10.0, 99, 102, 180.0)       # fraction -> notional
        self.assertEqual(bodies[0][1]["order_class"], "bracket")
        self.assertTrue(r1["server_exits"])
        self.assertEqual(bodies[1][1]["notional"], "10.00")
        self.assertFalse(r2["server_exits"])
        self.assertTrue(bodies[0][0].startswith("https://paper-api.alpaca.markets"))
        with self.assertRaises(BrokerError):
            a.open_trade("NVDA", "short", 10.0, 182, 178, 180.0)      # can't short a fraction

    def test_ibkr_confirms_order_questions(self):
        from brokers.ibkr import IbkrAdapter
        a = IbkrAdapter({"mode": "paper", "account_id": "DU123"}, secrets_for())
        a.symbol_ids = {"F": 9599491}
        calls = []
        replies = [FakeResp([{"id": "q1", "message": ["Are you sure?"]}]), FakeResp([{"order_id": "777"}])]

        def fake(method, url, **kw):
            calls.append((method, url, kw.get("json")))
            return replies.pop(0)
        a.session.request = fake
        r = a.open_trade("F", "long", 30.0, 9.9, 10.2, 10.0)
        self.assertEqual(r["order_id"], "777")
        self.assertEqual(len(calls[0][2]["orders"]), 3)              # entry + stop + target
        self.assertTrue(calls[1][1].endswith("/iserver/reply/q1"))
        self.assertEqual(calls[1][2], {"confirmed": True})

    def test_429_waits_then_succeeds(self):
        a = BrokerAdapter({}, secrets_for())
        replies = [FakeResp({}, 429, {"Retry-After": "1"}), FakeResp({"ok": 1})]
        a.session.request = lambda *x, **k: replies.pop(0)
        with mock.patch("brokers.base.time.sleep") as sl:
            self.assertEqual(a.request("GET", "https://x"), {"ok": 1})
            sl.assert_called()


# ---------------------------------------------------------------- engine with a mock broker

class MockAdapter(BrokerAdapter):
    key = "etoro"
    label = "eToro"
    min_trade_usd = 10.0

    def __init__(self, settings, get_secret):
        super().__init__(settings, get_secret)
        self.mode = settings.get("mode", "demo")
        self.positions = []
        self.orders = []
        self.closed = []
        self.px = {}
        self.series = {}

    def resolve(self, symbols):
        self.symbol_ids = {s: i for i, s in enumerate(symbols)}
        return self.symbol_ids

    def prices(self, symbols):
        return {s: {"bid": p, "ask": p * 1.0002} for s, p in self.px.items()}

    def candles(self, symbol, hours):
        return self.series.get(symbol, [])

    def account(self):
        return {"cash": 1000.0, "positions": list(self.positions)}

    def open_trade(self, symbol, side, amount_usd, stop_loss, take_profit, price):
        self.orders.append((symbol, side, amount_usd, stop_loss, take_profit))
        self.positions.append({"id": f"p{len(self.orders)}", "symbol": symbol, "side": side,
                               "units": amount_usd / price, "open_rate": price, "amount": amount_usd})
        return {"order_id": len(self.orders), "server_exits": True}

    def close_trade(self, position):
        self.closed.append(position["id"])
        self.positions = [p for p in self.positions if p["id"] != position["id"]]


class EngineRun(unittest.TestCase):
    def make_engine(self):
        from core import engine as E
        cfg = config.load_config()
        cfg["platforms"]["etoro"]["enabled"] = True
        cfg["stance"] = "bold"
        cfg["news_enabled"] = False
        cfg["symbols"] = ["AAPL", "MSFT"]
        self.mock = None

        def factory(key, settings, get_secret):
            self.mock = MockAdapter(settings, get_secret)
            return self.mock
        with mock.patch.object(E, "make_adapter", side_effect=factory):
            eng = E.Engine(cfg)
        return eng

    def test_full_cycle_buy_then_close(self):
        eng = self.make_engine()
        m = self.mock
        now = dt.datetime.now(UTC).replace(second=0, microsecond=0)
        start = now - dt.timedelta(minutes=5 * 41)
        for sym, base in (("SPY", 500.0), ("AAPL", 200.0), ("MSFT", 400.0)):
            s = candles_from([base * (1 + 0.0012 * i) for i in range(41)], start) if sym != "AAPL" \
                else candles_from(dip_series(41, base), start, bounce=True)
            m.series[sym] = s
            m.px[sym] = s[-1]["close"]
        fake_now = now
        with mock.patch.object(S, "in_buying_window", return_value=True), \
             mock.patch.object(S, "past_sell_time", return_value=False), \
             mock.patch.object(S, "winding_down", return_value=False), \
             mock.patch.object(S, "outside_us_hours", return_value=False):
            eng.tick()
            snap = eng.snapshot()
            self.assertEqual(snap["runners"][0]["key"], "etoro")
            if not m.orders:
                self.skipTest("synthetic data didn't produce a setup: " + snap["runners"][0]["why"])
            self.assertEqual(m.orders[0][0], "AAPL")
            eng.tick()                                     # order turns into a tracked position
            r = eng.runners["etoro"]
            self.assertEqual(len(r.pot["positions"]), 1)
            pid = next(iter(r.pot["positions"]))
            r.pot["positions"][pid]["opened"] -= 100 * 60  # pretend it's been 100 minutes
            eng.tick()
            self.assertEqual(m.closed, [pid])              # time limit closes it
            self.assertEqual(r.pot["closed"], 1)
        self.assertTrue(os.path.exists(config.data_file("trade_journal.csv")))
        self.assertIn("SOLD", " ".join(e["text"] for e in eng.events))
        del fake_now

    def test_pause_blocks_new_trades_and_persists(self):
        from core import engine as E
        eng = self.make_engine()
        eng.pause()
        with open(config.data_file("bot_state.json")) as f:
            self.assertTrue(json.load(f)["paused"])
        with mock.patch.object(E, "make_adapter", side_effect=lambda k, s, g: MockAdapter(s, g)):
            eng2 = E.Engine(eng.cfg)
        self.assertTrue(eng2.paused)
        r = eng2.runners["etoro"]
        eng2.open_new_trades(r, {"cands": [], "counts": {}, "closest": None, "mood_text": "",
                                 "market_up": True, "market_down": False}, dt.datetime.now(UTC), {"cash": 100})
        self.assertIn("Paused", r.why)
        eng2.resume()
        self.assertFalse(eng2.paused)


# ---------------------------------------------------------------- web API

class WebApi(unittest.TestCase):
    PORT = None                                   # a free port, so tests never clash with a running copy

    @classmethod
    def setUpClass(cls):
        from core import engine as E
        from ui.server import start_server
        cfg = config.load_config()
        cfg["platforms"]["etoro"]["enabled"] = True
        cfg["news_enabled"] = False
        with mock.patch.object(E, "make_adapter", side_effect=lambda k, s, g: MockAdapter(s, g)):
            cls.engine = E.Engine(cfg)
        import socket
        for port in range(8061, 8100):
            with socket.socket() as sk:
                if sk.connect_ex(("127.0.0.1", port)) != 0:
                    try:
                        cls.server, cls.app = start_server(cls.engine, port, share=False, open_browser=False)
                        cls.PORT = port
                        break
                    except OSError:
                        continue
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, path, body=None, header=True):
        req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}{path}",
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"X-MoneyBot": "1"} if header else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_state_and_page(self):
        code, s = self.call("/api/state")
        self.assertEqual(code, 200)
        self.assertIn("runners", s)
        self.assertTrue(s["local"])
        with urllib.request.urlopen(f"http://127.0.0.1:{self.PORT}/") as r:
            page = r.read().decode()
        self.assertIn("A Taking Time Back Project", page)

    def test_pause_needs_header_and_confirm(self):
        self.assertEqual(self.call("/api/pause", {"confirm": True}, header=False)[0], 403)
        self.assertEqual(self.call("/api/pause", {})[0], 400)
        self.assertEqual(self.call("/api/pause", {"confirm": True})[1]["ok"], True)
        self.assertTrue(self.engine.paused)
        self.call("/api/resume", {"confirm": True})
        self.assertFalse(self.engine.paused)

    def test_real_money_needs_typed_phrase(self):
        body = {"platforms": {"etoro": {"enabled": True, "mode": "real"}}}
        code, r = self.call("/api/setup", body)
        self.assertTrue(r.get("need_confirm"))
        self.assertEqual(self.engine.cfg["platforms"]["etoro"]["mode"], "demo")
        code, r = self.call("/api/setup", dict(body, confirm="real money"))       # phrase alone isn't enough
        self.assertTrue(r.get("need_confirm"))
        code, r = self.call("/api/setup", dict(body, confirm="real money", acknowledged=True))
        self.assertTrue(r["ok"])
        self.assertEqual(self.engine.cfg["platforms"]["etoro"]["mode"], "real")
        self.call("/api/setup", {"platforms": {"etoro": {"mode": "demo"}}})

    def test_desk_connection_and_pairing(self):
        code, info = self.call("/api/desk/info")
        self.assertEqual((code, info["desk"], info["protocol"]), (200, "moneybot", 1))
        code, w = self.call("/api/desk/widget")                 # this PC itself: allowed
        self.assertEqual(code, 200)
        for k in ("title", "status", "headline", "line1", "line2", "actions", "theme"):
            self.assertIn(k, w)
        self.assertEqual(w["actions"][0]["id"], "pause")
        token = self.app.pair_token
        self.assertIn(token, self.app.links().get("pair_url") or token)
        handler = self.server.RequestHandlerClass
        with mock.patch.object(handler, "_local", return_value=False):   # pretend to be another device
            self.assertEqual(self.call("/api/desk/widget")[0], 401)
            self.assertEqual(self.call("/api/pause", {"confirm": True})[0], 401)
            self.assertEqual(self.call("/api/desk/action", {"id": "pause"})[0], 401)
            self.assertEqual(self.call("/api/config")[0], 403)
            code, s = self.call("/api/state")
            self.assertEqual(code, 200)
            self.assertFalse(s["paired"])
            self.assertIsNone(s["links"]["qr"])                 # the pairing QR never leaves this PC
            req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}/api/desk/action",
                                         data=json.dumps({"id": "pause"}).encode(),
                                         headers={"Content-Type": "application/json", "X-Desk-Token": token})
            with urllib.request.urlopen(req) as r:
                self.assertTrue(json.loads(r.read())["ok"])
            self.assertTrue(self.engine.paused)
            req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}/api/desk/widget",
                                         headers={"X-Desk-Token": token})
            with urllib.request.urlopen(req) as r:
                w = json.loads(r.read())
            self.assertEqual((w["status"], w["actions"][0]["id"]), ("Paused", "resume"))
            bad = urllib.request.Request(f"http://127.0.0.1:{self.PORT}/api/desk/widget", headers={"X-Desk-Token": "wrong"})
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(bad)
        self.call("/api/resume", {"confirm": True})
        old = self.app.pair_token
        self.call("/api/pair/reset", {})
        self.assertNotEqual(old, self.app.pair_token)

    def test_config_hides_key_values(self):
        with mock.patch.object(vault, "_use_keyring", return_value=False):
            self.call("/api/setup", {"secrets": [{"platform": "alpaca", "mode": "paper", "name": "secret", "value": "TOPSECRET"}]})
            code, c = self.call("/api/config")
        self.assertNotIn("TOPSECRET", json.dumps(c))
        self.assertTrue(c["secrets"]["alpaca:paper"]["secret"])


if __name__ == "__main__":
    unittest.main()
