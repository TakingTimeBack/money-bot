"""
The daily brief: an optional small file written once each weekday before the
US open, for example by a scheduled AI assistant task after it has read the
morning's news (see docs/DAILY_BRIEF.md). Off unless you switch it on.

The file is daily_brief.json. The app looks for it in your Money Bot data
folder (%APPDATA%\\MoneyBot) and in the app's own folder and the folders above
it (handy when running from source).

What it can do (and nothing more):
  * add the brief's take on each share to the News Radar, which nudges the
    confidence score by up to 8 points, the same as any headline
  * mark a share "avoid today": no NEW trades in it for the rest of the day
    (earnings, a takeover, a drug decision...)
  * list market events (e.g. US inflation figures at 13:30): no NEW trades
    from a little before to a little after each one
It never opens or closes a trade and never changes your settings. A brief
for a different day is ignored, and a broken file is ignored with a warning.

File shape:
{
  "version": 1,
  "date": "2026-12-18",                  # the US trading day it is for
  "written_at": "2026-12-18T12:47:00Z",
  "market": {"summary": "...", "mood": -0.2,
             "events": [{"time_uk": "13:30", "name": "US inflation (CPI)",
                         "avoid_min_before": 15, "avoid_min_after": 30}]},
  "shares": {"NVDA": {"sentiment": 0.3, "catalyst": "analyst", "high_risk": false,
                      "avoid_today": false, "takeaway": "...", "sources": ["https://..."]}}
}
"""
import datetime as dt
import json
import os
import sys

from core.config import data_dir
from core.strategy import NEW_YORK, UK

BRIEF_NAME = "daily_brief.json"
CATALYSTS = ("earnings", "guidance", "analyst", "legal", "deal", "product",
             "macro", "management", "general")


def app_folder():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def search_paths():
    paths = [os.path.join(data_dir(), BRIEF_NAME)]
    folder = app_folder()
    for _ in range(4):                       # the app folder and up to 3 above it
        paths.append(os.path.join(folder, BRIEF_NAME))
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return list(dict.fromkeys(paths))


def _num(v, lo, hi, default=0.0):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def parse_brief(raw, symbols=None):
    """Check and tidy a brief. Returns (brief, problem). Unknown shares are dropped."""
    if not isinstance(raw, dict):
        return None, "not a JSON object"
    try:
        day = dt.date.fromisoformat(str(raw.get("date")))
    except ValueError:
        return None, "missing or bad 'date'"
    written = raw.get("written_at") or f"{day.isoformat()}T12:00:00Z"
    try:
        written_dt = dt.datetime.fromisoformat(str(written).replace("Z", "+00:00"))
        if written_dt.tzinfo is None:
            written_dt = written_dt.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None, "bad 'written_at'"
    market = raw.get("market") or {}
    events = []
    for e in market.get("events") or []:
        try:
            hh, mm = str(e["time_uk"]).split(":")
            at = dt.datetime.combine(day, dt.time(int(hh), int(mm)), tzinfo=UK)
        except (KeyError, ValueError, TypeError):
            continue
        events.append({"name": str(e.get("name") or "market event")[:80], "time_uk": f"{int(hh):02d}:{int(mm):02d}",
                       "at": at, "before": int(_num(e.get("avoid_min_before"), 0, 120, 15)),
                       "after": int(_num(e.get("avoid_min_after"), 0, 180, 30))})
    shares = {}
    for sym, s in (raw.get("shares") or {}).items():
        sym = str(sym).upper().strip()
        if not isinstance(s, dict) or (symbols and sym not in symbols):
            continue
        cat = str(s.get("catalyst") or "general").lower()
        shares[sym] = {"sentiment": round(_num(s.get("sentiment"), -1, 1), 2),
                       "catalyst": cat if cat in CATALYSTS else "general",
                       "high_risk": bool(s.get("high_risk")), "avoid_today": bool(s.get("avoid_today")),
                       "takeaway": str(s.get("takeaway") or "")[:220],
                       "sources": [str(u) for u in (s.get("sources") or [])[:3]]}
    return {"date": day, "written_at": written_dt.astimezone(dt.timezone.utc),
            "summary": str(market.get("summary") or "")[:400],
            "mood": round(_num(market.get("mood"), -1, 1), 2), "events": events, "shares": shares}, None


class DailyBrief:
    def __init__(self, symbols=None):
        self.symbols = set(symbols or [])
        self.brief = None
        self.path = None
        self.problem = None
        self._seen = None
        self.fed_to_news = None

    def refresh(self):
        """Cheap: only re-reads the file when it changes."""
        found = [(os.path.getmtime(p), p) for p in search_paths() if os.path.exists(p)]
        if not found:
            self.brief, self.path, self.problem, self._seen = None, None, None, None
            return
        mtime, path = max(found)
        if self._seen == (path, mtime):
            return
        self._seen = (path, mtime)
        self.path = path
        try:
            with open(path, encoding="utf-8-sig") as f:
                raw = json.load(f)
        except (OSError, ValueError) as e:
            self.brief, self.problem = None, f"Couldn't read the daily brief ({type(e).__name__})"
            return
        self.brief, self.problem = parse_brief(raw, self.symbols or None)
        if self.problem:
            self.problem = f"Daily brief ignored: {self.problem}"

    def path_key(self):
        return self._seen

    def today(self, now=None):
        """The brief, if it's for today's US trading day."""
        if not self.brief:
            return None
        day = (now or dt.datetime.now(dt.timezone.utc)).astimezone(NEW_YORK).date()
        return self.brief if self.brief["date"] == day else None

    def avoid(self, symbol, now=None):
        b = self.today(now)
        s = b and b["shares"].get(symbol)
        if s and s["avoid_today"]:
            return s["takeaway"] or "The daily brief says avoid today"
        return None

    def event_block(self, now=None):
        """A market event happening around now, or None."""
        b = self.today(now)
        if not b:
            return None
        now = now or dt.datetime.now(dt.timezone.utc)
        for e in b["events"]:
            if e["at"] - dt.timedelta(minutes=e["before"]) <= now <= e["at"] + dt.timedelta(minutes=e["after"]):
                return e
        return None

    def news_items(self, now=None):
        """The brief's per-share views, shaped as News Radar items."""
        b = self.today(now)
        if not b:
            return []
        stamp = b["written_at"].replace(microsecond=0).isoformat().replace("+00:00", "Z")
        out = []
        for sym, s in b["shares"].items():
            if not s["takeaway"] and not s["sentiment"] and not s["high_risk"]:
                continue
            out.append({"id": f"brief:{b['date']}:{sym}", "symbols": [sym],
                        "headline": f"Daily brief: {s['takeaway'] or 'see sources'}",
                        "key_takeaway": s["takeaway"], "sentiment": s["sentiment"], "catalyst": s["catalyst"],
                        "high_risk": s["high_risk"] or s["avoid_today"], "source": "Daily brief",
                        "url": s["sources"][0] if s["sources"] else "", "time": stamp, "method": "claude"})
        return out

    def summary(self, now=None):
        b = self.today(now)
        if not b:
            return {"loaded": False, "problem": self.problem,
                    "stale_date": self.brief["date"].isoformat() if self.brief else None}
        return {"loaded": True, "date": b["date"].isoformat(),
                "written_at": b["written_at"].isoformat().replace("+00:00", "Z"),
                "summary": b["summary"], "mood": b["mood"],
                "events": [{k: e[k] for k in ("name", "time_uk", "before", "after")} for e in b["events"]],
                "avoid": sorted(s for s, v in b["shares"].items() if v["avoid_today"]),
                "shares": len(b["shares"]), "problem": self.problem}
