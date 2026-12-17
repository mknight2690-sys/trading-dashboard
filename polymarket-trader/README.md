# Polymarket Trader — Bill Bet Hand

Paper-first trader for Polymarket 5-minute crypto Up/Down markets
(BTC, ETH, SOL, XRP, DOGE, BNB, HYPE), plus an optional small live
resting-limit longshot worker.

## What it does

- Scans both sides of all 7 coins roughly every second; persists a
  watch snapshot, candidate feed and heartbeat JSON every few seconds.
- Judges candidates with Tickwise favor bars (shape / fav% / flips /
  velocity), a conservative probability model (pcons), and tiered
  edges: dirt longshots, mid, favorite, early-favorite, late-favorite
  and bar-divergence tiers. Bar-honor vetoes kill trap/fading shapes.
- Risk caps: total open stake <= 25% of equity, per-coin <= 10%,
  same-side per window <= 10%, per-coin-window <= 5%, 30s cooldown,
  opposite-side same-coin-window hedge banned. Multiple righteous
  bets per window allowed; never forced.
- Bank accounting: bank/equity = settled equity = cash + open cost.
  Cash is tracked separately and is never reported as the bank.
- Settlement: decisive Gamma outcome at window close, idempotent
  settled keys (never double-settles), reference-price fallback with
  later Gamma recheck/correction. Flat windows are never guessed.
- Learning loop: every settle updates per-tier / score-band /
  ask-band / bar-shape / coin ROI stats; losing groups are
  half-staked, probation tiers are killed on evidence, candidates
  are ranked by shrunk learned ROI. Same trade count, higher winner
  percentage over time.
- Manual approvals file (`bill_approvals.json`) is honored alongside
  the automation tiers.
- Voice announcements (takes / winner / loser, bank at the end) via
  the host agent module.

## Files

- `bill_bet_hand.py` — the trader (paper book, learning, settlement,
  candidate feed, resting-limit worker launcher).
- `config.example.json` / `.env.example` — placeholder config only.
  Copy, fill in locally, never commit the real values.

## Dependencies (not in this repo)

`bill_bet_hand.py` imports a host module, `seven_llm_agent`, for
market data, quant/bar computation, judging, config loading and
announcements, and `seven_resting_limit` for the live resting-limit
worker. Those modules hold private config/credentials and are kept
out of this public repo, so this file will not run standalone
without them. State files it writes locally: `bill_paper_state.json`,
`bill_paper_trades.jsonl`, `bill_alerts.jsonl`, `bill_watch.json`,
`bill_heartbeat.json`, `bill_learning.json`, `bill_candidates.json`.

## Run

```bash
python bill_bet_hand.py --dry   # dry run
python bill_bet_hand.py         # paper book + armed resting worker
```

## Warning

Experimental trading software. Paper results do not guarantee live
results; live depth, fees and slippage differ. Never commit private
keys, API credentials or wallet secrets to this repo.
