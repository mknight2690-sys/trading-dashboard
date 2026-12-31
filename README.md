> **KnightHand 1.9.2 - current VPS Tickwise logic (INSTALLER-0050 Dec31 2026, auto-synced from VPS): Polymarket 5m/15m/1h up/down, all 7 coins, tau20-120 entry (late20-35, original/honed/gap/mid5/favvol250/opp95/spread07 35-80, early80-120), tenor warm-fetch tau<=240 entry unchanged, pc=pcons(TWAP60), edge=pc-ask-fee, spread<=0.05 (spread07 <=0.07 edge>=0.05), depth>=10 summed best ask, book age<=2s, opp<0.92 (opp95 fav opp<0.95); dirt ask0.05-0.16 pc>=0.50 edge<=0.50 agree>=0.15 stake7.5%; mid ask0.25-<0.60 pc>=0.80 edge>=0.03 mv>=9bp vol60>=50 WEED>=3 stake5%; fav ask0.55-0.95 pc>=0.80 edge>=-0.02 vol60>=1000 WEED>=7 stake2.5%; honedfav ask0.70-0.80 pc>=0.80 edge>=-0.02 stake2.5%; gap ask0.16-0.25 pc>=0.80 mv>=9 vol60>=50 WEED>=3 edge>=0.03 stake5%; late fav pc>=0.90 stake2.5%; mid5 mv>=5 pc>=0.85 edge>=0.05 stake5%; favvol250 fav vol60>=250 WEED>=7 stake2.5%; opp95 fav stake2.5%; spread07 band stakes; early = dirt/mid/fav at tau80-120. WEED=mv_side_bp*(ask/pc). Max2/window distinct coin same side, max2 open same coin+side across tenors, total open stake<=20% equity. Stake max($1 app minimum, band_frac*equity capped cash), fee on top, limit ask+min(0.03,edge/2) walk<=limit; mid/gap cash-out bid>=0.80 tau<=45, others hold. Glide Knight PAPER-SHADOW only (smooth-slide tau20-80 ER>=0.7 reversals<=1 mv_side>=3bp ask0.55-0.93 pc>=ask-0.05 stake5% paper, kill-first30, never live/customer); Q team LIVE PAPER-SHADOW only on VPS (chart+metrics interlap, deterministic proxy scorers genuine LLM 0, modelled ask pc+2c, kill-first30, never live/customer). Installer ships paper-default, live fenced off in this desktop build. KnightHand live copying is LIVE on the VPS for Matt + customer accounts only on verified Tickwise/Maus fills; this installer does not live-copy. HL/Kalshi paper only. Unproven, access not profits, can lose all.**

# Trading Dashboard — KnightHand, Polymarket Trader, Bishop Trader

Trading tools by Bill Knight & Ted Knight. **The Polymarket trader ships
with live ENABLED by default** — with credentials configured it places
real orders with real money; with none it fails safe and places no
orders. **Nothing here guarantees profit.** 5-minute binary markets and
leveraged perps can lose the full stake; paper mode is one config flip
away (`live_enabled: false, paper: true`).

## Components

| Folder | What it is |
|---|---|
| [`knighthand/`](knighthand/) | Electron desktop app, **Polymarket only**: Paper + Live tabs with full parity (streaming bars, bank/W-L, open positions, fills/settlements, learning, pause/voice/mode controls, tray, embedded code stream). |
| [`polymarket-trader/`](polymarket-trader/) | Standalone Polymarket 5-minute up/down trader: automation + learning, hard caps, settlement corrections, real FOK live execution. **Live enabled by default; no credentials = no orders (fail safe); paper selectable.** |
| [`bishop-trader/`](bishop-trader/) | **Separate** Hyperliquid paper trader (Bishop Knight). Not integrated into KnightHand or the Polymarket trader; paper only, no live keys. |
| `index.html` + state JSON | Existing static dashboard (GitHub Pages). |
| `seven-knights/` | Existing Seven Knights page. |
| `hl_*.py`, `judgment_methods.md` | Existing Hyperliquid paper/research scripts and method notes. |

KnightHand and the Polymarket trader contain **no Hyperliquid/Bishop
code**. Bishop lives only in `bishop-trader/` as its own component.

## Download KnightHand (Windows / macOS / Linux)

Installers are built by GitHub Actions and published to the rolling
[`knighthand-latest` release](https://github.com/mknight2690-sys/trading-dashboard/releases/tag/knighthand-latest):

- **Live mirror (mobile-friendly, read-only):** https://mknight2690-sys.github.io/trading-dashboard/live/ — live bank/W-L/open/fills, Tickwise bars, learning; sanitized state publishes every ~15s to the `live-data` branch.
- **Download page:** https://mknight2690-sys.github.io/trading-dashboard/download/
- Windows: `KnightHand-Windows-x64.exe` · macOS: `KnightHand-macOS-arm64.dmg` (Apple Silicon) / `KnightHand-macOS-x64.dmg` (Intel) · Linux x64: `KnightHand-Linux-x64.AppImage` (`chmod +x` and run) / `KnightHand-Linux-x64.deb` (`sudo apt install ./KnightHand-Linux-x64.deb`)

The app bundles the Polymarket trader and launches it (Python 3 required;
credentials via trader `.env`, live enabled by default, no credentials =
no orders). Installers are unsigned — see the download page for the
SmartScreen/Gatekeeper/Linux steps.

## Quick start

```bash
cd polymarket-trader && ./install.sh && ./run.sh --dry   # dry scan, no orders
./run.sh                                                  # LIVE if .env credentials set
cd ../knighthand && npm install && npm start              # watch Paper + Live
```

For paper only: set `"live_enabled": false, "paper": true` in
`polymarket-trader/config.json` (or use KnightHand's Mode button) before
running. KnightHand defaults to reading `../polymarket-trader`; override
with `KNIGHTHAND_TRADER_DIR`.

## Safety rules baked in

- Live enabled by default, but **credentials from environment / `.env`
  only** — never commit `.env`; with no credentials the trader places no
  orders and never fakes live fills as paper.
- Hard caps and disabled tiers live in code, not prose; live stake capped
  by `live_stake_cap_usd`.
- **All-terms gate (Dec 18 update):** auto fills only when
  `osc >= 0.05`, bar shape is not `flippy`, `edge < 0`
  (`gate_prob < ask`), and the coin is not BTC; manual approvals
  bypass, missing fields fail open, skips/shadow books log to
  `osc_shadow.jsonl` / `candidate_shadow.jsonl`. Best all-terms setup
  from a 1,559,727-combo search over 428 joined settled trades
  (backtested ~112 fills/day); forward proof in progress, not a
  guarantee.
- State, logs, alerts, balances and screenshots are git-ignored and
  never published.

## Simulator note

The hosted 5-minute simulator is a server-side app, not a clean
standalone source package, so it is not included here rather than
publishing a partial copy. KnightHand's streaming bars plus the trader's
`--dry` mode cover local inspection.
