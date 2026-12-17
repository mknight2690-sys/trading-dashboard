# Polymarket Trader — Bill Knight bet hand (Paper + Live)

Standalone Polymarket 5-minute up/down trader. **Paper by default, live
disarmed by default.** Paper needs no keys and places no orders. This
component is Polymarket only; it has no other-venue code or dependencies.

## What's here

- `bill_bet_hand.py` — the trader: ~1s scan of all 7 coins both sides,
  automation + learning (tier/score/ask/shape/coin stats, probation,
  half-stakes for losing groups), settlement with corrections, heartbeat /
  watch / alerts state files KnightHand reads, pause-file support,
  loop watchdog.
- `seven_llm_agent.py` — shared quant/bar/judge/resting engine the hand
  imports (Tickwise bar motion, pcons, judgment scoring, paper fills).
- `seven_resting_limit.py` — post-only resting-limit live path with hard
  safety fences (below).
- `executors.py`, `live_creds.py` — live order execution and env-only
  credential loading.
- `config.example.json` / `config.json` — gates and caps. `install.*`,
  `run.*` helpers; `.env.example` for live credentials.

## Safety defaults (verify before arming anything)

- `config.json`: `"paper": true`, `"resting_limit_live_armed": false`.
- Hard-disabled tiers in code: `seven_fav`, `seven_fav_early` (learning
  review can never resurrect them).
- Caps: total open <= 25% equity, per-coin <= 10%, same-side/window
  <= 5%, per-coin-window <= 5%, same coin/side/window re-entries <= 2,
  30s cooldown, opposite-side same-coin/window hedge banned.
- Resting limit: post-only, one initial attempt, 5 shares, limit
  <= $0.13, max cost $0.65, righteous gates only (tau 35-180, dirt ask
  0.05-0.16, prob >= 0.80, edge >= 0.03, opp < 0.92), fresh balance +
  zero open orders required, cancel at tau <= 35 or invalidation.
  Continuation sizing after a settled win: stake max($1, 5% bank)
  capped $1,000.
- Credentials come from environment / `.env` only, never from repo files.

## Run (paper)

```bash
./install.sh        # or install.ps1 on Windows
./run.sh --dry      # one dry scan, no fills
./run.sh            # paper trading loop
```

State files (`bill_paper_state.json`, `bill_alerts.jsonl`,
`bill_heartbeat.json`, `bill_watch.json`, `bill_learning.json`,
`resting_limit_state.json`, `agent.log`) are written beside the code and
are git-ignored. Point KnightHand at this folder to watch it live.

## Going live (operator decision, real money at risk)

1. Prove it on paper first. Nothing here guarantees profit; 5-minute
   binary markets can lose the full stake per trade.
2. Copy `.env.example` to `.env`, fill in your own Polymarket credentials.
3. Set `"resting_limit_live_armed": true` only when you intend live
   resting orders. Full live-bank mode is `"paper": false` — understand
   every cap above before flipping it.

## Agent notes

See `AGENT.md` for the operating doctrine summary.
