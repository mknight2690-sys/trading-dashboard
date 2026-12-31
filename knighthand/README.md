> **KnightHand 1.9.2 - current VPS Tickwise logic (INSTALLER-0050 Dec31 2026, auto-synced from VPS): Polymarket 5m/15m/1h up/down, all 7 coins, tau20-120 entry (late20-35, original/honed/gap/mid5/favvol250/opp95/spread07 35-80, early80-120), tenor warm-fetch tau<=240 entry unchanged, pc=pcons(TWAP60), edge=pc-ask-fee, spread<=0.05 (spread07 <=0.07 edge>=0.05), depth>=10 summed best ask, book age<=2s, opp<0.92 (opp95 fav opp<0.95); dirt ask0.05-0.16 pc>=0.50 edge<=0.50 agree>=0.15 stake7.5%; mid ask0.25-<0.60 pc>=0.80 edge>=0.03 mv>=9bp vol60>=50 WEED>=3 stake5%; fav ask0.55-0.95 pc>=0.80 edge>=-0.02 vol60>=1000 WEED>=7 stake2.5%; honedfav ask0.70-0.80 pc>=0.80 edge>=-0.02 stake2.5%; gap ask0.16-0.25 pc>=0.80 mv>=9 vol60>=50 WEED>=3 edge>=0.03 stake5%; late fav pc>=0.90 stake2.5%; mid5 mv>=5 pc>=0.85 edge>=0.05 stake5%; favvol250 fav vol60>=250 WEED>=7 stake2.5%; opp95 fav stake2.5%; spread07 band stakes; early = dirt/mid/fav at tau80-120. WEED=mv_side_bp*(ask/pc). Max2/window distinct coin same side, max2 open same coin+side across tenors, total open stake<=20% equity. Stake max($1 app minimum, band_frac*equity capped cash), fee on top, limit ask+min(0.03,edge/2) walk<=limit; mid/gap cash-out bid>=0.80 tau<=45, others hold. Glide Knight PAPER-SHADOW only (smooth-slide tau20-80 ER>=0.7 reversals<=1 mv_side>=3bp ask0.55-0.93 pc>=ask-0.05 stake5% paper, kill-first30, never live/customer); Q team LIVE PAPER-SHADOW only on VPS (chart+metrics interlap, deterministic proxy scorers genuine LLM 0, modelled ask pc+2c, kill-first30, never live/customer). Installer ships paper-default, live fenced off in this desktop build. KnightHand live copying is LIVE on the VPS for Matt + customer accounts only on verified Tickwise/Maus fills; this installer does not live-copy. HL/Kalshi paper only. Unproven, access not profits, can lose all.**

# KnightHand — Polymarket Paper + Live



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
