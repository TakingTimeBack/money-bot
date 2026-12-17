"""
Money Bot - start here.

    py main.py              start the app (dashboard opens in your browser)
    py main.py backtest     test the current settings on the last 90 days
    py main.py compare      compare every stance, with and without shorts
    py main.py analyse      what your trade journal says so far
    py main.py --browser    use your web browser instead of the app window
    py main.py --no-browser start without opening anything (e.g. at log-in)
    py main.py --port 8070  use a different dashboard port

The app sits in the system tray (the little icons by the clock) with
Open dashboard / Pause / Resume / Quit. Only one copy can run at a time:
starting it again just opens the dashboard.
"""
import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from core.config import APP_NAME, APP_VERSION, data_dir, data_file, load_config, resource_path  # noqa: E402

LOCK_PORT = 47251       # a private "I'm running" marker (only ever on this PC)


def shut_down(engine, server=None, code=0):
    """Save, stop everything and end the program for certain.
    (A normal exit can hang on Windows while a network request or the tray is
    still winding down, which is why Quit used to need Task Manager.)"""
    try:
        engine.stop()
        engine.save_state()
    except Exception:
        pass
    try:
        if server is not None:
            server.shutdown()
            server.server_close()
    except Exception:
        pass
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)


def quiet_output():
    """A windowed .exe has nowhere to print, so send messages to a log file."""
    if sys.stdout is None or sys.stderr is None:
        f = open(data_file("app_output.log"), "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


def single_instance():
    """Return a lock object if we're the only copy running, else None."""
    if sys.platform == "win32":
        import ctypes
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\MoneyBot_single_instance")
        if ctypes.windll.kernel32.GetLastError() == 183:      # ERROR_ALREADY_EXISTS
            return None
        return handle
    sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sk.bind(("127.0.0.1", LOCK_PORT))
        sk.listen(1)
    except OSError:
        return None
    return sk


def ask_yes_no(title, text):
    if sys.platform == "win32":
        import ctypes
        return ctypes.windll.user32.MessageBoxW(None, text, title, 0x04 | 0x20 | 0x40000) == 6
    return True


def tell(title, text):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40 | 0x40000)
    else:
        print(f"{title}: {text}")


def make_tray(engine, open_fn, server=None, on_quit=None):
    """The system-tray robot with Open / Pause / Resume / Quit. None if pystray isn't installed."""
    try:
        import pystray
        from PIL import Image
    except ImportError:
        return None
    icon_path = resource_path("assets", "icon.png")
    image = Image.open(icon_path) if os.path.exists(icon_path) else Image.new("RGB", (64, 64), (16, 185, 129))

    def open_dash(icon=None, item=None):
        open_fn()

    def pause(icon, item):
        if ask_yes_no("Pause Money Bot?", "Pause trading?\n\nNo new trades will be opened. Trades already open "
                      "keep their stop-loss and take-profit.\n\n(To close everything too, use the dashboard.)"):
            engine.pause(close_all=False)

    def resume(icon, item):
        if ask_yes_no("Resume Money Bot?", "Resume trading and look for new trades again?"):
            engine.resume()

    def quit_app(icon, item):
        if ask_yes_no("Quit Money Bot?", "Quit Money Bot?\n\nOpen trades stay open on the platform with their "
                      "stop-loss and take-profit, but the bot stops watching them until you start it again."):
            if on_quit:
                on_quit()
            # Hard stop shortly after the tray closes, even if something is still busy.
            threading.Timer(2.0, shut_down, args=(engine, server)).start()
            try:
                icon.stop()
            finally:
                shut_down(engine, server)

    menu = pystray.Menu(
        pystray.MenuItem("Open Money Bot", open_dash, default=True),
        pystray.MenuItem(lambda item: "Status: PAUSED" if engine.paused else "Status: running", None, enabled=False),
        pystray.MenuItem("Pause trading...", pause, visible=lambda item: not engine.paused),
        pystray.MenuItem("Resume trading...", resume, visible=lambda item: engine.paused),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_app),
    )
    return pystray.Icon(APP_NAME, image, f"Money Bot {APP_VERSION}", menu)


def run_tray(engine, url, server=None):
    """Browser mode: tray icon in the foreground. Returns False if there's no tray."""
    icon = make_tray(engine, lambda: webbrowser.open(url), server)
    if icon is None:
        return False
    icon.run()
    return True


