"""
The backtester: replays past prices through exactly the same rules the live
engine uses, so you can see how a setting WOULD have done.

Nothing here places trades. It only needs price history, which is downloaded
once (gently, about one request a second) and saved in price_cache.json in
your Money Bot data folder; running it again just fills any gaps.

Also here: the trade journal (one row per finished trade, with the reasons
behind it) and "analyse", which groups the journal to show which conditions
actually made money.

Past prices don't predict future ones. A good backtest is a reason to try a
setting in Demo/Paper mode, never proof it works.
"""
import collections
import csv
import datetime as dt
import io
import json
import os
import re
import time

from core.config import data_file
from core.strategy import (favour_pct, weather_ok, worth_it, BANK_FROM_GBP, MARKET_SYMBOL, MAX_LOSS_PER_DAY_PCT, NEW_YORK, SECTORS,
                           STANCE_KEYS, STANCES, STOP_BUYING_BELOW_PCT, STRATEGY, SYMBOLS, UK,
                           WEEKDAY_NAMES, CANDLE_MINUTES, bear_score, confidence, exit_levels,
                           in_buying_window, market_mood, mirror, outside_us_hours, parse_time,
                           past_sell_time, reference_time, should_buy, should_short, trade_features,
                           trade_size_usd, trading_day, update_bank, winding_down)
import core.strategy as strategy

BACKTEST_DAYS = 90
BACKTEST_WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
BACKTEST_COST_PCT = 0.1             # per round trip, normal US hours
BACKTEST_PREMARKET_COST_PCT = 0.3   # outside US hours trades are CFDs (wider spreads)


