# Money Bot: setup guide

*A Taking Time Back Project · version 1.0*

Money Bot is a small Windows app that trades shares for you, automatically, in small amounts, and shows you every decision it makes. It's built for **curious beginners** who want to see what an automated trading bot actually does, honestly.

> **Please read this first.** Money Bot is an experiment, not a money machine and not financial advice. Most automated strategies lose money once costs are included, and this one often does too. Start in **Demo** (pretend money), and only ever use real money you can afford to lose completely.

---

## 1. What you need

- A **Windows 10 or 11 PC** that stays on while you want it to trade. The bot only works while the PC is awake and Money Bot is running.
- An account with **eToro** (easiest), **Alpaca** or **Interactive Brokers (IBKR)**. You can start with a free Demo or Paper account: no money needed.
- About **15 minutes**.
- *Optional:* a phone, plus the free **Tailscale** app, to check in from anywhere.

---

## 2. Install Money Bot

1. Download **MoneyBot_Setup_1.0.0.exe**.
2. Double-click it. If Windows shows **"Windows protected your PC"**, click **More info → Run anyway**. This appears because the app is new and doesn't have a paid publisher certificate yet.
3. Read and accept the disclaimer, choose whether you want a desktop shortcut, and press **Install**.
4. Money Bot opens in its own window, and a small **robot icon** appears by the clock (in the system tray).
5. If Windows Firewall asks about Money Bot, tick **Private networks** only and press **Allow**. This is only needed if you want to watch from your phone.

You don't need to install Python or anything else.

---

## 3. Get a Demo key from your platform

Money Bot talks to your trading platform using an **API key**: a password made just for apps. Make one for **Demo** first.

### eToro

1. Log in at **etoro.com** in a web browser on your PC. Use a full-width window: the option is hidden on narrow screens.
2. Go to **Settings → Trading → API Key Management → Create New Key**.
3. Choose **Demo**, and tick **Trading (read and write)** and **Market Data (read)**.
4. Copy the **Public API Key**, and the **Private (User) Key** shown next to it.

The private key is shown **only once**, so paste it into Money Bot straight away (next step), or keep it somewhere safe.

### Alpaca

1. Log in at **alpaca.markets** and switch to your **Paper** account (top left).
2. On the home page, under **API Keys**, press **Generate New Keys**.
3. Copy the **Key ID** and the **Secret Key**. The secret is shown once.

### Interactive Brokers (IBKR)

IBKR doesn't use keys. Instead, you run IBKR's small *Client Portal Gateway* program and log in through your browser. It's the most fiddly option, so start with eToro or Alpaca if you can. The steps are in **section 12**.

---

## 4. The setup wizard

The first time Money Bot opens, a short wizard appears.

1. **Welcome.** Read it, tick the box to say you understand it's an experiment, and press **Let's set it up**.
2. **Platforms.**
   - Switch on your platform and leave the mode on **Demo** (or **Paper**).
   - Set the **pot**: how many dollars the bot may use on that platform. Each platform has its own separate pot.
   - Paste your keys and press **Test connection**. You want a green ✓. Test connection only reads your account; it never trades.
3. **How careful should it be?**
   - **Cautious:** the pickiest; trades least. Start here.
   - **Balanced:** trades more often.
   - **Bold:** trades the most, and takes the most risk.
   - **Allow shorts:** lets the bot bet on falls as well as rises. Leave it off to begin with.
   - **Loss-cutting rules:** leave them all on (see section 8).
   - **News radar:** reads headlines and nudges decisions a little. Leave it on.
4. **Ready.** Press **Finish**. Money Bot starts watching the market within a minute.

You can change all of this later with the **⚙** button.

**Your keys are safe:** they're stored in **Windows Credential Manager**, the same place Windows keeps its own passwords, never in a plain text file. Money Bot only sends them to your trading platform.

---

## 5. Reading the dashboard

Everything fits on one screen.

- **Watchlist (top left).** About 40 large US shares, each tile shaded green or red by how much it has moved. Tiles with a **solid outline** are trades the bot is in; **dashed** ones are close to a trade. The **robot** in the middle tells you what it's doing. Tap it for an update.
- **Pot & results (top right).**
  - Your pot, in dollars and pounds.
  - Money **locked away**: once a pot grows past £100, half of each new high is set aside and never traded.
  - **Every** finished trade as a green (won) or red (lost) square. Nothing is hidden.
