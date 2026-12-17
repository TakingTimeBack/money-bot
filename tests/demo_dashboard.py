"""
Shows the dashboard filled with SAMPLE data from fake brokers, so you can see
every card without connecting anything. Nothing is real; no orders are sent.

    py tests\\demo_dashboard.py          (opens http://localhost:8065)
"""
import datetime as dt
import json
import math
import os
import random
import sys
import tempfile
import time
from unittest import mock

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="moneybot_demo_")
os.environ["HOME"] = os.environ["APPDATA"]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config  # noqa: E402
from core import engine as E  # noqa: E402
from core.backtester import write_journal  # noqa: E402
import core.strategy as S  # noqa: E402
from tests.test_app import MockAdapter  # noqa: E402
from ui.server import start_server  # noqa: E402

PORT = int(os.environ.get("DEMO_PORT", "8065"))


def build(platforms=("etoro", "alpaca"), paused=False, setup_done=True):
    random.seed(7)
    cfg = config.load_config()
    for k in platforms:
        cfg["platforms"][k]["enabled"] = True
    cfg["setup_done"] = setup_done
    cfg["stance"] = "cautious"
    cfg["allow_shorts"] = True
    config.save_config(cfg)

    def factory(key, settings, get_secret):
        a = MockAdapter(settings, get_secret)
        a.key, a.label = key, config.PLATFORM_LABELS[key]
        if key != "etoro":
            a.mode = settings.get("mode", "paper")
            a.regular_hours_only = True
        return a
    with mock.patch.object(E, "make_adapter", side_effect=factory):
        eng = E.Engine(cfg)
    now = time.time()
    S.set_fx(1.27)
    symbols = list(dict.fromkeys(eng.watchlist()[:24] + ["NVDA", "JPM", "AMD", "MSFT", "TSLA"]))
    for sym in symbols + ["SPY"]:
        base = random.uniform(40, 600)
        drift = random.uniform(-0.002, 0.003)
        eng.price_history[sym] = [[int((now - (90 - i) * 60) * 1000),
                                   base * (1 + drift * i / 10 + 0.003 * math.sin(i / 7 + base))] for i in range(90)]
    for n, r in enumerate(eng.runners.values()):
        r.ready, r.status = True, "connected"
        r.prices = {s: {"bid": v[-1][1], "ask": v[-1][1] * 1.0003} for s, v in eng.price_history.items()}
        r.pot["day_start_usd"] = r.pot["start_usd"] = 36.0
        r.pot["cash_usd"] = 26.4 if n == 0 else 30.1
        r.pot["closed"], r.pot["wins"] = (14, 6) if n == 0 else (5, 3)
        for i in range(120):
            r.pot_history.append([int((now - (120 - i) * 60) * 1000), 36 + 0.35 * math.sin(i / 14 + n) + i * 0.0025])
        picks = [("NVDA", "long"), ("JPM", "short")] if n == 0 else [("AMD", "long")]
        for j, (sym, side) in enumerate(picks):
            px = r.prices[sym]["bid"]
            entry = px * (0.997 if side == "long" else 1.002)
            r.pot["positions"][f"{r.key}{j}"] = {
                "symbol": sym, "units": 10 / entry, "open_rate": entry, "amount": 10.0, "side": side,
                "sl": entry * (0.992 if side == "long" else 1.008), "tp": entry * (1.012 if side == "long" else 0.988),
                "opened": now - (25 + 30 * j) * 60, "confidence": 71 - 4 * j, "server_exits": True,
                "news_takeaway": "Nvidia's data-centre sales beat forecasts." if sym == "NVDA" else None}
        r.why = ("Watching 38 shares: 27 rising, 31 moving enough, 3 dipped, 1 bouncing. Best setup: MSFT long, "
                 "confidence 61 (score too low; needs 65)") if n == 0 else "Alpaca only trades in normal US hours (14:30-21:00 UK)."
    eng.mood = {"score": 3, "needed": 3, "bears": 0, "since": "the US open (14:30 UK)",
                "parts": [["SPY up since the US open", True], ["SPY above its 1-hour average", True], ["31 of 39 shares up", True]],
                "text": "Market mood 3/3"}
    eng.weather = {"ok": True, "direction": 0.42, "text": "Market weather: steady (0.42, needs 0.15)", "on": True}
    eng.learning = {"active": False, "trades": 63, "need": 150, "groups": {}}
    eng.earnings.days = {dt.datetime.now(S.NEW_YORK).date().isoformat(): {"NFLX": "after the close"}}
    for i in range(80):
        sc = 3 if i > 50 else 2 if i > 20 else 1
        eng.mood_history.append([int((now - (80 - i) * 60) * 1000), sc, 3 - sc, 25, 39, 0.1 * i / 80])
    eng.sectors = {"chips": {"avg": 1.12, "shares": [["NVDA", 1.9], ["AMD", 1.1], ["AVGO", 0.4]]},
                   "software": {"avg": 0.42, "shares": [["MSFT", 0.6], ["CRM", 0.3]]},
                   "banks": {"avg": -0.38, "shares": [["JPM", -0.5], ["GS", -0.2]]},
                   "consumer": {"avg": 0.08, "shares": [["AMZN", 0.3], ["NKE", -0.2]]},
                   "energy": {"avg": -0.9, "shares": [["XOM", -1.1], ["CVX", -0.7]]},
                   "health": {"avg": 0.21, "shares": [["LLY", 0.5], ["UNH", -0.1]]}}
    eng.candidates = [
        {"symbol": "MSFT", "side": "long", "confidence": 61.2, "sector": "software", "guard": None, "news_score": 0.21, "news_takeaway": "Microsoft wins a large cloud contract."},
        {"symbol": "TSLA", "side": "short", "confidence": 58.0, "sector": "autos", "guard": "Tesla shares halted after recall report.", "news_score": -0.6, "news_takeaway": None},
        {"symbol": "META", "side": "long", "confidence": 49.5, "sector": "media", "guard": None, "news_score": 0, "news_takeaway": None},
        {"symbol": "CRM", "side": "long", "confidence": 42.1, "sector": "software", "guard": None, "news_score": -0.12, "news_takeaway": "Analyst trims Salesforce price target."}]
    iso = lambda m: dt.datetime.fromtimestamp(now - m * 60, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    eng.news.add([
        {"id": "d1", "symbols": ["NVDA"], "headline": "Nvidia beats estimates as data-centre sales soar", "source": "Yahoo Finance", "time": iso(12), "url": "https://example.com"},
        {"id": "d2", "symbols": ["TSLA"], "headline": "Tesla trading halted after recall report", "source": "Alpaca", "time": iso(35)},
        {"id": "d3", "symbols": ["JPM"], "headline": "JPMorgan downgraded to underperform on loan worries", "source": "Yahoo Finance", "time": iso(70)},
        {"id": "d4", "symbols": ["MSFT"], "headline": "Microsoft wins contract to expand cloud services", "source": "Yahoo Finance", "time": iso(140)},
        {"id": "d5", "symbols": ["CRM"], "headline": "Analyst cuts price target on Salesforce", "source": "Alpaca", "time": iso(260)}])
    for i, (txt, plat) in enumerate([("ORDER SENT (confidence 71) NVDA", "etoro"), ("BOUGHT NVDA", "etoro"),
                                     ("SHORT ORDER SENT (confidence 67) JPM", "etoro"), ("OPENED SHORT JPM", "etoro"),
                                     ("SOLD (take-profit) +$0.14 ($0.11) AAPL", "etoro"), ("BOUGHT AMD", "alpaca"),
                                     ("CLOSED SHORT (stop-loss) -$0.08 ($0.06) XOM", "etoro")]):
        eng.events.append({"t": int((now - (60 - i * 8) * 60) * 1000), "text": f"{config.PLATFORM_LABELS[plat]} {txt}", "platform": plat})
    for i, (sym, p, why, side, plat) in enumerate([("AAPL", 0.14, "take-profit", "long", "etoro"), ("XOM", -0.08, "stop-loss", "short", "etoro"),
                                                   ("GOOGL", 0.05, "banked gain", "long", "alpaca")]):
        eng.trades_today.append({"t": int((now - (50 - i * 12) * 60) * 1000), "symbol": sym, "profit": p, "reason": why, "side": side, "platform": plat})
    rows = []
    for i in range(30):
        p = round(random.gauss(0.0, 0.12), 4)
        rows.append({"opened": f"2026-11-{10 + i // 3:02d} {9 + i % 12:02d}:15", "symbol": "AAPL", "side": "short" if i % 4 == 0 else "long",
                     "profit_usd": p, "won": int(p > 0), "mins_since_open": (i * 37) % 600 - 200, "confidence": 60})
    write_journal(config.data_file("trade_journal.csv"), rows, mode="w", platform="eToro", trade_mode="real")
    eng.ticks, eng.started_ms = 143, int((now - 143 * 60) * 1000)
    if paused:
        eng.state["paused"] = True
    day = dt.datetime.now(S.NEW_YORK).date().isoformat()
    with open(config.data_file("daily_brief.json"), "w") as f:
        json.dump({"version": 1, "date": day, "written_at": iso(95), "market": {
            "summary": "Futures flat ahead of US inflation figures; chip makers firm after Micron's results.",
            "mood": 0.1, "events": [{"time_uk": "13:30", "name": "US inflation (CPI)", "avoid_min_before": 15, "avoid_min_after": 30}]},
            "shares": {"MU": {"sentiment": 0.6, "catalyst": "earnings", "takeaway": "Micron beat forecasts and raised its outlook."},
                       "NFLX": {"sentiment": 0, "catalyst": "earnings", "high_risk": True, "avoid_today": True,
                                "takeaway": "Netflix reports after the close: avoid today."}}}, f)
    eng.brief.refresh()
    eng.news.add_analysed(eng.brief.news_items())
    eng.tick = lambda: None          # sample data only: never run the real minute loop
    return eng


if __name__ == "__main__":
    eng = build(paused="--paused" in sys.argv, setup_done="--wizard" not in sys.argv)
    start_server(eng, PORT, share=False, open_browser="--no-browser" not in sys.argv)
    print(f"Sample dashboard on http://localhost:{PORT}  (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
