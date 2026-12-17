# The daily brief (optional, advanced)

Money Bot can read one small file each weekday, `daily_brief.json`, written before the US market opens (14:30 UK time). It's a way to give the bot a considered "read of the morning", for example from a scheduled AI assistant that has looked at the news.

It's **off** at first. Switch it on in **⚙ Settings → Loss-cutting → Daily brief file**.

## What it can and can't do

It **can**:
- mark shares to **avoid today**: no *new* trades in them for the rest of the day (earnings, a takeover, a court ruling…)
- list **market events** (such as US inflation figures at 13:30 UK): no *new* trades from a little before to a little after each one
- add a view of each share to the **News radar**, which moves its confidence score by at most 8 points, the same as any headline

It **can't**:
- open or close trades
- change your settings or your stance
- make anything trade that the normal rules wouldn't

A brief for a different day is ignored. A broken file is ignored too, with a warning on the dashboard.

## Where to put it

Either location works:
- your Money Bot data folder: `%APPDATA%\MoneyBot\daily_brief.json` (paste `%APPDATA%\MoneyBot` into File Explorer's address bar)
- the folder Money Bot is installed in, or the folder above it

## The file

```json
{
  "version": 1,
  "date": "2026-12-18",
  "written_at": "2026-12-18T12:47:00Z",
  "market": {
    "summary": "Futures flat ahead of US inflation figures.",
    "mood": -0.2,
    "events": [
      {"time_uk": "13:30", "name": "US inflation (CPI)", "avoid_min_before": 15, "avoid_min_after": 30}
    ]
  },
  "shares": {
    "NVDA": {"sentiment": 0.3, "catalyst": "analyst", "high_risk": false,
             "avoid_today": false, "takeaway": "Upgrade from a large bank.",
             "sources": ["https://example.com/article"]},
    "NFLX": {"sentiment": -0.4, "catalyst": "earnings", "high_risk": true,
             "avoid_today": true, "takeaway": "Reports results after the close.",
             "sources": []}
  }
}
```

| Field | Meaning |
|---|---|
| `date` | The US trading day it's for (YYYY-MM-DD). |
| `written_at` | When it was written, in UTC. |
| `market.mood` | -1 (very gloomy) to +1 (very upbeat). |
| `market.events` | Announcements to sit out, in UK time. |
| `sentiment` | -1 to +1 for that share. |
| `catalyst` | One of: earnings, guidance, analyst, legal, deal, product, macro, management, general. |
| `avoid_today` | `true` means no new trades in it today. |
| `takeaway` | One short sentence, shown on the dashboard. |
| `sources` | Links you can check. |

Only include shares that are on Money Bot's watchlist; others are ignored.

## Writing it with a scheduled AI assistant

Any assistant that can search the web, run on a schedule and save a file on your PC will do. Schedule it for weekdays around 12:45 UK time, with a prompt along these lines:

> Read this morning's news for these shares: (paste your watchlist). Then write `%APPDATA%\MoneyBot\daily_brief.json` in exactly the format in Money Bot's docs/DAILY_BRIEF.md, for today's US trading day. Be cautious: set `avoid_today` only for a specific, dated reason (results today, a ruling, a takeover vote). List any US economic announcements due today in `market.events`. Include a source link for every claim. If you're unsure about a share, leave it out. Don't give investment advice in the text: describe what's happening, not what to do.

Check the first few briefs yourself before trusting them, and remember that the news is already in the price by the time anyone reads it.