def simulate(candles_by_symbol, start_usd, cost_pct, s, weekdays=None,
             market_symbol=None, min_trade=None):
    """Replay history. Decisions happen when each 5-minute candle finishes."""
    step = dt.timedelta(minutes=CANDLE_MINUTES)
    weekdays = weekdays or BACKTEST_WEEKDAYS
    market = candles_by_symbol.get(market_symbol) if market_symbol else None

    timeline = []
    for sym, candles in candles_by_symbol.items():
        for i, c in enumerate(candles):
            timeline.append((parse_time(c["time"]) + step, sym, i))
    timeline.sort()

    refs = {}                     # (symbol, reference time) -> price then
    spy_closes = collections.deque(maxlen=12)
    spy_weather = collections.deque(maxlen=max(12, s.get("weather_candles", 24)))
    skipped = collections.Counter()   # why setups were skipped by the loss-cutting rules
    half_reg = cost_pct / 2 / 100
    half_pre = BACKTEST_PREMARKET_COST_PCT / 2 / 100
    cash, open_pos, last_close = start_usd, {}, {}
    trades, days, journal = [], {}, []
    peak, worst = start_usd, 0.0
    bank = {"banked": 0.0}

    def value(k, p):
        if p["side"] == "short":
            return p["cost"] + p["units"] * (p["sell"] - last_close[k])
        return p["units"] * last_close[k]

    def pot():
        return cash + sum(value(k, p) for k, p in open_pos.items())

    for finished_at, sym, i in timeline:
        c = candles_by_symbol[sym][i]
        last_close[sym] = c["close"]
        ny = finished_at.astimezone(NEW_YORK)
        day = ny.date()
        uk_day = trading_day(finished_at)
        ref_dt, _ = reference_time(finished_at)
        started_at = parse_time(c["time"])
        if (sym, ref_dt) not in refs and ref_dt <= started_at < ref_dt + dt.timedelta(hours=24):
            refs[(sym, ref_dt)] = c["open"]
        if sym == market_symbol:
            spy_closes.append(c["close"])
            spy_weather.append(c["close"])

        if sym in open_pos:
            p = open_pos[sym]
            exit_price = reason = None
            p["hi"], p["lo"] = max(p["hi"], c["high"]), min(p["lo"], c["low"])
            if p["side"] == "short":
                be_armed = s["use_breakeven"] and p["peak"] <= p["entry"] * (1 - s["breakeven_at_pct"] / 100)
                be_price = p["entry"] * (1 - s["breakeven_lock_pct"] / 100)
                smart_be = s.get("use_smart_exits") and favour_pct("short", p["entry"], p["peak"]) >= max(s["be_arm_pct"], p["cost_rt"] + 0.05)
                smart_px = p["entry"] * (1 - (p["cost_rt"] + s.get("be_lock_pct", 0)) / 100)
                if c["high"] >= p["sl"]:
                    exit_price, reason = p["sl"], "stop-loss"
                elif smart_be and c["high"] >= smart_px:
                    exit_price, reason = smart_px, "break-even guard"
                elif be_armed and c["high"] >= be_price:
                    exit_price, reason = be_price, "break-even guard"
                elif c["low"] <= p["tp"]:
                    exit_price, reason = p["tp"], "take-profit"
                elif past_sell_time(finished_at) or uk_day != p["day"]:
                    exit_price, reason = c["close"], "end of day"
                elif (finished_at - p["opened"]).total_seconds() / 60 >= s["max_hold_min"]:
                    exit_price, reason = c["close"], "time limit"
                elif (s["use_wind_down"] and winding_down(finished_at, s)
                      and c["close"] * (1 + p["half"]) <= p["sell"] * (1 - s["wind_down_min_gain_pct"] / 100)):
                    exit_price, reason = c["close"], "banked gain"
                elif (s.get("use_smart_exits") and (finished_at - p["opened"]).total_seconds() / 60 >= s["stale_min"]
                      and favour_pct("short", p["entry"], min(p["peak"], c["low"])) < s["stale_best_pct"]):
                    exit_price, reason = c["close"], "no progress"
                p["peak"] = min(p["peak"], c["low"])
            else:
                be_armed = s["use_breakeven"] and p["peak"] >= p["entry"] * (1 + s["breakeven_at_pct"] / 100)
                be_price = p["entry"] * (1 + s["breakeven_lock_pct"] / 100)
                smart_be = s.get("use_smart_exits") and favour_pct("long", p["entry"], p["peak"]) >= max(s["be_arm_pct"], p["cost_rt"] + 0.05)
                smart_px = p["entry"] * (1 + (p["cost_rt"] + s.get("be_lock_pct", 0)) / 100)
                if c["low"] <= p["sl"]:
                    exit_price, reason = p["sl"], "stop-loss"
                elif smart_be and c["low"] <= smart_px:
                    exit_price, reason = smart_px, "break-even guard"
                elif be_armed and c["low"] <= be_price:
                    exit_price, reason = be_price, "break-even guard"
                elif c["high"] >= p["tp"]:
                    exit_price, reason = p["tp"], "take-profit"
                elif past_sell_time(finished_at) or uk_day != p["day"]:
                    exit_price, reason = c["close"], "end of day"
                elif (finished_at - p["opened"]).total_seconds() / 60 >= s["max_hold_min"]:
                    exit_price, reason = c["close"], "time limit"
                elif (s["use_wind_down"] and winding_down(finished_at, s)
                      and c["close"] * (1 - p["half"]) >= p["buy"] * (1 + s["wind_down_min_gain_pct"] / 100)):
                    exit_price, reason = c["close"], "banked gain"
                elif (s.get("use_smart_exits") and (finished_at - p["opened"]).total_seconds() / 60 >= s["stale_min"]
                      and favour_pct("long", p["entry"], max(p["peak"], c["high"])) < s["stale_best_pct"]):
                    exit_price, reason = c["close"], "no progress"
                p["peak"] = max(p["peak"], c["high"])
            if exit_price:
                if p["side"] == "short":
                    proceeds = p["cost"] + p["units"] * (p["sell"] - exit_price * (1 + p["half"]))
                else:
                    proceeds = p["units"] * exit_price * (1 - p["half"])
                cash += proceeds
                profit = proceeds - p["cost"]
                trades.append({"symbol": sym, "profit": profit, "reason": reason,
                               "side": p["side"]})
                e = p["entry"]
                fav, adv = ((e / p["lo"] - 1), (e / p["hi"] - 1)) if p["side"] == "short" \
                    else ((p["hi"] / e - 1), (p["lo"] / e - 1))
                journal.append(dict(p["features"], symbol=sym, sector=SECTORS.get(sym, "other"),
                                    opened=p["opened"].astimezone(UK).strftime("%Y-%m-%d %H:%M"),
                                    confidence=p["confidence"], sl_pct=round(p["sl_pct"], 3),
                                    tp_pct=round(p["tp_pct"], 3), reason=reason,
                                    hold_min=int((finished_at - p["opened"]).total_seconds() / 60),
                                    best_pct=round(fav * 100, 3), worst_pct=round(adv * 100, 3),
                                    profit_usd=round(profit, 4),
                                    profit_pct=round(profit / p["cost"] * 100, 3),
                                    won=int(profit > 0)))
                days.setdefault(p["day"], {"profit": 0.0, "trades": 0})
                days[p["day"]]["profit"] += profit
                days[p["day"]]["trades"] += 1
                del open_pos[sym]
                update_bank(bank, pot())
            continue

        day = uk_day
        if WEEKDAY_NAMES[day.weekday()] not in weekdays or not in_buying_window(finished_at, s):
            continue
        current = pot()
        if current < start_usd * STOP_BUYING_BELOW_PCT / 100:
            continue
        day_rec = days.setdefault(day, {"profit": 0.0, "trades": 0})
        if day_rec.get("start") is None:
            day_rec["start"] = current
        if current < day_rec["start"] * (1 - MAX_LOSS_PER_DAY_PCT / 100):
            continue
        if sym == market_symbol and not s.get("trade_market_symbol", True):
            continue

        completed = candles_by_symbol[sym][max(0, i - 30):i + 1]
        mkt_up = mkt_down = True
        score, parts = 0, []
        if market and s["use_market"]:
            up = total = 0
            for k in candles_by_symbol:
                if k == market_symbol or (k, ref_dt) not in refs or k not in last_close:
                    continue
                total += 1
                up += last_close[k] > refs[(k, ref_dt)]
            spy_last = last_close.get(market_symbol)
            hour_avg = sum(spy_closes) / len(spy_closes) if spy_closes else None
            score, parts = market_mood(spy_last, refs.get((market_symbol, ref_dt)), hour_avg, up, total)
            mkt_up = score >= s["market_score_needed"]
            mkt_down = bear_score(parts) >= s["market_score_needed"]
        side = None
        if should_buy(completed, c["close"], s, mkt_up):
            side = "long"
        elif s.get("allow_shorts") and should_short(completed, c["close"], s, mkt_down):
            side = "short"
        sector = SECTORS.get(sym, "other")
        if side and sum(1 for k in open_pos
                        if SECTORS.get(k, "other") == sector) >= s.get("max_per_sector", 99):
            side = None
        if side:
            spy_ref = refs.get((market_symbol, ref_dt)) if market_symbol else None
            sym_ref = refs.get((sym, ref_dt))
            rs = None
            if spy_ref and sym_ref and market_symbol in last_close:
                rs = ((c["close"] / sym_ref) - (last_close[market_symbol] / spy_ref)) * 100
            if side == "short":
                mood_n = bear_score(parts) if (market and s["use_market"]) else None
                f = trade_features(mirror(completed), 1 / c["close"], s, side, mood_n,
                                   None if rs is None else -rs, finished_at)
            else:
                mood_n = score if (market and s["use_market"]) else None
                f = trade_features(completed, c["close"], s, side, mood_n, rs, finished_at)
            conf = confidence(f)
            if conf < s.get("min_confidence", 0):
                side = None
            elif market and s.get("use_weather") and not weather_ok(spy_weather, s)[0]:
                skipped["choppy market"] += 1
                side = None
            else:
                outside = outside_us_hours(finished_at)
                cost_rt = (BACKTEST_PREMARKET_COST_PCT if outside else cost_pct) + \
                    (2 * s.get("cfd_fee_pct", 0) if side == "short" and not outside else 0)
                tp_try = exit_levels(c["close"], f, s, side)[3]
                if not worth_it(tp_try, cost_rt, s)[0]:
                    skipped["not worth the cost"] += 1
                    side = None
        if side:
            size = trade_size_usd(current, min_trade)
            if cash - bank["banked"] >= size:
                half = half_pre if outside_us_hours(finished_at) else half_reg
                sl_px, tp_px, sl_pct, tp_pct = exit_levels(c["close"], f, s, side)
                extra = {"features": f, "confidence": conf, "sl_pct": sl_pct, "tp_pct": tp_pct,
                         "hi": c["close"], "lo": c["close"], "cost_rt": cost_rt}
                if side == "long":
                    buy = c["close"] * (1 + half)
                    open_pos[sym] = {
                        "side": "long", "units": size / buy, "cost": size, "opened": finished_at,
                        "day": day, "entry": c["close"], "buy": buy, "peak": c["close"], "half": half,
                        "sl": sl_px, "tp": tp_px, **extra,
                    }
                else:
                    sell = c["close"] * (1 - half)
                    open_pos[sym] = {
                        "side": "short", "units": size / sell, "cost": size, "opened": finished_at,
                        "day": day, "entry": c["close"], "sell": sell, "peak": c["close"], "half": half,
                        "sl": sl_px, "tp": tp_px, **extra,
                    }
                cash -= size

        current = pot()
        peak = max(peak, current)
        worst = max(worst, (peak - current) / peak * 100)

    # Anything still open (data ended mid-day) is valued at its last price.
    return {"end": pot(), "trades": trades, "days": days, "worst_drop_pct": worst,
            "banked": bank["banked"], "journal": journal, "skipped": dict(skipped)}


