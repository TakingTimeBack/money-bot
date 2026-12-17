# How Money Bot is built

A plain map of the code, for future you, helpers, or a platform that might want it.

```
main.py              Starts everything: one-copy-only lock, engine, dashboard server, app window + tray
core/config.py       Settings file (%APPDATA%\MoneyBot\config.json) and paths
core/vault.py        API keys: Windows Credential Manager, or a DPAPI-encrypted file
core/strategy.py     The trading rules (dip in an uptrend, mood, confidence, exits, sessions, loss-cutting)
core/engine.py       The once-a-minute loop: shared signals, one isolated pot per platform, pause/resume
core/backtester.py   Replays past prices through the same rules; compare and journal analysis
core/news.py         News radar: headlines -> takeaway, sentiment, catalyst, high-risk
core/earnings.py     Earnings-day calendar
core/brief.py        Optional daily brief file
brokers/base.py      The shape every broker adapter follows (+ polite retries)
brokers/etoro.py     eToro public API
brokers/alpaca.py    Alpaca trading + market data
brokers/ibkr.py      Interactive Brokers Client Portal gateway
ui/server.py         Local web server + JSON API; pairing; the desk connection
ui/dashboard.html    The whole dashboard (one file, no build step)
ui/guide.html        The setup guide (made from docs/GUIDE.md)
tests/               Automated tests with fake brokers; demo_dashboard.py shows sample data
```

**Safety by design**
- **Demo first.** Real money needs three acknowledgements and REAL MONEY typed.
- **Who can do what.** Settings and keys only change from the PC itself. Phones must be paired to Pause or Resume.
- **Every platform has its own pot**, with a daily loss limit, a pot floor and banking.
- **Pause persists** across restarts.

**Adding a broker:** write one `brokers/<name>.py` class with the methods in `brokers/base.py`, register it in `brokers/__init__.py`, and add its key fields to `core/vault.py`.

**The desk connection** (used by phones and companion apps) is described in `DESK_PROTOCOL.md`.
