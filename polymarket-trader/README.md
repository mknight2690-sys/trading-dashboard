> **KnightHand 1.9.2 - current VPS Tickwise logic (INSTALLER-0050 Dec31 2026, auto-synced from VPS): Polymarket 5m/15m/1h up/down, all 7 coins, tau20-120 entry (late20-35, original/honed/gap/mid5/favvol250/opp95/spread07 35-80, early80-120), tenor warm-fetch tau<=240 entry unchanged, pc=pcons(TWAP60), edge=pc-ask-fee, spread<=0.05 (spread07 <=0.07 edge>=0.05), depth>=10 summed best ask, book age<=2s, opp<0.92 (opp95 fav opp<0.95); dirt ask0.05-0.16 pc>=0.50 edge<=0.50 agree>=0.15 stake7.5%; mid ask0.25-<0.60 pc>=0.80 edge>=0.03 mv>=9bp vol60>=50 WEED>=3 stake5%; fav ask0.55-0.95 pc>=0.80 edge>=-0.02 vol60>=1000 WEED>=7 stake2.5%; honedfav ask0.70-0.80 pc>=0.80 edge>=-0.02 stake2.5%; gap ask0.16-0.25 pc>=0.80 mv>=9 vol60>=50 WEED>=3 edge>=0.03 stake5%; late fav pc>=0.90 stake2.5%; mid5 mv>=5 pc>=0.85 edge>=0.05 stake5%; favvol250 fav vol60>=250 WEED>=7 stake2.5%; opp95 fav stake2.5%; spread07 band stakes; early = dirt/mid/fav at tau80-120. WEED=mv_side_bp*(ask/pc). Max2/window distinct coin same side, max2 open same coin+side across tenors, total open stake<=20% equity. Stake max($1 app minimum, band_frac*equity capped cash), fee on top, limit ask+min(0.03,edge/2) walk<=limit; mid/gap cash-out bid>=0.80 tau<=45, others hold. Glide Knight PAPER-SHADOW only (smooth-slide tau20-80 ER>=0.7 reversals<=1 mv_side>=3bp ask0.55-0.93 pc>=ask-0.05 stake5% paper, kill-first30, never live/customer); Q team LIVE PAPER-SHADOW only on VPS (chart+metrics interlap, deterministic proxy scorers genuine LLM 0, modelled ask pc+2c, kill-first30, never live/customer). Installer ships paper-default, live fenced off in this desktop build. KnightHand live copying is LIVE on the VPS for Matt + customer accounts only on verified Tickwise/Maus fills; this installer does not live-copy. HL/Kalshi paper only. Unproven, access not profits, can lose all.**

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
- **All-terms gate (Dec 18 update):** auto candidates fill only if
  `osc >= 0.05` AND `bar_shape != flippy` AND `edge < 0`
  (`gate_prob < ask`) AND coin is not BTC. Manual approvals bypass;
  missing osc/shape/edge fails open. Skips log to `osc_shadow.jsonl`,
  and every pre-fence candidate shadow-books to
  `candidate_shadow.jsonl` (matt_combo, score_tau, score_tau_or_osc,
  all_terms, all_terms_consist) for paper testing in conjunction —
  shadow books never place orders. This was the best all-terms setup
  from a 1,559,727-combo search over 428 joined settled trades
  (backtested ~112 fills/day); forward proof is in progress and it is
  **not a guarantee** of profit.
- Hard-disabled tiers in code: `seven_fav`, `seven_fav_early` (learning
  review can never resurrect them). `bill_bar_fav_early` (main fill
  tier) can go on probation half-stake but is never auto-disabled.
  Score >= 7 candidates are fenced; `bill_bar_mid` fills only at
  tau 110-180 and non-flippy.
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
