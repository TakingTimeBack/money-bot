"""
News Radar: reads recent headlines about your shares and turns each one into
a few plain facts the bot can use.

For every headline it works out:
  * key_takeaway  - one short sentence: what happened
  * sentiment     - from -1 (bad for the share) to +1 (good for the share)
  * catalyst      - what kind of news: earnings, guidance, analyst, legal,
                    deal (mergers), product, macro, management or general
  * high_risk     - True for news that makes prices jump about unpredictably
                    (earnings day, trading halts, lawsuits, FDA decisions...)

Where headlines come from
  * Yahoo Finance's free RSS headline feed (no account needed)
  * Alpaca's news service, when Alpaca is connected

How each headline is read
  * With an Anthropic API key saved in Settings, a small, cheap AI model
    reads the headlines in batches and fills in the four facts.
  * Without one (or if the AI call fails), a free keyword reader does it:
    it looks for words like "beats", "raises guidance", "downgrade",
    "lawsuit" and scores them. It's rougher, but it costs nothing.

How the bot uses it (all of this is honest guesswork, so the effect is small)
  * news_score(symbol, side): recent headlines, newest counting most (a
    headline's weight halves every 3 hours), give a number from -1 to +1
    from the trade's point of view. It moves the confidence score by at
    most 8 points out of 100.
  * guard(symbol): if a high-risk headline arrived in the last 2 hours, the
    bot won't open a NEW trade in that share. It never forces a close.

Everything read is cached in news_cache.json in your Money Bot data folder,
so a headline is only ever analysed once.
"""
import datetime as dt
import email.utils
import hashlib
import html
import json
import math
import os
import re
import threading
import time
import xml.etree.ElementTree as ET

import requests

from core.config import data_file

CACHE_NAME = "news_cache.json"
HALF_LIFE_HOURS = 3.0
GUARD_HOURS = 2.0
KEEP_HOURS = 72
MAX_NUDGE = 8           # confidence points; mirrored in strategy.confidence()
CATALYSTS = ("earnings", "guidance", "analyst", "legal", "deal", "product",
             "macro", "management", "general")

# ---------- the free keyword reader ----------

