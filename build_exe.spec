# PyInstaller recipe for Money Bot.
# Build with:   py -m PyInstaller build_exe.spec --noconfirm
# Result:       dist\MoneyBot\MoneyBot.exe  (a folder, which installer.iss packs up)

import os

block_cipher = None
here = os.path.abspath(".")

datas = [
    ("ui/dashboard.html", "ui"),
    ("ui/guide.html", "ui"),
    ("assets/partners.json", "assets"),
    ("assets/icon.png", "assets"),
    ("assets/icon.ico", "assets"),
]
# Bundle the Taking Time Back logo too, if you've put one in assets\ (ttb_logo.png/.svg/.jpg/.webp).
for ext in (".png", ".svg", ".jpg", ".jpeg", ".webp"):
    p = os.path.join("assets", "ttb_logo" + ext)
    if os.path.exists(p):
        datas.append((p, "assets"))

a = Analysis(
    ["main.py"],
    pathex=[here],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "brokers.etoro", "brokers.alpaca", "brokers.ibkr",
        "keyring.backends.Windows",
        "pystray._win32", "tzdata",
        "webview", "webview.platforms.winforms", "webview.platforms.edgechromium", "clr",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas"],
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MoneyBot",
    icon="assets/icon.ico",
    console=False,          # no black window; messages go to %APPDATA%\MoneyBot\app_output.log
    disable_windowed_traceback=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="MoneyBot")
