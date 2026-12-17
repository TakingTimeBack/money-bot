"""
Where Money Bot keeps its settings and files.

Everything the app writes (settings, state, journals, caches) lives in
%APPDATA%\\MoneyBot on Windows, never next to the program in C:\\Program Files,
so installing an update can never wipe your history. API keys are NOT stored
here; they go in the vault (see vault.py).
"""
import copy
import json
import os
import sys

APP_NAME = "MoneyBot"
APP_VERSION = "1.0.0"


def data_dir():
    """The folder for your settings and history, created if missing."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        path = os.path.join(base, APP_NAME)
    else:
        path = os.path.join(os.path.expanduser("~"), ".moneybot")
    os.makedirs(path, exist_ok=True)
    return path


def data_file(name):
    return os.path.join(data_dir(), name)


def resource_path(*parts):
    """A file bundled with the app (works both from source and from the .exe)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, *parts)


PLATFORM_LABELS = {"etoro": "eToro", "alpaca": "Alpaca", "ibkr": "IBKR"}

DEFAULT_CONFIG = {
    "setup_done": False,
    "platforms": {
        # mode: "demo" (eToro) / "paper" (Alpaca, IBKR) = pretend money; "real" / "live" = real money
        "etoro": {"enabled": False, "mode": "demo", "pot_usd": 36.0},
        "alpaca": {"enabled": False, "mode": "paper", "pot_usd": 36.0},
        "ibkr": {"enabled": False, "mode": "paper", "pot_usd": 36.0,
                 "gateway_url": "https://localhost:5001/v1/api", "account_id": "",
                 "verify_ssl": False},
    },
    "stance": "cautious",
    "allow_shorts": False,
    # Loss-cutting rules (each can be switched off in Settings)
    "loss_cutting": {"use_cost_check": True, "use_smart_exits": True, "use_weather": True,
                     "use_learning": True, "use_earnings_block": True, "use_daily_brief": False},
    "news_enabled": True,
    "news_rss_feeds": [
        "https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbols}&region=US&lang=en-US",
    ],
    "llm_model": "claude-haiku-5-5",
    "trading_hours": "24/5",
    "dashboard_port": 8060,         # the dashboard address: http://localhost:8060
    "dashboard_share": True,
    "symbols": None,              # None = the built-in 40-share list
    "show_learning_banner": True,
}


def _merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    path = data_file("config.json")
    saved = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
    return _merge(DEFAULT_CONFIG, saved)


def save_config(cfg):
    path = data_file("config.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, path)


def is_real_money(platform_key, mode):
    return mode in ("real", "live")
