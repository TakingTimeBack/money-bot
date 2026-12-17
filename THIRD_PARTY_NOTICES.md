# Open-source credits

Money Bot's own code is under the MIT Licence (see [LICENSE](LICENSE)). The Windows app and installer also include these open-source libraries, each under its own licence:

| Library | What it does in Money Bot | Licence |
|---|---|---|
| [requests](https://github.com/psf/requests) | Talking to broker APIs and news feeds | Apache-2.0 |
| [tzdata](https://github.com/python/tzdata) | Time zones (New York and London) on Windows | Apache-2.0 |
| [keyring](https://github.com/jaraco/keyring) | Keeping API keys in Windows Credential Manager | MIT |
| [qrcode](https://github.com/lincolnloop/python-qrcode) | The phone pairing QR code | BSD |
| [pystray](https://github.com/moses-palmer/pystray) | The tray icon | LGPL-3.0 |
| [Pillow](https://github.com/python-pillow/Pillow) | Icon images | MIT-CMU |
| [pywebview](https://github.com/r0x0r/pywebview) | The app window (uses Microsoft Edge WebView2) | BSD-3-Clause |
| [PyInstaller](https://github.com/pyinstaller/pyinstaller) | Packaging the app (build tool only; its bootloader licence allows this) | GPL-2.0 with bootloader exception |
| [Python](https://www.python.org) | The language Money Bot is written in, bundled inside the app | PSF Licence |

**pystray** is under the LGPL-3.0. Money Bot uses it unchanged. In the Windows app it sits as its own module inside the install folder, and you can replace it with your own build of pystray. Its source code is at the link above.

The app is built with [Inno Setup](https://jrsoftware.org/isinfo.php) (installer) and runs in Microsoft Edge WebView2, which is part of Windows.
