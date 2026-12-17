"""
The dashboard web server.

It serves the dashboard page and a small JSON API the page talks to.
Your phone or tablet (through Tailscale) can VIEW everything
and can Pause / Resume. Anything that changes settings, saves keys or
switches to real money only works from this PC itself (localhost), so
nobody else on your network can do it.
"""
import datetime as dt
import hmac
import http.server
import json
import secrets
import urllib.parse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

from brokers import make_adapter
from core import vault
from core.backtester import analyse_report, backtest_report, compare_report, load_history
from core.config import APP_VERSION, PLATFORM_LABELS, data_dir, data_file, is_real_money, resource_path, save_config
from core.engine import JOURNAL_NAME
import core.strategy as S

REAL_MONEY_PHRASE = "REAL MONEY"
DESK_ID = "moneybot"
DESK_NAME = "Money Bot"
THEMES = {"etoro": ("#10b981", "#22d3ee"), "alpaca": ("#fbbf24", "#2563eb"),
          "ibkr": ("#dc2626", "#94a3b8"), "combined": ("#8b5cf6", "#22d3ee")}


def tailscale_address():
    """This computer's Tailscale address (100.x.x.x), if Tailscale is running."""
    for exe in (shutil.which("tailscale"), r"C:\Program Files\Tailscale\tailscale.exe"):
        if exe and os.path.exists(exe):
            try:
                flags = 0x08000000 if sys.platform == "win32" else 0   # no black window
                out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5,
                                     creationflags=flags).stdout.strip().splitlines()
                if out and out[0].startswith("100."):
                    return out[0]
            except Exception:
                pass
    return None


def home_network_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("192.168.0.1", 80))   # nothing is sent; this just picks the Wi-Fi adapter
            ip = sk.getsockname()[0]
        return ip if not ip.startswith(("127.", "100.")) else None
    except Exception:
        return None


def load_partners():
    """Sign-up links shown in setup ("No account? Open one"). Ships with plain links;
    a partner/affiliate link can be dropped into assets/partners.json later, and its
    disclosure and risk warning are then shown next to it."""
    try:
        with open(resource_path("assets", "partners.json"), encoding="utf-8") as f:
            data = json.load(f)
        return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("signup_url")}
    except (OSError, ValueError):
        return {}


def qr_matrix(text):
    try:
        import qrcode
    except ImportError:
        return None
    qr = qrcode.QRCode(border=2)
    qr.add_data(text)
    qr.make(fit=True)
    return ["".join("1" if c else "0" for c in row) for row in qr.get_matrix()]


