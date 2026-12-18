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
