# Money Bot

**A free, open-source share-trading bot for curious beginners, built to show you honestly what a trading bot does, losses included.**

*A Taking Time Back project.*

![The Money Bot dashboard, showing sample data](docs/images/dashboard.png)
<sub>The dashboard, running on sample data.</sub>

Social media is full of "my AI bot made £10k while I slept" posts. Money Bot is the opposite. It's a real bot that trades real shares through your own broker account, and it counts every loss as loudly as every win. It's for people who want to *see* what automated trading looks like before believing anyone's screenshots.

> **Money Bot is not financial advice and it can lose money. It often does.** It starts in Demo mode with pretend money and won't touch real money until you tick the warnings and type `REAL MONEY`. Please read [DISCLAIMER.txt](docs/DISCLAIMER.txt) first.

---

## What it does

- **Watches about 40 large US shares** (Apple, Nvidia, Tesla and similar) and looks for short-term moves.
- **Trades through your own account** on **eToro**, **Alpaca** or **Interactive Brokers**, using API keys you make yourself. Your keys stay on your PC, in Windows' own secure storage.
- **Shows its thinking** on one dashboard: what it's watching, how confident it is and why, what it's holding, every trade won or lost, and the news it's reading.
- **Cuts losses on purpose**, with rules you can switch on and off:
  - It skips trades that can't beat their own trading costs.
  - It doesn't let a winning trade turn into a loss.
  - It leaves trades that go nowhere.
  - It sits out choppy markets.
  - It avoids shares on the day they report results.
  - Once it has enough history, it learns from its own trade journal.
- **Lets you test ideas on past prices** (backtesting) before risking anything.
- **Works from your phone** over your own private Tailscale network, so you can check on it or pause it from anywhere.
- **Runs as a proper Windows app**, with a setup wizard, an installer, a tray icon and a plain-English guide built in.

## Honest results so far

Money Bot started as my own experiment, with about £28 of real money I was prepared to lose. Here's what that taught me:

- **The first version mostly lost.** In its first 63 real trades:
  - only 3 reached their profit target;
  - the typical target was about +1.4%, but the typical trade only ever got to about +0.1% at its best;
  - trading costs ate most of what was left.
- **So the next version is about cutting losses, not chasing gains.** Tested on the same 90 days of real prices, with the *Balanced* setting and shorting on, the loss-cutting rules:
  - reduced the loss from **−10.8% to −5.5%** in the first half of the period;
  - reduced the loss from **−4.5% to −0.6%** in the second half.

That's *less bad*, not *good*. Past results, including backtests, don't predict future ones. If you want to know whether it works, that's the honest answer: not reliably, and nothing I've seen online does either. The fun is in watching *why*.

## Get started

1. **Download** `MoneyBot_Setup_x.x.x.exe` from the [Releases page](../../releases) and run it.
   - Windows may say "unrecognised app", because it isn't code-signed. Click **More info → Run anyway**.
2. **Make a Demo key** on your platform (eToro: Settings → Trading → API Key Management → Create New Key → *Demo*). The full steps for each platform are in the guide.
3. **Follow the setup wizard**: paste your key, press **Test connection**, and pick a stance (Cautious, Balanced or Bold).
4. **Watch it trade pretend money for a while.** Press **?** in the app at any time for the guide.

The full guide is in [docs/GUIDE.md](docs/GUIDE.md) and inside the app.

**Needs:** Windows 10 or 11, and an account with eToro, Alpaca (US-focused) or Interactive Brokers. The phone view is optional and needs the free Tailscale app.

## How it keeps you safe

- **Demo/Paper first.** Real money needs three ticked warnings and typing `REAL MONEY`. It can only be switched on from the PC itself, never from a phone.
- **Small trades, sized to your pot**, with a stop-loss on every trade.
- **Loss limits.** No new trades after the pot falls 10% in a day, and none at all if it halves.
- **Gains get banked.** Once the pot passes £100, half of each new high is locked away and never traded again.
- **Pause from anywhere.** Pausing is remembered across restarts.
- **Your keys never leave your PC.** They're stored in Windows Credential Manager and are never written into logs or shown on the dashboard.
- **No accounts, no tracking, no data sent to me.** See [PRIVACY.md](docs/PRIVACY.md).
- **No affiliate links.** I don't earn anything if you open a broker account.

## Under the bonnet

Money Bot is written in plain Python: no web framework and no database. The dashboard is a single HTML file served by Python's own web server.

| Folder | What's in it |
|---|---|
| `core/` | Strategy, engine, backtester, news reader, earnings calendar, key storage |
| `brokers/` | One small adapter each for eToro, Alpaca and IBKR |
| `ui/` | The dashboard, the guide, and the local web server |
| `tests/` | 39 tests using pretend brokers, plus a sample-data dashboard |
| `docs/` | Guide, [build steps](docs/BUILD.md), [architecture](docs/ARCHITECTURE.md), [phone protocol](docs/DESK_PROTOCOL.md), [daily brief format](docs/DAILY_BRIEF.md) |

To run from source, run the tests, or build the installer yourself, see [docs/BUILD.md](docs/BUILD.md).

## Contributing

Ideas, bug reports and pull requests are welcome. If you find a way to make it lose *less*, I'd especially love to hear it. Please don't open issues asking for profitable settings: there aren't any I can promise. To report a security problem, see [SECURITY.md](SECURITY.md).

## About

Money Bot is made by **Carl Wright** as part of **[Taking Time Back](https://takingtimeback.com)**, my side-project studio in North Wales making apps, games and honest experiments. Say hello on X at [@TakingTimeBk](https://x.com/TakingTimeBk).

Released under the [MIT Licence](LICENSE). Money Bot isn't affiliated with or endorsed by eToro, Alpaca or Interactive Brokers.