POSITIVE = {
    "beats": 0.6, "beat estimates": 0.7, "tops estimates": 0.7, "record revenue": 0.6,
    "record profit": 0.6, "raises guidance": 0.8, "raises forecast": 0.8, "raises outlook": 0.8,
    "upgrade": 0.6, "upgraded": 0.6, "outperform": 0.4, "buy rating": 0.4, "price target raised": 0.5,
    "raises price target": 0.5, "surges": 0.5, "soars": 0.5, "jumps": 0.4, "rallies": 0.4, "gains": 0.2,
    "rises": 0.2, "strong demand": 0.5, "approval": 0.5, "approved": 0.5, "wins contract": 0.6,
    "partnership": 0.3, "buyback": 0.4, "dividend increase": 0.4, "raises dividend": 0.4,
    "expands": 0.2, "launches": 0.2, "acquire": 0.2, "to acquire": 0.2, "profit rises": 0.5,
}
NEGATIVE = {
    "misses": -0.6, "missed estimates": -0.7, "falls short": -0.6, "cuts guidance": -0.8,
    "lowers guidance": -0.8, "cuts forecast": -0.8, "lowers outlook": -0.8, "warns": -0.6,
    "profit warning": -0.8, "downgrade": -0.6, "downgraded": -0.6, "underperform": -0.4,
    "sell rating": -0.5, "price target cut": -0.5, "cuts price target": -0.5, "plunges": -0.6,
    "tumbles": -0.5, "slumps": -0.5, "sinks": -0.5, "falls": -0.2, "drops": -0.3, "slides": -0.3,
    "lawsuit": -0.4, "sued": -0.4, "probe": -0.4, "investigation": -0.4, "recall": -0.5,
    "layoffs": -0.3, "job cuts": -0.3, "resigns": -0.3, "steps down": -0.3, "fine": -0.3,
    "fined": -0.4, "antitrust": -0.4, "halted": -0.5, "bankruptcy": -0.9, "fraud": -0.8,
    "data breach": -0.5, "outage": -0.4, "delay": -0.3, "delayed": -0.3, "rejected": -0.5,
    "short seller": -0.5, "loss widens": -0.5,
}
CATALYST_WORDS = [
    ("earnings", r"\bearnings\b|\bresults\b|\bquarter(ly)?\b|\bq[1-4]\b|\beps\b|\brevenue\b"),
    ("guidance", r"guidance|forecast|outlook"),
    ("analyst", r"upgrade|downgrade|price target|analyst|rating|initiates coverage"),
    ("legal", r"lawsuit|sued|probe|investigation|antitrust|regulator|sec\b|doj\b|ftc\b|court|fine[ds]?\b"),
    ("deal", r"acquire|acquisition|merger|takeover|buyout|deal to|stake in"),
    ("product", r"launch|unveil|product|chip|model|drug|fda|approval|recall"),
    ("macro", r"\bfed\b|inflation|interest rate|tariff|jobs report|cpi\b|gdp\b|recession|treasury"),
    ("management", r"\bceo\b|\bcfo\b|resign|steps down|appoint|chairman|board"),
]
HIGH_RISK = re.compile(r"earnings (today|tonight|call)|reports? (q[1-4]|earnings|results)|"
                       r"halt(ed)?\b|trading suspended|fda (decision|panel)|bankruptcy|fraud|"
                       r"sec (charges|probe)|short seller|profit warning|cuts guidance|"
                       r"lowers guidance|guidance cut|takeover bid|merger talks", re.I)


def rule_analysis(headline, summary=""):
    text = f"{headline} {summary}".lower()
    score = 0.0
    hits = []
    for words, value in list(POSITIVE.items()) + list(NEGATIVE.items()):
        if re.search(r"\b" + re.escape(words) + r"\b", text):
            score += value
            hits.append(words)
    sentiment = max(-1.0, min(1.0, math.tanh(score)))
    catalyst = "general"
    for name, pattern in CATALYST_WORDS:
        if re.search(pattern, text):
            catalyst = name
            break
    high_risk = bool(HIGH_RISK.search(text))
    takeaway = headline.strip()
    takeaway = re.sub(r"\s+", " ", takeaway)
    if len(takeaway) > 140:
        takeaway = takeaway[:137].rsplit(" ", 1)[0] + "..."
    return {"key_takeaway": takeaway, "sentiment": round(sentiment, 2), "catalyst": catalyst,
            "high_risk": high_risk, "method": "keywords", "matched": hits[:6]}


# ---------- the optional AI reader ----------

LLM_PROMPT = """You are helping a small, cautious day-trading bot read share news.
For each headline below, reply with ONE JSON object per line (JSON Lines), in
the same order, each with exactly these keys:
  "i": the headline's number,
  "key_takeaway": one plain-English sentence (max 20 words) saying what happened,
  "sentiment": a number from -1 (clearly bad for the named share's price today) to +1 (clearly good); 0 if unclear,
  "catalyst": one of earnings, guidance, analyst, legal, deal, product, macro, management, general,
  "high_risk": true if this news is likely to make the share jump unpredictably today (earnings release, trading halt, FDA decision, fraud/SEC action, takeover bid, guidance cut), else false.
Be conservative: most headlines are 0 or close to it. Reply with the JSON lines only.

Headlines:
"""