class App:
    """Everything the web handler needs: the engine, settings and research jobs."""

    def __init__(self, engine, port, share=True):
        self.engine = engine
        self.port = port
        self.share = share
        self.research = {"running": False, "kind": None, "text": "", "started": None}
        self._links = None
        self._links_at = 0
        self.show_window = None          # set by main.py when running as a desktop window
        self.pair_token = self.engine.cfg.get("pair_token")
        if not self.pair_token:
            self.reset_pairing()

    # ---- pairing: a private code your phone gets from the QR code ----

    def reset_pairing(self):
        cfg = json.loads(json.dumps(self.engine.cfg))
        cfg["pair_token"] = secrets.token_urlsafe(18)
        save_config(cfg)
        self.engine.cfg["pair_token"] = cfg["pair_token"]
        self.pair_token = cfg["pair_token"]
        self._links = None
        return self.pair_token

    def token_ok(self, token):
        return bool(token) and hmac.compare_digest(str(token), str(self.pair_token))

    # ---- the desk connection (shared with other Taking Time Back dashboards) ----

    def desk_info(self):
        keys = list(self.engine.runners)
        key = keys[0] if len(keys) == 1 else ("combined" if keys else "etoro")
        a, b = THEMES.get(key, THEMES["etoro"])
        return {"desk": DESK_ID, "name": DESK_NAME, "protocol": 1, "page": "/",
                "theme": {"a": a, "b": b}, "app_version": "1.1.0"}

    def widget_data(self):
        s = self.engine.snapshot()
        rs = s["runners"]
        pot = sum(r["pot_usd"] for r in rs)
        start_day = sum(r["day_start_usd"] for r in rs)
        day = pot - start_day
        fx = s.get("fx") or 1.27
        opened = sum(len(r["positions"]) for r in rs)
        at = s.get("alltime") or {}
        won = at.get("wins", 0)
        lost = at.get("trades", 0) - won
        if s["paused"]:
            status, level = "Paused", "warn"
        elif any(r["status"] == "error" for r in rs):
            status, level = "Connection problem", "bad"
        elif not rs:
            status, level = "No platform set up", "warn"
        else:
            status, level = (s["phase"] or "Running")[:40], "ok" if s.get("live") else "neutral"
        sign = "+" if day >= 0 else "-"
        info = self.desk_info()
        actions = ([{"id": "resume", "label": "Resume", "style": "primary",
                     "confirm": "Resume trading? The bot will look for new trades again."}] if s["paused"] else
                   [{"id": "pause", "label": "Pause", "style": "warn",
                     "confirm": "Pause trading? No new trades. Open trades keep their stop-loss and take-profit."}])
        return {"desk": DESK_ID, "title": DESK_NAME, "theme": info["theme"],
                "status": status, "status_level": level,
                "headline": f"${pot:,.2f}", "headline_sub": f"£{pot / fx:,.2f}",
                "line1": f"Today {sign}${abs(day):.2f} ({sign}£{abs(day) / fx:.2f})",
                "line1_level": "ok" if day > 0.004 else "bad" if day < -0.004 else "neutral",
                "line2": f"{opened} open · {won} won / {lost} lost" + (" · REAL" if s.get("any_real_money") else ""),
                "updated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                "actions": actions}

    def desk_action(self, action):
        if action == "pause":
            self.engine.pause(close_all=False)
            return {"ok": True, "message": "Paused. No new trades."}
        if action == "resume":
            self.engine.resume()
            return {"ok": True, "message": "Resumed."}
        if action == "refresh":
            self.engine.nudge()
            return {"ok": True, "message": "Checking now."}
        return {"ok": False, "message": f"Unknown action {action!r}"}

    def links(self):
        if self._links and time.time() - self._links_at < 120:
            return self._links
        ts = tailscale_address() if self.share else None
        lan = home_network_address() if self.share else None
        phone = f"http://{ts}:{self.port}" if ts else (f"http://{lan}:{self.port}" if lan else None)
        # One QR does both jobs: the phone camera opens the dashboard in Chrome (and remembers the
        # pairing code), and the Taking Time Back app reads the address and code from it to pair.
        pair = phone and f"{phone}/?" + urllib.parse.urlencode({"pair": self.pair_token, "desk": DESK_ID, "name": DESK_NAME})
        self._links = {"local": f"http://localhost:{self.port}", "tailscale": f"http://{ts}:{self.port}" if ts else None,
                       "wifi": f"http://{lan}:{self.port}" if lan else None, "phone": phone, "pair_url": pair,
                       "qr": qr_matrix(pair) if pair else None, "sharing": self.share,
                       "tailscale_running": bool(ts)}
        self._links_at = time.time()
        return self._links

    def public_config(self):
        cfg = self.engine.cfg
        secrets = {}
        for key, fields in vault.SECRET_FIELDS.items():
            if key == "news":
                secrets["news"] = {f["name"]: vault.has_secret(vault.secret_name("news", f["name"])) for f in fields}
                continue
            for mode in (("demo", "real") if key == "etoro" else ("paper", "live")):
                secrets[f"{key}:{mode}"] = {f["name"]: vault.has_secret(vault.secret_name(key, f["name"], mode))
                                            for f in fields}
        return {"config": cfg, "secrets": secrets, "fields": vault.SECRET_FIELDS, "vault": vault.backend_name(),
                "data_dir": data_dir(), "labels": PLATFORM_LABELS, "stances": S.STANCES,
                "real_money_phrase": REAL_MONEY_PHRASE, "partners": load_partners(),
                "demo_trades": self.demo_trade_count(), "version": APP_VERSION}

    def demo_trade_count(self):
        import csv
        path = data_file(JOURNAL_NAME)
        if not os.path.exists(path):
            return 0
        try:
            with open(path, newline="", encoding="utf-8") as f:
                return sum(1 for r in csv.DictReader(f) if (r.get("mode") or "") in ("demo", "paper"))
        except OSError:
            return 0

    def diagnostics(self):
        """A plain-text report for asking for help. Never includes keys or the pairing code."""
        import platform as _pf
        e = self.engine
        s = e.snapshot()
        lines = [f"Money Bot {APP_VERSION}", f"Windows/OS: {_pf.platform()}", f"Python: {_pf.python_version()}",
                 f"Frozen app: {bool(getattr(sys, 'frozen', False))}", f"Key storage: {vault.backend_name()}",
                 f"Stance: {s['stance_label']}  shorts: {s['shorts']}  paused: {s['paused']}",
                 f"Rules: {', '.join(k for k, v in ((s.get('guards') or {}).get('rules') or {}).items() if v)}",
                 f"Phase: {s['phase']}", f"Checks: {s['system']['ticks']}  errors: {s['system']['errors']}",
                 f"Phone sharing: {self.share}  Tailscale running: {self.links().get('tailscale_running')}"]
        for r in s["runners"]:
            lines.append(f"Platform {r['label']} ({r['mode']}): status {r['status']}"
                         + (f", problem: {r['error']}" if r.get("error") else "")
                         + f", pot ${r['pot_usd']:.2f}, open {len(r['positions'])}")
        lines.append("Recent events:")
        lines += [f"  {dt.datetime.fromtimestamp(ev['t'] / 1000).strftime('%d %b %H:%M')}  {ev['text']}"
                  for ev in s["events"][-25:]]
        return "\n".join(lines)

    # ---- actions ----

    def save_settings(self, body):
        """Save settings (and any keys typed in). Real money needs the typed phrase."""
        cfg = json.loads(json.dumps(self.engine.cfg))
        incoming = body.get("platforms") or {}
        for key, new in incoming.items():
            if key not in cfg["platforms"]:
                continue
            old = cfg["platforms"][key]
            mode = new.get("mode", old.get("mode"))
            if is_real_money(key, mode) and not is_real_money(key, old.get("mode")) and new.get("enabled", old.get("enabled")):
                if (body.get("confirm") or "").strip().upper() != REAL_MONEY_PHRASE or body.get("acknowledged") is not True:
                    return {"ok": False, "need_confirm": True,
                            "message": f"Switching {PLATFORM_LABELS[key]} to REAL money."}
            for k in ("enabled", "mode", "pot_usd", "gateway_url", "account_id", "verify_ssl"):
                if k in new:
                    old[k] = float(new[k]) if k == "pot_usd" else new[k]
        for k in ("stance", "allow_shorts", "news_enabled", "llm_model"):
            if k in body:
                cfg[k] = body[k]
        if isinstance(body.get("loss_cutting"), dict):
            cfg["loss_cutting"] = {k: bool(body["loss_cutting"].get(k, cfg["loss_cutting"].get(k, True)))
                                   for k in S.LOSS_CUTTING_KEYS}
        if cfg.get("stance") not in S.STANCES:
            cfg["stance"] = "cautious"
        for item in body.get("secrets") or []:          # [{"platform","mode","name","value"}]
            value = (item.get("value") or "").strip()
            if value:
                vault.set_secret(vault.secret_name(item["platform"], item["name"], item.get("mode")), value)
        if body.get("finish_setup"):
            cfg["setup_done"] = True
        save_config(cfg)
        self.engine.apply_settings(cfg)
        self.engine.nudge()
        return {"ok": True, "message": "Saved."}

    def test_connection(self, body):
        key = body.get("platform")
        if key not in PLATFORM_LABELS:
            return {"ok": False, "message": "Unknown platform."}
        settings = dict(self.engine.cfg["platforms"][key])
        for k in ("mode", "gateway_url", "account_id", "verify_ssl"):
            if k in body:
                settings[k] = body[k]
        typed = {vault.secret_name(key, n, settings.get("mode")): (v or "").strip()
                 for n, v in (body.get("keys") or {}).items()}

        def get_secret(name):
            return typed.get(name) or vault.get_secret(name)
        try:
            ok, msg = make_adapter(key, settings, get_secret).test_connection()
        except Exception as e:
            ok, msg = False, f"Couldn't connect: {str(e)[:200]}"
        return {"ok": ok, "message": msg}

    def start_research(self, body):
        if self.research["running"]:
            return {"ok": False, "message": "A test is already running."}
        kind = body.get("kind", "backtest")
        key = body.get("platform") or next(iter(self.engine.runners), "etoro")
        self.research = {"running": True, "kind": kind, "text": "", "started": time.time()}

        def say(line):
            self.research["text"] += line + "\n"

        def job():
            try:
                if kind == "analyse":
                    say(analyse_report(data_file(JOURNAL_NAME)))
                    return
                settings = dict(self.engine.cfg["platforms"].get(key) or {})
                adapter = make_adapter(key, settings, vault.get_secret)
                data = load_history(adapter, self.engine.watchlist(), say=say)
                pot = float(settings.get("pot_usd") or 36)
                if kind == "compare":
                    compare_report(data, pot, adapter.min_trade_usd, say=say)
                else:
                    _, text = backtest_report(data, pot, min_trade=adapter.min_trade_usd,
                                              journal_path=data_file("backtest_journal.csv"))
                    say(text)
            except Exception as e:
                say(f"The test stopped: {e}")
            finally:
                self.research["running"] = False
        threading.Thread(target=job, daemon=True).start()
        return {"ok": True}


def make_handler(app):
    html_path = resource_path("ui", "dashboard.html")

    class Handler(http.server.BaseHTTPRequestHandler):
        def _local(self):
            return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        def _paired(self):
            return self._local() or app.token_ok(self.headers.get("X-Desk-Token"))

        def _send(self, body, kind="application/json", status=200, cache="no-store"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _logo(self):
            kinds = {".png": "image/png", ".svg": "image/svg+xml", ".jpg": "image/jpeg",
                     ".jpeg": "image/jpeg", ".webp": "image/webp"}
            for folder in (data_dir(), resource_path("assets")):
                for ext, kind in kinds.items():
                    path = os.path.join(folder, "ttb_logo" + ext)
                    if os.path.exists(path):
                        with open(path, "rb") as f:
                            return self._send(f.read(), kind, cache="max-age=300")
            self._send(b"", "text/plain", 404)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/logo":
                return self._logo()
            if path == "/icon":
                p = resource_path("assets", "icon.png")
                if os.path.exists(p):
                    with open(p, "rb") as f:
                        return self._send(f.read(), "image/png", cache="max-age=300")
                return self._send(b"", "text/plain", 404)
            if path == "/api/desk/info":
                return self._send(app.desk_info())
            if path == "/api/desk/widget":
                if not self._paired():
                    return self._send({"ok": False, "message": "Not paired. Scan the QR code again."}, status=401)
                return self._send(app.widget_data())
            if path == "/api/state":
                snap = app.engine.snapshot()
                links = dict(app.links())
                if not self._local():                       # only this PC sees the pairing QR
                    links.update(qr=None, pair_url=None)
                snap["links"] = links
                snap["local"] = self._local()
                snap["paired"] = self._paired()
                snap["desk_app"] = "TTBDesk" in (self.headers.get("User-Agent") or "")
                snap["server_ms"] = int(time.time() * 1000)
                snap["research"] = app.research
                return self._send(snap)
            if path == "/api/config":
                if not self._local():
                    return self._send({"ok": False, "message": "Settings can only be changed on the PC itself."}, status=403)
                return self._send(app.public_config())
            if path == "/manifest.webmanifest":
                return self._send({"name": "Money Bot", "short_name": "Money Bot", "start_url": "/",
                                   "display": "standalone", "background_color": "#070b14", "theme_color": "#070b14",
                                   "icons": [{"src": "/icon", "sizes": "512x512", "type": "image/png", "purpose": "any"}]},
                                  "application/manifest+json")
            if path == "/guide":
                with open(resource_path("ui", "guide.html"), encoding="utf-8") as f:
                    return self._send(f.read(), "text/html; charset=utf-8", cache="max-age=60")
            if path == "/api/diagnostics":
                if not self._local():
                    return self._send({"ok": False}, status=403)
                return self._send(app.diagnostics(), "text/plain; charset=utf-8")
            if path in ("/", "/index.html"):
                with open(html_path, encoding="utf-8") as f:
                    return self._send(f.read(), "text/html; charset=utf-8")
            self._send({"ok": False, "message": "Not found"}, status=404)

        def do_POST(self):
            path = self.path.split("?")[0]
            try:
                length = min(int(self.headers.get("Content-Length") or 0), 200_000)
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                return self._send({"ok": False, "message": "Bad request"}, status=400)
            if path == "/api/desk/action":
                if not self._paired():
                    return self._send({"ok": False, "message": "Not paired. Scan the QR code again."}, status=401)
                return self._send(app.desk_action(str(body.get("id") or "")))
            # The page sends this header; a random website in your browser can't,
            # which stops other pages quietly pressing buttons for you.
            if self.headers.get("X-MoneyBot") != "1":
                return self._send({"ok": False, "message": "Missing app header"}, status=403)
            if path in ("/api/pause", "/api/resume") and not self._paired():
                return self._send({"ok": False, "message": "This device isn't paired. On the PC, open Phone and scan "
                                                           "the QR code with this device."}, status=401)
            if path == "/api/pause":
                if body.get("confirm") is not True:
                    return self._send({"ok": False, "message": "Please confirm."}, status=400)
                app.engine.pause(close_all=bool(body.get("close_all")))
                return self._send({"ok": True})
            if path == "/api/resume":
                if body.get("confirm") is not True:
                    return self._send({"ok": False, "message": "Please confirm."}, status=400)
                app.engine.resume()
                return self._send({"ok": True})
            if not self._local():
                return self._send({"ok": False, "message": "That can only be done on the PC itself."}, status=403)
            if path in ("/api/setup", "/api/settings"):
                return self._send(app.save_settings(body))
            if path == "/api/test_connection":
                return self._send(app.test_connection(body))
            if path == "/api/research":
                return self._send(app.start_research(body))
            if path == "/api/desk/show":
                if app.show_window:
                    app.show_window()
                    return self._send({"ok": True})
                return self._send({"ok": False}, status=404)
            if path == "/api/pair/reset":
                app.reset_pairing()
                return self._send({"ok": True, "message": "New pairing code made. Scan the QR again on each device."})
            self._send({"ok": False, "message": "Not found"}, status=404)

        def handle(self):
            try:
                super().handle()
            except (ConnectionError, TimeoutError):
                pass

        def log_message(self, *args):
            pass

    return Handler


class QuietServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        kind = sys.exc_info()[0]
        if kind and issubclass(kind, (ConnectionError, TimeoutError, OSError)):
            return
        super().handle_error(request, client_address)


def start_server(engine, port, share=True, open_browser=True):
    """Start the dashboard. Returns (server, app) or raises OSError if the port is busy."""
    app = App(engine, port, share)
    host = "0.0.0.0" if share else "127.0.0.1"
    server = QuietServer((host, port), make_handler(app))
    threading.Thread(target=server.serve_forever, name="dashboard", daemon=True).start()
    if open_browser:
        try:
            webbrowser.open(f"http://localhost:{port}")
        except Exception:
            pass
    return server, app