# ---------- price history ----------

CACHE_NAME = "price_cache.json"


def load_history(adapter, symbols=None, days=BACKTEST_DAYS, force=False, say=print):
    """Fetch price history through a broker adapter and keep a copy.
    Shares already saved (in the last 12 hours) aren't downloaded again."""
    symbols = symbols or SYMBOLS
    wanted = list(dict.fromkeys([MARKET_SYMBOL] + list(symbols)))
    path = data_file(f"{adapter.key}_{CACHE_NAME}")
    data = {}
    if not force and os.path.exists(path):
        age_h = (time.time() - os.path.getmtime(path)) / 3600
        try:
            with open(path) as f:
                cache = json.load(f)
        except (OSError, ValueError):
            cache = {}
        if age_h < 12 and cache.get("days") == days:
            data = {k: v for k, v in (cache.get("data") or {}).items() if v and k in wanted}
    missing = [k for k in wanted if k not in data]
    if not missing:
        say(f"Using saved prices for {len(data)} shares.")
        return data
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    start = end - dt.timedelta(days=days)
    try:
        adapter.resolve(missing)
    except Exception as e:
        say(f"Couldn't look up the shares: {e}")
    say(f"Downloading {days} days of 5-minute prices for {len(missing)} shares "
        f"(gently, about {len(missing) * 10} seconds)...")
    for sym in missing:
        try:
            data[sym] = adapter.history(sym, start, end)
            say(f"  {sym:<6} {len(data[sym])} candles")
        except Exception as e:
            say(f"  {sym:<6} skipped: {e}")
        data = {k: v for k, v in data.items() if v}
        with open(path, "w") as f:
            json.dump({"symbols": wanted, "days": days, "data": data}, f)
    still = [k for k in wanted if k not in data]
    if still:
        say(f"{len(still)} shares didn't download ({', '.join(still)}). Run it again to fill the gaps.")
    return data


