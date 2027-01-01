> **KnightHand 1.9.6 - current VPS Clone Knight logic (CLONE-0822/CLONE-FALLBACK-0938 Jan1 2027, auto-synced from VPS): Polymarket 5m up/down entry only (15m/1h warm/display, no entry), all 7 coins, tau35-80, pool ask0.65-0.85, spread<=0.05, depth>=10 at best ask, book age<=2s, opposite book present; NO pc/edge/opp fences inside the pool - Clone raw judgment (Gemini 2.5 Flash primary, approved fallback Gemini 3.5 Flash-Lite only, exact returned model else fail-closed) decides take/pass, max2/window distinct coins same side, max2 open same coin+side, total open stake<=20% settled bank, stake max($1, 2.5% bank capped cash) fee on top, limit ask+min(0.03,max(0,edge)/2) capped 0.97; sparkjudge holds to settle (legacy mid/gap cash-out bid>=0.80 tau<=45 only). This desktop installer ships paper-default with live fenced off and carries no Clone selector/model key, so pool rows classify but no take fires without genuine Clone judgment (fail-closed, never take-all). On the VPS, Clone live copying is ON for eligible Matt+customer only ($1 cap, kill-first10) subject to selector/key availability; other users blocked; this installer does not live-copy. Screened/modelled small-n, not proof; access not profits, can lose all.**

# KnightHand — Tickwise

KnightHand desktop app packaging Tickwise only. **Paper-default, live fenced off in this build.** Nothing here guarantees profit; unproven, can lose all. |
| `index.html` + state JSON | Existing static dashboard (GitHub Pages). |


## Download KnightHand (Windows / macOS / Linux)

Installers are built by GitHub Actions and published to the rolling
[`knighthand-latest` release](https://github.com/mknight2690-sys/trading-dashboard/releases/tag/knighthand-latest):

- **Live mirror (mobile-friendly, read-only):** https://mknight2690-sys.github.io/trading-dashboard/live/ — live bank/W-L/open/fills, Tickwise bars, learning; sanitized state publishes every ~15s to the `live-data` branch.
- **Download page:** https://mknight2690-sys.github.io/trading-dashboard/download/
- Windows: `KnightHand-Windows-x64.exe` · macOS: `KnightHand-macOS-arm64.dmg` (Apple Silicon) / `KnightHand-macOS-x64.dmg` (Intel) · Linux x64: `KnightHand-Linux-x64.AppImage` (`chmod +x` and run) / `KnightHand-Linux-x64.deb` (`sudo apt install ./KnightHand-Linux-x64.deb`)

The app bundles the Polymarket trader and launches it (Python 3 required;
paper-default, live fenced). Installers are unsigned — see the download page for the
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