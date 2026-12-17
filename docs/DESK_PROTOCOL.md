# The desk connection (protocol 1)

A tiny HTTP interface any Taking Time Back dashboard can offer, so one phone app or widget can show several dashboards. Everything runs over your own Tailscale network.

## Pairing
- The dashboard makes a random **pairing code** and keeps it (Money Bot: in config.json).
- On the PC, it shows a QR code containing `http://<tailscale-ip>:<port>/?pair=<code>&desk=<id>&name=<Name>`.
  - **Phone camera:** opens the dashboard in the browser, which stores the code.
  - **A companion app:** reads the address, code, id and name from it.
- Requests send the code in the header `X-Desk-Token: <code>`. Requests from the PC itself (localhost) don't need it.
- **Reset pairing** makes a new code, which unpairs everything.

## Endpoints
| Method | Path | Needs code | Returns |
|---|---|---|---|
| GET | `/api/desk/info` | no | `{"desk","name","protocol":1,"page":"/","theme":{"a","b"}}` |
| GET | `/api/desk/widget` | yes | widget data (below) |
| POST | `/api/desk/action` | yes | body `{"id":"pause"}` → `{"ok":true,"message":"..."}` |

### Widget data
```json
{
  "desk": "moneybot", "title": "Money Bot", "theme": {"a": "#10b981", "b": "#22d3ee"},
  "status": "Trading: US market open", "status_level": "ok|warn|bad|neutral",
  "headline": "$33.39", "headline_sub": "£26.22",
  "line1": "Today -$0.13 (-£0.10)", "line1_level": "ok|bad|neutral",
  "line2": "2 open · 24 won / 26 lost",
  "updated": "2026-12-17T14:31:00Z",
  "actions": [{"id": "pause", "label": "Pause", "style": "warn|primary",
               "confirm": "Pause trading? ..."}]
}
```

A dashboard can put anything into these fields: the widget just shows them. A to-do dashboard could use, for example, `headline` "12 tasks" and `line1` "3 due this week", with an action like `{"id":"refresh"}`.

Unknown actions should answer `{"ok": false, "message": "..."}`. Unpaired requests get HTTP 401.
