# KnightHand — Polymarket Paper + Live

KnightHand is the Bill & Ted Electron desktop app for the Polymarket
5-minute up/down trader in [`../polymarket-trader/`](../polymarket-trader/).
It is **Polymarket only**: two tabs, **Polymarket Paper** and
**Polymarket Live**, and Live has all the fixings of Paper.

## Features

- Live streaming Tickwise bars for all 7 coins (BTC, ETH, SOL, XRP, DOGE,
  BNB, HYPE) via Polymarket Gamma + renderer CLOB WebSocket, updated in
  place (no flashing), with a measured render/feed latency badge.
- Bank (settled equity), cash, W/L, win rate, fills, scans, bank chart,
  window countdown, heartbeat age.
- Open positions, fills & settlements feed (including settlement
  corrections), learning loop (disabled tiers, probation, half-stakes,
  per-tier ROI), resting-limit panel.
- Live tab parity: same bars, bank chart, W/L, open order, feed, learning,
  resting panel and controls, fed by live resting-limit events. Live is
  **disarmed by default**; see the trader README for arming safely.
- Controls: pause/resume new fills, voice announcing toggle, start at
  logon, open trader folder. Tray icon with bank/W-L/open/pause; closing
  the window minimizes to tray (the trader keeps running).
- Embedded code-stream drawer (trader log, one window, no console).
- Scrollable, responsive layout.

## Run

Requires Node.js (Electron is a dev dependency).

```powershell
cd knighthand
npm install
npm start
```

Windows helpers: `setup.ps1` (install + desktop shortcut), `launch.bat`,
`launch.vbs` (hidden launch), `trader_hidden.pyw` (hidden trader launch),
`watchdog_hidden.pyw` + `trader_watchdog.py` (restart the trader scheduled
task if its heartbeat goes stale).

## Configuration

KnightHand reads trader state files (`bill_heartbeat.json`,
`bill_watch.json`, `bill_alerts.jsonl`, `bill_learning.json`,
`resting_limit_state.json`, `config.json`, `agent.log`) from the trader
folder, defaulting to `../polymarket-trader`. Override with the
`KNIGHTHAND_TRADER_DIR` environment variable. Pause/voice controls write
`knighthand_pause.json` / `config.json` in that folder — the same files
the trader reads.

Paper first. Live trading can lose real money; nothing here guarantees
profit.
