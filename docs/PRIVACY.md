# Money Bot: privacy

**Short version:** Money Bot has no account and no tracking, collects nothing about you, and keeps everything on your own PC.

## What stays on your PC
- Settings, trade journal, logs and price history are kept in `%APPDATA%\MoneyBot`.
- API keys are kept in Windows Credential Manager (or an encrypted file tied to your Windows account if Credential Manager isn't available). They're never written to a plain text file and never sent anywhere except to the platform they belong to.

## Who Money Bot talks to (only what you switch on)
| Where | Why | What is sent |
|---|---|---|
| Your trading platform (eToro, Alpaca or Interactive Brokers) | Prices, your account, placing and closing trades | Your API key for that platform, and the orders |
| Yahoo Finance headline feeds; Alpaca news (if Alpaca is on) | News radar | The share tickers being watched |
| Nasdaq's public earnings calendar | Earnings-day rule | Today's date |
| Anthropic (only if you add your own key) | AI reading of headlines | The headlines, and your Anthropic key |
| Your own devices over your own Tailscale network | Viewing on your phone or tablet | Dashboard data, directly between your devices |

Money Bot's makers receive **nothing**: no analytics, no crash reports, no usage data. If you ask for help, the **Copy diagnostics** report is only shared if you paste it into a message yourself; it never contains keys or your pairing code.

## Removing your data
- Uninstalling keeps `%APPDATA%\MoneyBot`, so a reinstall remembers your settings. Delete that folder to remove everything.
- Remove saved keys in **Settings** (clear the field and save), or in Windows **Credential Manager** (entries named MoneyBot).