def run_window(engine, url, server, app, start_hidden=False):
    """Desktop-app mode: the dashboard in its own window (Microsoft Edge WebView2,
    built into Windows 10/11), with the tray robot alongside. Closing the window
    tucks Money Bot away in the tray; Quit is in the tray menu.
    Returns False if a window can't be made, so the caller can fall back to the browser."""
    try:
        import webview
    except ImportError:
        return False
    state = {"quitting": False, "told": False}
    window = webview.create_window("Money Bot", url, width=1440, height=900, min_size=(900, 600),
                                   background_color="#070b14", text_select=True, hidden=start_hidden)

    def show():
        try:
            window.show()
            window.restore()
        except Exception:
            pass

    icon = make_tray(engine, show, server, on_quit=lambda: state.update(quitting=True))

    def on_closing():
        if state["quitting"] or icon is None:
            return True                       # no tray to hide in: closing quits
        window.hide()
        if not state["told"]:
            state["told"] = True
            try:
                icon.notify("Money Bot is still running. Find it by the clock (right-click the robot to quit).",
                            "Money Bot")
            except Exception:
                pass
        return False                          # keep running in the tray

    window.events.closing += on_closing
    app.show_window = show
    if icon is not None:
        icon.run_detached()
    try:
        webview.start(private_mode=False, storage_path=data_file("window"),
                      icon=resource_path("assets", "icon.ico"))
    except Exception as e:
        print(f"Couldn't open the app window ({e}); using the browser instead.")
        app.show_window = None
        if icon is not None:
            icon.stop()
        return False
    shut_down(engine, server)                 # the window was closed for good
    return True


def bring_forward(port, url):
    """Money Bot is already running: ask it to show its window (or open the browser)."""
    import urllib.request
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/desk/show", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "X-MoneyBot": "1"})
        with urllib.request.urlopen(req, timeout=3) as r:
            if r.status == 200:
                return
    except Exception:
        pass
    webbrowser.open(url)


def cli_research(kind, platform):
    from brokers import make_adapter
    from core import vault
    from core.backtester import analyse_report, backtest_report, compare_report, load_history
    import core.strategy as S
    cfg = load_config()
    S.apply_stance(cfg.get("stance", "cautious"))
    S.STRATEGY["allow_shorts"] = bool(cfg.get("allow_shorts"))
    if kind == "analyse":
        which = data_file("backtest_journal.csv") if platform == "backtest" else data_file("trade_journal.csv")
        print(analyse_report(which))
        return
    key = platform or next((k for k, v in cfg["platforms"].items() if v.get("enabled")), "etoro")
    settings = cfg["platforms"][key]
    adapter = make_adapter(key, settings, vault.get_secret)
    data = load_history(adapter, cfg.get("symbols") or S.SYMBOLS)
    if not data:
        print("No price data came back, so there's nothing to test.")
        return
    pot = float(settings.get("pot_usd") or 36)
    if kind == "compare":
        compare_report(data, pot, adapter.min_trade_usd)
    else:
        _, text = backtest_report(data, pot, min_trade=adapter.min_trade_usd,
                                  journal_path=data_file("backtest_journal.csv"))
        print(text)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="MoneyBot", description="Money Bot - a learning experiment in automated trading")
    parser.add_argument("command", nargs="?", choices=["run", "backtest", "compare", "analyse"], default="run")
    parser.add_argument("platform", nargs="?", default=None,
                        help="etoro / alpaca / ibkr (for backtest/compare), or 'backtest' after analyse")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-tray", action="store_true")
    parser.add_argument("--browser", action="store_true", help="use your web browser instead of the app window")
    args = parser.parse_args(argv)

    if args.command != "run":
        cli_research(args.command, args.platform)
        return 0

    quiet_output()
    cfg = load_config()
    port = args.port or int(cfg.get("dashboard_port") or 8060)
    url = f"http://localhost:{port}"

    lock = single_instance()
    if lock is None:
        bring_forward(port, url)      # already running: just show it
        return 0
    window_mode = not args.browser and not args.no_tray

    from core.engine import Engine
    from ui.server import start_server

    print(f"Money Bot {APP_VERSION} - your data folder: {data_dir()}")
    engine = Engine(cfg)
    try:
        server, app = start_server(engine, port, share=bool(cfg.get("dashboard_share", True)), open_browser=False)
    except OSError:
        tell("Money Bot", f"Port {port} is already in use by another program.\n\nChange \"dashboard_port\" in "
             f"{data_file('config.json')} or start with --port 8070.")
        return 1
    print(f"Dashboard: {url}")
    engine.start()

    if window_mode and run_window(engine, url, server, app, start_hidden=args.no_browser):
        return 0
    if not args.no_browser:
        webbrowser.open(url)
    if not args.no_tray and run_tray(engine, url, server):
        shut_down(engine, server)
    print("Running. Press Ctrl+C to stop. (Install pystray + pillow for a tray icon.)")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        shut_down(engine, server)
    return 0


if __name__ == "__main__":
    sys.exit(main())
