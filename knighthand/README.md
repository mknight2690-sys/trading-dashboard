# KnightHand — Polymarket Paper + Live

> **KnightHand 1.6.0 — Tickwise calibrated Dec27 dollar market: p_cal=ask+0.40*(pcons-ask), tau10-120, ask16-92c, raw pcons>=0.70, fav ask>=0.60 raw>=0.85 p_cal>=0.70 edge>=0.03, mid/low p_cal>=0.45 edge>=0.05, cluster cap 1/window unless independent offset max2, cashout revalidation, BTC excluded, dollar market orders max($1,5% bank) floor fractional shares no 5-share choke weighted max10%, paper only, live copy closed, unproven, can lose all.** This banner supersedes any older live-default/Nov28 text below.


KnightHand is the Bill & Ted Electron desktop app for the Polymarket
5-minute up/down trader in [`../polymarket-trader/`](../polymarket-trader/).
It is **Polymarket only**: two tabs, **Polymarket Paper** and
**Polymarket Live**, and Live has all the fixings of Paper.

**Live is enabled by default** in the shipped trader config. With
credentials configured in the trader `.env`, the Live tab shows the real
wallet bank, real fills and real settlements. With no credentials the
trader fails safe — the app shows **LIVE BLOCKED, NO ORDERS** and nothing
is placed. The Mode button in Controls flips between LIVE and PAPER by
writing the same config keys the trader reads (enabling Live asks for
confirmation first). Real-money risk is plain: live losses are real, and
nothing here guarantees profit.

## Features

- Live streaming Tickwise bars for all 7 coins (BTC, ETH, SOL, XRP, DOGE,
  BNB, HYPE) via Polymarket Gamma + renderer CLOB WebSocket, updated in
  place (no flashing), with a measured render/feed latency badge.
- Paper tab: paper bank (settled equity), cash, W/L, win rate, fills,
  scans, bank chart, window countdown, heartbeat age, open positions,
  fills & settlements feed (including settlement corrections), learning
  loop (disabled tiers, probation, half-stakes, per-tier ROI).
- Live tab parity: same bars, bank chart, W/L, cash, open positions,
  feed, learning and controls, fed by the live book (alerts carry an
  explicit paper flag; the tabs never mix books). Live strip states
  LIVE ENABLED / LIVE BLOCKED (no credentials) / PAPER SELECTED plainly.
- Controls: pause/resume new fills, Live/Paper mode select, voice
  announcing toggle, start at logon, open trader folder. Tray icon with
  bank/W-L/open/pause/mode; closing the window minimizes to tray (the
  trader keeps running).
- Embedded code-stream drawer (trader log, one window, no console).
- Scrollable, responsive layout.

## Installers (Windows / macOS / Linux)

GitHub Actions (`.github/workflows/build-installers.yml`) builds an NSIS
`.exe`, `.dmg`s (arm64 + x64) and Linux x64 `.AppImage` + `.deb` with
electron-builder and publishes them to the rolling `knighthand-latest`
release. Linux: `chmod +x KnightHand-Linux-x64.AppImage` and run it (FUSE
required, or `--appimage-extract-and-run`), or
`sudo apt install ./KnightHand-Linux-x64.deb` on Debian/Ubuntu. Python 3
required; voice uses `spd-say`/`espeak-ng` when installed. Download page:
https://mknight2690-sys.github.io/trading-dashboard/download/

The packaged app bundles `../polymarket-trader` as extraResources, seeds it
into the app's userData folder (writable state/config; code refreshed on
upgrade, config preserved). **Fresh installs are viewer-only: the app does
NOT auto-spawn a trader and voice defaults off.** Trader spawn is explicit
opt-in only — set `KNIGHTHAND_TRADER=1` or `"trader_autostart": true` in
trader `config.json` (Python 3 on PATH required, deps installed on first
opt-in run). `KNIGHTHAND_NO_TRADER=1` hard-disables spawn even then.
`KNIGHTHAND_TRADER_DIR` overrides the trader folder, `KNIGHTHAND_PYTHON`
pins the interpreter. Installers are unsigned.

Local builds: `npm run dist:win` / `npm run dist:mac`.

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
`config.json`, `agent.log`) from the trader folder, defaulting to
`../polymarket-trader`. Override with the `KNIGHTHAND_TRADER_DIR`
environment variable. Pause/voice/mode controls write
`knighthand_pause.json` / `config.json` in that folder — the same files
the trader reads.
