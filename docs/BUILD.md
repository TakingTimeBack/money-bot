# Run, test and build Money Bot from the source code

Most people should use the installer from the [Releases page](../../../releases). This page is for anyone who wants to run the code directly, check it, or build their own copy.

You need **Windows 10 or 11** and **Python 3.10 or newer** (python.org; tick "Add python.exe to PATH" when installing).

## 1. Run it from source

Download the code (green **Code** button → **Download ZIP**) and unzip it. Then open **Command Prompt** in that folder and type each line, pressing Enter after each:

```
py -m pip install -r requirements.txt
py assets\make_icon.py
py main.py
```

Money Bot opens in its own window and the setup wizard starts. Leave every platform on **Demo** or **Paper**. `py main.py --browser` uses your web browser instead of the app window.

Research from the command line (no trades are placed):

```
py main.py backtest etoro
py main.py compare etoro
py main.py analyse
```

## 2. Run the tests

```
py -m unittest discover -s tests -v
```

The tests use pretend brokers and never contact a real platform. To see the dashboard filled with sample data, without connecting anything, run `py tests\demo_dashboard.py` and open http://localhost:8065.

## 3. Build the app and the installer

Double-click **build_windows.bat**. It installs what it needs and builds:
- the app: `dist\MoneyBot\MoneyBot.exe`
- the installer: `Output\MoneyBot_Setup_<version>.exe`, if **Inno Setup** (free, jrsoftware.org) is installed

The installer installs without admin rights and offers a desktop shortcut and "start when I log in".

Windows SmartScreen may warn about an "unrecognised app", because the .exe isn't code-signed. Click **More info → Run anyway**.

## 4. Checks before trusting a build

- [ ] The wizard runs, and Test connection shows a green tick in Demo.
- [ ] The dashboard shows prices, market mood and the "now" line within 2 minutes.
- [ ] Pause shows a banner and the robot dozes. Restart the app and it's still paused.
- [ ] Resume shows "RESUMED" in the bot feed.
- [ ] Settings → switch to Real asks you to tick the warnings and type REAL MONEY.
- [ ] The tray icon menu works, and starting the app twice just brings the window back.
- [ ] Phone: with Tailscale on, scan the QR code and check Pause/Resume from the phone.

Money Bot's data folder is `%APPDATA%\MoneyBot` (paste that into File Explorer's address bar).

See also: [ARCHITECTURE.md](ARCHITECTURE.md) (how the code fits together) and [DESK_PROTOCOL.md](DESK_PROTOCOL.md) (the phone connection).