- **Pot today.** A line chart, with a dot wherever a trade closed.
- **Holding now / Next up.** Open trades, with where the stop-loss and target sit, and the best setups waiting.
- **Market mood.** Whether the market is broadly rising, plus the loss-cutting rules' status: weather, earnings and so on.
- **News radar.** Recent headlines and how they've been read.
- **Bot feed** and the **terminal.** Every order, buy and sell, as it happens.
- The line under the watchlist always says **why** the bot is or isn't trading right now.

**Quiet is normal.** On Cautious, many hours pass with no trades. It also sits out:
- the first hour after the US market opens (14:30 UK time)
- choppy markets
- shares with risky news

---

## 6. Pause, resume and quit

- **Pause** (top right): no new trades. Open trades keep their stop-loss and take-profit, and the bot keeps watching them. You can also tick **close every open trade now**. Pause stays on even after a restart.
- **Resume:** starts looking for trades again.
- **Closing the window** doesn't stop Money Bot: it keeps running by the clock. To stop it completely, **right-click the robot by the clock → Quit**.
- When Money Bot is stopped, any open trades stay on your platform with their stop-loss and take-profit, but the bot isn't watching them.

---

## 7. Watch from your phone (optional)

Your phone connects to Money Bot on your PC through **Tailscale**. Tailscale is a free private network between your own devices, so nothing is opened up to the internet.

1. Install **Tailscale** (tailscale.com/download) on the **PC** and on your **phone**, and sign in to both with the **same account**.
2. Make sure Tailscale is switched **on**, on the phone.
3. In Money Bot press **📱 Phone**. A QR code appears.
4. Scan it with the phone's camera. Money Bot opens in the phone's browser, and the phone is now **paired**: it can watch, **Pause** and **Resume**. Settings and keys can only be changed on the PC itself.
5. For an app icon:
   - **Android Chrome:** tap **⋮ → Add to Home screen**.
   - **iPhone Safari:** tap **Share → Add to Home Screen**.

The QR code contains a private pairing code, so only scan it with your own devices. To unpair everything, press **📱 Phone → Reset pairing** on the PC.

A device that hasn't been paired can still watch, and shows **🔒 View only**.

---

## 8. The loss-cutting rules

Each rule can be switched off in **⚙ Settings**, but we suggest leaving them on.

- **Worth-it check:** skips trades where the likely gain can't comfortably beat the trading costs (the spread, plus eToro's CFD fee for shorts and for trades outside US hours).
- **Smarter exits:**
  - Targets are set closer.
  - Once a trade has been up by a little, it isn't allowed to turn into a loss.
  - It gets out of trades that go nowhere for 45 minutes.
- **Market weather:** no new trades while the market is choppy (moving a lot, going nowhere).
- **Earnings days:** no new trades in a share on the day it reports its results.
- **Learn from the journal:** after 150 finished trades, gently nudges decisions using how similar past trades went.
- **Daily brief file (advanced, off at first):** see section 12.

These rules aim to **cut losses**. They can't make a strategy profitable.

---

## 9. Try ideas safely (Results)

Press **📊 Results**:

- **Backtest current settings:** replays the last 90 days of prices through your current rules. It takes a few minutes the first time.
- **Compare stances:** every stance, with and without shorts and the loss-cutting rules, judged on two separate periods. Only trust a setting that does well in **both**.
- **Analyse my journal:** groups your finished trades (by time of day, confidence, news and so on) to show what actually made or lost money. Under about 30 trades, treat it as a hint, not a finding.

Past prices don't predict future ones. A good backtest is a reason to try something in Demo, not proof it works.

---

## 10. Going real money (please don't rush)

We suggest at least **a week in Demo** first, watching what the bot does and why.

When you're ready:

1. On eToro, make a **new key** for **Real** (Demo and Real keys are different).
2. In **⚙ Settings**, switch the platform's mode to **Real money**. Set a **small pot**, paste the Real keys and press **Test connection**.
3. Press **Save**. Money Bot asks you to tick three boxes and type **REAL MONEY**.
4. A red **REAL MONEY** badge appears at the top of the dashboard.