def llm_analysis(items, api_key, model):
    """Send up to 20 headlines to the Anthropic API. Returns {item_id: analysis}."""
    lines = []
    for n, it in enumerate(items):
        syms = ",".join(it.get("symbols") or [])
        summary = (it.get("summary") or "")[:300]
        lines.append(f"{n}. [{syms}] {it['headline']}" + (f" - {summary}" if summary else ""))
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": model, "max_tokens": 2000,
              "messages": [{"role": "user", "content": LLM_PROMPT + "\n".join(lines)}]},
        timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"AI reader refused ({r.status_code})")
    text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
    out = {}
    for line in text.splitlines():
        line = line.strip().strip(",")
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
            n = int(d["i"])
            it = items[n]
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        cat = str(d.get("catalyst", "general")).lower()
        out[it["id"]] = {
            "key_takeaway": str(d.get("key_takeaway") or it["headline"])[:200],
            "sentiment": round(max(-1.0, min(1.0, float(d.get("sentiment") or 0))), 2),
            "catalyst": cat if cat in CATALYSTS else "general",
            "high_risk": bool(d.get("high_risk")),
            "method": "ai",
        }
    return out


# ---------- fetching headlines ----------

def _rss_items(url, symbols, timeout=20):
    r = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0 MoneyBot"})
    r.raise_for_status()
    root = ET.fromstring(r.content)
    out = []
    for item in root.iter("item"):
        title = html.unescape((item.findtext("title") or "").strip())
        if not title:
            continue
        link = (item.findtext("link") or "").strip()
        desc = re.sub(r"<[^>]+>", "", html.unescape(item.findtext("description") or "")).strip()
        pub = item.findtext("pubDate")
        try:
            when = email.utils.parsedate_to_datetime(pub).astimezone(dt.timezone.utc) if pub else None
        except (TypeError, ValueError):
            when = None
        when = when or dt.datetime.now(dt.timezone.utc)
        text = f"{title} {desc}".upper()
        named = [s for s in symbols if re.search(r"(?<![A-Z])" + re.escape(s) + r"(?![A-Z])", text)]
        guid = item.findtext("guid") or link or title
        out.append({"id": "rss:" + hashlib.sha1(guid.encode()).hexdigest()[:16],
                    "symbols": named or list(symbols if len(symbols) == 1 else []),
                    "headline": title, "summary": desc[:500], "source": "Yahoo Finance",
                    "url": link, "time": when.replace(microsecond=0).isoformat().replace("+00:00", "Z")})
    return out


def fetch_rss(feeds, symbols):
    out = []
    for template in feeds:
        if "{symbol}" in template:
            for s in symbols:
                try:
                    for it in _rss_items(template.replace("{symbol}", s), [s]):
                        it["symbols"] = sorted(set(it["symbols"]) | {s})
                        out.append(it)
                except Exception:
                    continue
                time.sleep(0.3)
        else:
            for i in range(0, len(symbols), 10):
                chunk = symbols[i:i + 10]
                try:
                    out.extend(_rss_items(template.replace("{symbols}", ",".join(chunk)), chunk))
                except Exception:
                    continue
                time.sleep(0.3)
    return out


# ---------- the radar ----------

