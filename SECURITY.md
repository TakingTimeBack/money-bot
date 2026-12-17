# Security

Money Bot handles API keys that can place real trades, so security problems matter.

**Please don't report security problems in a public issue.** Instead, use GitHub's **Report a vulnerability** button (Security tab → Advisories), or send a direct message to [@TakingTimeBk](https://x.com/TakingTimeBk) on X asking for a private way to share details.

Things that would count as security problems:
- API keys being written somewhere other than Windows Credential Manager, or shown in logs, on the dashboard or in diagnostics
- a phone or another device being able to change settings, switch to real money, or act without pairing
- the dashboard being reachable from outside your own PC, home network or Tailscale network

**Never post your API keys anywhere**, including in issues or screenshots. If you think a key has leaked, delete it on your platform straight away and make a new one.