Things to know:

- **eToro and CFDs:** trades outside US market hours, and all shorts, are **CFDs**. These cost more, and they carry extra risk. Check eToro's fee page.
- **eToro minimum:** trades must be at least $10, so a pot under about $40 can only hold a few trades at once.
- **Safety nets (always on):**
  - a daily loss limit
  - no new trades if the pot falls below half its starting value
  - banking of gains once the pot passes £100

---

## 11. Troubleshooting

- **Test connection fails.** Check you copied **both** keys in full, and that the key type matches the mode: Demo key with Demo, Real key with Real. On eToro, check the key has Trading and Market Data permissions.
- **No trades for hours.** Usually normal. Read the line under the watchlist: it says why (first hour after the open, choppy market, not enough spare cash, Cautious being picky).
- **The phone can't load it.** Check:
  - Tailscale is on, on **both** devices
  - the PC is awake
  - Money Bot is running
  - Windows Firewall allows Money Bot on Private networks (Start → *Allow an app through Windows Firewall*)
- **The window doesn't open, or the dashboard opens in your browser instead.** The app window needs **Microsoft Edge WebView2**, which is built into Windows 11 and most Windows 10 PCs. If it's missing, Money Bot uses your browser automatically. You can install WebView2 from Microsoft for the proper window.
- **"Money Bot is already running".** Opening it again just brings the existing window forward.
- **Something else.** Press **? → Copy diagnostics for support** and paste the report into your message. It never includes your keys or pairing code.

**Where your data lives:** `%APPDATA%\MoneyBot` (paste that into File Explorer's address bar). It holds:
- your settings
- the trade journal
- logs
- the price cache

Uninstalling keeps this folder, so reinstalling remembers everything. To start completely fresh, delete the folder. Your keys stay in Credential Manager until you remove them in Settings.

---

## 12. Advanced

### Interactive Brokers (IBKR)

1. Install Java (java.com) if you don't have it.
2. Download IBKR's **Client Portal Gateway** and unzip it, e.g. to `C:\IBKR`.
3. In that folder, run `bin\run.bat root\conf.yaml`.
4. Visit **https://localhost:5001** in your browser. Accept the security warning (it's your own PC) and log in with your **paper** username first.
5. In Money Bot, switch on IBKR (mode **Paper**) and press **Test connection**.

The gateway logs you out about once a day; just log in again in the browser.

### Daily brief file

If a file called `daily_brief.json`, for today's US trading day, is put in the Money Bot data folder or the app's folder, Money Bot reads it. It can:
- mark shares to **avoid today**
- list market events (such as US inflation figures) to **sit out**
- add a view of each share to the News radar

It never opens or closes trades. It's **off** until you switch it on in **⚙ Settings**. How to write the file (by hand, with a script, or with a scheduled AI assistant) is in `docs/DAILY_BRIEF.md`.

### Command line

From the install folder:
- `MoneyBot.exe --browser` uses your web browser instead of the app window.
- `MoneyBot.exe backtest`, `compare` and `analyse` run research without opening the app.

---

## 13. Words you'll see

- **Demo / Paper:** pretend money. Everything works the same, but nothing real is at risk.
- **Pot:** the dollars the bot may use on a platform.
- **Dip:** a short fall in a share that's been rising. Money Bot buys these.
- **Stance:** how picky the bot is (Cautious, Balanced or Bold).
- **Stop-loss:** an automatic sell if a trade falls too far.
- **Take-profit (target):** an automatic sell once a trade has gained enough.
- **Short:** a bet that a share will fall.
- **CFD:** a contract that tracks a share's price without owning it. It costs more, and carries extra risk.
- **Spread:** the small gap between the buy and sell price, which every trade pays.
- **Confidence:** Money Bot's 0–100 score for a setup. It only trades above the stance's minimum.

---

## 14. Privacy

- Money Bot has **no account and no tracking**, and collects nothing about you.
- Everything stays on your PC.
- It only connects to:
  - the trading platforms you switch on
  - public news and earnings-calendar sources
  - optionally, the Anthropic AI service, if you add your own key for reading headlines
- Your phone connects directly to your PC through your own Tailscale network.

*Money Bot is provided as is, without warranty. It is not financial advice, and you use it at your own risk.*