def _parse(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


class NewsRadar:
    def __init__(self, get_secret, model="claude-haiku-5-5", feeds=None, cache_path=None):
        self.get_secret = get_secret
        self.model = model
        self.feeds = feeds or []
        self.path = cache_path or data_file(CACHE_NAME)
        self.lock = threading.Lock()
        self.items = {}
        self.last_fetch = 0.0
        self.last_error = None
        self.method = "keywords"
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    self.items = {it["id"]: it for it in json.load(f).get("items", [])}
            except (OSError, ValueError, KeyError):
                self.items = {}

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"saved": time.time(), "items": list(self.items.values())}, f)
        os.replace(tmp, self.path)

    def add(self, raw_items):
        """Analyse and store headlines we haven't seen before."""
        with self.lock:
            fresh = [it for it in raw_items if it["id"] not in self.items and it.get("headline")]
        if not fresh:
            return 0
        analysed = {}
        key = None
        try:
            key = self.get_secret("news_llm_key")
        except Exception:
            key = None
        if key:
            for i in range(0, len(fresh), 20):
                try:
                    analysed.update(llm_analysis(fresh[i:i + 20], key, self.model))
                    self.method = "ai"
                except Exception as e:
                    self.last_error = f"AI reader unavailable, using keywords ({str(e)[:80]})"
                    self.method = "keywords"
                    break
        with self.lock:
            for it in fresh:
                a = analysed.get(it["id"]) or rule_analysis(it["headline"], it.get("summary", ""))
                self.items[it["id"]] = dict(it, **a)
            cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=KEEP_HOURS)
            self.items = {k: v for k, v in self.items.items() if _parse(v["time"]) >= cutoff}
            self._save()
        return len(fresh)

    def add_analysed(self, items):
        """Store items that already carry their analysis (e.g. the daily brief)."""
        if not items:
            return 0
        with self.lock:
            for it in items:
                self.items[it["id"]] = dict(it)
            self._save()
        return len(items)

    def refresh(self, symbols, adapters=(), every_seconds=600, force=False):
        """Fetch new headlines at most every 10 minutes. Safe to call every tick."""
        if not force and time.time() - self.last_fetch < every_seconds:
            return 0
        self.last_fetch = time.time()
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
        raw = []
        try:
            raw.extend(fetch_rss(self.feeds, list(symbols)))
        except Exception as e:
            self.last_error = f"Headline feed problem: {str(e)[:80]}"
        for a in adapters:
            if getattr(a, "has_news", False):
                try:
                    raw.extend(a.news(list(symbols), since))
                except Exception as e:
                    self.last_error = f"{a.label} news problem: {str(e)[:80]}"
        return self.add(raw)

    def for_symbol(self, symbol, hours=24, now=None):
        now = now or dt.datetime.now(dt.timezone.utc)
        cutoff = now - dt.timedelta(hours=hours)
        with self.lock:
            rows = [it for it in self.items.values()
                    if symbol in (it.get("symbols") or []) and cutoff <= _parse(it["time"]) <= now]
        return sorted(rows, key=lambda it: it["time"], reverse=True)

    def news_score(self, symbol, side="long", now=None):
        """-1..+1 from the trade's point of view. Newer headlines count more."""
        now = now or dt.datetime.now(dt.timezone.utc)
        total = weight = 0.0
        for it in self.for_symbol(symbol, 24, now):
            age_h = max(0.0, (now - _parse(it["time"])).total_seconds() / 3600)
            # The daily brief is a considered view of the whole morning, so it fades
            # more slowly (8 hours) than a single headline (3 hours).
            w = 0.5 ** (age_h / (8.0 if it.get("method") == "claude" else HALF_LIFE_HOURS))
            total += w * float(it.get("sentiment") or 0)
            weight += w
        if weight == 0:
            return 0.0
        # Average, shrunk towards zero when there's little recent news.
        score = (total / weight) * min(1.0, weight)
        if side == "short":
            score = -score
        return round(max(-1.0, min(1.0, score)), 3)

    def guard(self, symbol, now=None):
        """A recent high-risk headline, or None. Blocks NEW trades only."""
        for it in self.for_symbol(symbol, GUARD_HOURS, now):
            if it.get("high_risk"):
                return it
        return None

    def radar(self, symbols, limit=12):
        """The newest headlines across the watchlist, for the dashboard."""
        with self.lock:
            rows = [it for it in self.items.values() if set(it.get("symbols") or []) & set(symbols)]
        rows.sort(key=lambda it: it["time"], reverse=True)
        out = []
        for it in rows[:limit]:
            out.append({k: it.get(k) for k in ("symbols", "headline", "key_takeaway", "sentiment",
                                               "catalyst", "high_risk", "source", "url", "time", "method")})
        return out

    def mood_by_symbol(self, symbols):
        return {s: self.news_score(s) for s in symbols if self.for_symbol(s, 24)}