def tradable(data, symbols=None):
    symbols = set(symbols or SYMBOLS)
    return {k: v for k, v in data.items() if k in symbols or k == MARKET_SYMBOL}


def _money(usd):
    gbp = usd / strategy.GBP_TO_USD
    return f"${usd:,.2f} (£{gbp:,.2f})"


def backtest_report(data, start_usd, s=None, min_trade=None, journal_path=None):
    """Run one backtest and return (summary dict, plain-text report)."""
    s = dict(s or STRATEGY, trade_market_symbol=MARKET_SYMBOL in SYMBOLS)
    r = simulate(tradable(data), start_usd, BACKTEST_COST_PCT, s, market_symbol=MARKET_SYMBOL,
                 min_trade=min_trade)
    out = io.StringIO()
    w = lambda *a: print(*a, file=out)
    trades = r["trades"]
    days = {d: v for d, v in r["days"].items() if v["trades"]}
    traded_days = sorted(d for d, v in r["days"].items() if "start" in v)
    w(f"Stance: {STANCES[strategy.STANCE]['label']}   Shorting: {'ON' if s.get('allow_shorts') else 'off'}   "
      f"Loss-cutting: {', '.join(k[4:].replace('_', ' ') for k in strategy.LOSS_CUTTING_KEYS if s.get(k)) or 'off'}")
    w("\nDAY BY DAY")
    for d in traded_days:
        v = r["days"][d]
        w(f"  {d:%a %d %b}   {v['trades']:>2} trades   {'+' if v['profit'] >= 0 else '-'}{_money(abs(v['profit']))}")
    wins = [t for t in trades if t["profit"] > 0]
    green = [d for d in days.values() if d["profit"] > 0]
    end = r["end"]
    w("\nRESULT")
    w(f"Days traded:       {len(traded_days)}")
    w(f"Started with:      {_money(start_usd)}")
    w(f"Ended with:        {_money(end)}   ({(end / start_usd - 1) * 100:+.1f}%)")
    w(f"Trades:            {len(trades)}" + (f"   win rate {len(wins) / len(trades) * 100:.0f}%" if trades else ""))
    if days:
        w(f"Profitable days:   {len(green)} of {len(days)} days with trades")
    w(f"Worst dip in pot:  -{r['worst_drop_pct']:.1f}%")
    w(f"Locked away:       {_money(r['banked'])}  (banking starts at £{BANK_FROM_GBP})")
    if r.get("skipped"):
        w("Skipped by loss-cutting: " + ", ".join(f"{k} {n}" for k, n in r["skipped"].items()))
    reasons = collections.Counter(t["reason"] for t in trades)
    for k, n in sorted(reasons.items()):
        w(f"   {k:<16} {n}")
    w(f"\nCosts assumed: {BACKTEST_COST_PCT}% per round trip in US hours, "
      f"{BACKTEST_PREMARKET_COST_PCT}% outside them. Past prices don't predict future ones.")
    if journal_path:
        write_journal(journal_path, r["journal"], mode="w", platform="backtest")
        w(f"Saved {len(r['journal'])} simulated trades for 'analyse backtest'.")
    summary = {"start": start_usd, "end": round(end, 2), "trades": len(trades), "wins": len(wins),
               "worst_drop_pct": round(r["worst_drop_pct"], 2), "banked": round(r["banked"], 2),
               "days": len(traded_days)}
    return summary, out.getvalue()


