"""
Earnings calendar: which shares report results today.

Shares can jump 5-10% on results day, far beyond the bot's stop-loss, so the
bot doesn't open NEW trades in a share on the day it reports (US date). It
never forces a close. The list comes from Nasdaq's free public earnings
calendar and is refreshed every few hours; if it can't be reached, nothing is
blocked and the dashboard says so.
"""
import datetime as dt
import threading
import time

import requests

from core.strategy import NEW_YORK

URL = "https://api.nasdaq.com/api/calendar/earnings"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MoneyBot",
           "Accept": "application/json, text/plain, */*"}
WHEN = {"time-pre-market": "before the open", "time-after-hours": "after the close",
        "time-not-supplied": "time not given"}


def parse_rows(payload):
    """{symbol: when} from Nasdaq's reply. Tolerant of missing pieces."""
    rows = ((payload or {}).get("data") or {}).get("rows") or []
    out = {}
    for r in rows:
        sym = str(r.get("symbol") or "").strip().upper()
        if sym:
            out[sym] = WHEN.get(r.get("time"), "time not given")
    return out


class EarningsCalendar:
    def __init__(self, every_hours=4):
        self.every = every_hours * 3600
        self.days = {}            # "YYYY-MM-DD" -> {symbol: when}
        self.last_fetch = 0.0
        self.error = None
        self.lock = threading.Lock()

    def refresh(self, force=False):
        if not force and time.time() - self.last_fetch < self.every:
            return
        self.last_fetch = time.time()
        today = dt.datetime.now(NEW_YORK).date()
        fresh = {}
        try:
            for day in (today, today + dt.timedelta(days=1)):
                r = requests.get(URL, params={"date": day.isoformat()}, headers=HEADERS, timeout=20)
                r.raise_for_status()
                fresh[day.isoformat()] = parse_rows(r.json())
            self.error = None
        except Exception as e:
            self.error = f"Earnings calendar unavailable ({type(e).__name__}); nothing blocked"
            return
        with self.lock:
            self.days = fresh

    def reporting_today(self, symbol, now=None):
        day = (now or dt.datetime.now(dt.timezone.utc)).astimezone(NEW_YORK).date().isoformat()
        with self.lock:
            return self.days.get(day, {}).get(symbol)

    def today_list(self, symbols, now=None):
        day = (now or dt.datetime.now(dt.timezone.utc)).astimezone(NEW_YORK).date().isoformat()
        with self.lock:
            got = self.days.get(day, {})
        return {s: got[s] for s in symbols if s in got}
