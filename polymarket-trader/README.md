# Polymarket Trader — Bill Knight bet hand (Live + Paper)

Standalone Polymarket 5-minute up/down trader. **Live is ENABLED by
default** (`config.json`: `"live_enabled": true, "paper": false`): with
credentials configured it places **real FOK market orders with real
money**, sized from the live wallet bank under hard caps. This component
is Polymarket only; it has no other-venue code or dependencies.

**Fail-safe floor:** credentials come from environment / `.env` only,
never from repo files. With no credentials present the trader scans and
reports `LIVE BLOCKED` but places **no orders** — and it never fakes a
live fill as paper. Paper mode is one config flip away and works exactly
as before.

## What's here

- `bill_bet_hand.py` — the trader: ~1s scan of all 7 coins both sides,
  automation + learning (tier/score/ask/shape/coin stats, probation,
  half-stakes for losing groups), settlement with corrections, heartbeat /
  watch / alerts state files KnightHand reads, pause-file support,
  loop watchdog. Live fills execute through `executors.py` and are
  recorded only on venue-confirmed `ok` + `order_id`; anything else is a
  logged no-fill.
- `seven_llm_agent.py` — shared quant/bar/judge engine the hand imports
  (Tickwise bar motion, pcons, judgment scoring, paper fills, live
  executor paths for the legacy agent loop).
- `executors.py`, `live_creds.py` — live order execution and env-only
  credential loading.
- `config.example.json` / `config.json` — mode, gates and caps.
  `install.*`, `run.*` helpers; `.env.example` for live credentials.

## Mode and safety (read before running)

- **Default: live enabled.** `"live_enabled": true, "paper": false`.
  Real-money risk is plain: 5-minute binary markets can lose the full
  stake per trade, and nothing here guarantees profit.
- **No credentials = no orders.** Without `POLYMARKET_PRIVATE_KEY` (and
  funder) in env/`.env`, every live path fails safe: scan/report only.
- **Paper mode:** set `"live_enabled": false, "paper": true` (or tap the
  Mode button in KnightHand). Paper needs no keys, places no orders, and
  runs the identical gates/caps/learning on a paper bank
  (`paper_bank_usd`, default $95).
- Hard-disabled tiers in code: `seven_fav`, `seven_fav_early` (learning
  review can never resurrect them).
- Caps bind in both modes: total open <= 25% equity, per-coin <= 10%,
  same-side/window <= 5%, per-coin-window <= 5%, same coin/side/window
  re-entries <= 2, 30s cooldown, opposite-side same-coin/window hedge
  banned. Live stake: max($1, 5% of live bank) x learning/verdict
  multipliers, capped by `live_stake_cap_usd` (default $1,000).
- Live bank is always a fresh wallet read, never an internal ledger
  guess. Winning shares redeem through Polymarket — enable auto-redeem
  in your account settings so proceeds return to the balance the trader
  sizes from.

## Run

```bash
./install.sh        # or install.ps1 on Windows
./run.sh --dry      # one dry scan; places NO orders in either mode
./run.sh            # trading loop (LIVE by default if credentials set)
```

`--dry` prints the mode, whether live is blocked (and why), and
`orders_attempted: 0`. State files (`bill_paper_state.json`,
`bill_live_state.json`, `bill_alerts.jsonl`, `bill_heartbeat.json`,
`bill_watch.json`, `bill_learning.json`, `agent.log`) are written beside
the code and are git-ignored. Point KnightHand at this folder to watch
Paper and Live books side by side.

## Going live checklist

1. Understand every cap above. Start with money you can afford to lose.
2. Copy `.env.example` to `.env`, fill in your own Polymarket
   credentials. Never commit `.env`.
3. Run `./run.sh --dry` and confirm `mode: LIVE`, `live_blocked: null`.
4. Run `./run.sh`. Pause any time from KnightHand or
   `knighthand_pause.json`; flip to paper with the Mode button/config.

## Agent notes

See `AGENT.md` for the operating doctrine summary.