def compare_report(data, start_usd, min_trade=None, say=print):
    """Every stance, with and without shorts, judged on two separate periods."""
    variants = []
    old = {k: False for k in strategy.LOSS_CUTTING_KEYS}
    for name, st in STANCES.items():
        base = dict(STRATEGY, trade_market_symbol=MARKET_SYMBOL in SYMBOLS, **{k: st[k] for k in STANCE_KEYS})
        for shorts in (False, True):
            b = dict(base, allow_shorts=shorts)
            tag = f"{st['label']}{' + shorts' if shorts else ''}"
            variants.append((f"{tag} (old rules)", dict(b, **old)))
            variants.append((f"{tag} + loss-cutting", b))
    all_times = sorted({c["time"] for cs in data.values() for c in cs})
    cut = all_times[int(len(all_times) * 2 / 3)] if all_times else ""
    first = {k: [c for c in v if c["time"] < cut] for k, v in tradable(data).items()}
    last = {k: [c for c in v if c["time"] >= cut] for k, v in tradable(data).items()}
    lines = [f"{'Settings':<36}{'Earlier days':>14}{'Later days':>13}{'Trades':>8}", "-" * 71]
    rows = []
    for name, s in variants:
        a = simulate(first, start_usd, BACKTEST_COST_PCT, s, market_symbol=MARKET_SYMBOL, min_trade=min_trade)
        b = simulate(last, start_usd, BACKTEST_COST_PCT, s, market_symbol=MARKET_SYMBOL, min_trade=min_trade)
        row = (name, (a["end"] / start_usd - 1) * 100, (b["end"] / start_usd - 1) * 100,
               len(a["trades"]) + len(b["trades"]))
        rows.append(row)
        lines.append(f"{row[0]:<36}{row[1]:>+13.1f}%{row[2]:>+12.1f}%{row[3]:>8}")
        say(lines[-1])
    lines += ["-" * 71, "Only trust a setting that does well in BOTH columns. Doing nothing = +0.0%."]
    return rows, "\n".join(lines)


