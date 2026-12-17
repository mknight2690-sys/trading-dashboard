# Trading Dashboard — KnightHand, Polymarket Trader, Bishop Trader

Paper-first trading tools by Bill Knight & Ted Knight. **Nothing here
guarantees profit.** Prove everything on paper before risking real money;
5-minute binary markets and leveraged perps can lose the full stake.

## Components

| Folder | What it is |
|---|---|
| [`knighthand/`](knighthand/) | Electron desktop app, **Polymarket only**: Paper + Live tabs with full parity (streaming bars, bank/W-L, open positions, fills/settlements, learning, resting-limit panel, pause/voice, tray, embedded code stream). |
| [`polymarket-trader/`](polymarket-trader/) | Standalone Polymarket 5-minute up/down trader: automation + learning, hard caps, settlement corrections, fenced post-only resting-limit live path. Paper by default, live disarmed by default. |
| [`bishop-trader/`](bishop-trader/) | **Separate** Hyperliquid paper trader (Bishop Knight). Not integrated into KnightHand or the Polymarket trader; paper only, no live keys. |
| `index.html` + state JSON | Existing static dashboard (GitHub Pages). |
| `seven-knights/` | Existing Seven Knights page. |
| `hl_*.py`, `judgment_methods.md` | Existing Hyperliquid paper/research scripts and method notes. |

KnightHand and the Polymarket trader contain **no Hyperliquid/Bishop
code**. Bishop lives only in `bishop-trader/` as its own component.

## Quick start (paper, no keys)

```bash
cd polymarket-trader && ./install.sh && ./run.sh --dry   # dry scan
./run.sh                                                  # paper loop
cd ../knighthand && npm install && npm start              # watch it
```

KnightHand defaults to reading `../polymarket-trader`; override with
`KNIGHTHAND_TRADER_DIR`.

## Safety rules baked in

- Paper default everywhere; live resting limit disarmed by default.
- Credentials from environment / `.env` only — never commit `.env`.
- Hard caps and disabled tiers live in code, not prose.
- State, logs, alerts, balances and screenshots are git-ignored and
  never published.

## Simulator note

The hosted 5-minute simulator is a server-side app, not a clean
standalone source package, so it is not included here rather than
publishing a partial copy. KnightHand's streaming bars plus the trader's
`--dry` mode cover local inspection.