# ---------- the trade journal ----------

JOURNAL_COLUMNS = ["opened", "platform", "symbol", "sector", "side", "confidence", "mood", "trend_pct",
                   "dip_pct", "vol1h_pct", "rs_pct", "vol_ratio", "mins_since_open", "uk_hour",
                   "news_score", "news_catalyst", "news_takeaway",
                   "sl_pct", "tp_pct", "reason", "hold_min", "best_pct", "worst_pct",
                   "profit_usd", "profit_pct", "won", "stance", "mode"]


def write_journal(path, rows, mode="a", platform="", trade_mode=""):
    new = mode == "w" or not os.path.exists(path)
    with open(path, mode, newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=JOURNAL_COLUMNS, extrasaction="ignore")
        if new:
            w.writeheader()
        for r in rows:
            w.writerow(dict({"stance": STANCES[strategy.STANCE]["label"], "mode": trade_mode,
                             "platform": platform}, **r))


def analyse_report(path):
    """Group the journal to show which conditions made money. Returns text."""
    if not os.path.exists(path):
        return "No journal yet. It fills up as the bot trades (or after a backtest)."
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return "The journal is empty."
    out = io.StringIO()
    w = lambda *a: print(*a, file=out)

    def num(r, k):
        try:
            return float(r[k]) if r.get(k) not in (None, "", "None") else None
        except ValueError:
            return None
    total = sum(num(r, "profit_usd") or 0 for r in rows)
    wins = sum(int(r.get("won") or 0) for r in rows)
    w(f"{len(rows)} trades: {wins} won ({wins / len(rows) * 100:.0f}%), total {'+' if total >= 0 else '-'}${abs(total):.2f}")
    if len(rows) < 30:
        w("(Under 30 trades: treat every pattern below as a hint, not a finding.)")

    def table(title, key_fn):
        groups = collections.OrderedDict()
        for r in rows:
            k = key_fn(r)
            if k is not None:
                groups.setdefault(k, []).append(r)
        if not groups:
            return
        w(f"\n{title}")
        w(f"  {'':<22}{'trades':>7}{'won':>6}{'avg profit':>12}{'total':>10}")

        def order(k):
            m = re.match(r"-?[0-9.]+", str(k))
            return (0, float(m.group())) if m else (1, str(k))
        for k, g in sorted(groups.items(), key=lambda kv: order(kv[0])):
            p = [num(r, "profit_usd") or 0 for r in g]
            won = sum(int(r.get("won") or 0) for r in g)
            w(f"  {str(k):<22}{len(g):>7}{won / len(g) * 100:>5.0f}%{sum(p) / len(p):>+12.3f}{sum(p):>+10.2f}")

    def bands(key, edges):
        def f(r):
            v = num(r, key)
            if v is None:
                return "unknown"
            for lo, hi in zip(edges, edges[1:]):
                if lo <= v < hi:
                    return f"{lo:g} to {hi:g}"
            return f"{edges[-1]:g}+"
        return f
    table("By platform", lambda r: r.get("platform") or "eToro")
    table("By confidence score", bands("confidence", [0, 40, 50, 60, 70]))
    table("By market mood (signals on our side)",
          lambda r: f"{r['mood']}/3" if r.get("mood") not in (None, "", "None") else "unknown")
    table("Long or short", lambda r: r.get("side") or "long")
    table("By time (UK hour)", lambda r: f"{int(float(r['uk_hour'])):02d}:00" if r.get("uk_hour") else None)
    table("By share's normal hourly move (%)", bands("vol1h_pct", [0, 0.4, 0.7, 1.0, 1.5]))
    table("By news lean (-1 bad .. +1 good)", bands("news_score", [-1, -0.3, -0.05, 0.05, 0.3]))
    table("By news type", lambda r: r.get("news_catalyst") or None)
    table("By sector", lambda r: r.get("sector") or "other")
    table("How trades ended", lambda r: r.get("reason"))
    return out.getvalue()
