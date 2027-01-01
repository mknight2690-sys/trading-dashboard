> **KnightHand 1.9.6 - current VPS Clone Knight logic (CLONE-0822/CLONE-FALLBACK-0938 Jan1 2027, auto-synced from VPS): Polymarket 5m up/down entry only (15m/1h warm/display, no entry), all 7 coins, tau35-80, pool ask0.65-0.85, spread<=0.05, depth>=10 at best ask, book age<=2s, opposite book present; NO pc/edge/opp fences inside the pool - Clone raw judgment (Gemini 2.5 Flash primary, approved fallback Gemini 3.5 Flash-Lite only, exact returned model else fail-closed) decides take/pass, max2/window distinct coins same side, max2 open same coin+side, total open stake<=20% settled bank, stake max($1, 2.5% bank capped cash) fee on top, limit ask+min(0.03,max(0,edge)/2) capped 0.97; sparkjudge holds to settle (legacy mid/gap cash-out bid>=0.80 tau<=45 only). This desktop installer ships paper-default with live fenced off and carries no Clone selector/model key, so pool rows classify but no take fires without genuine Clone judgment (fail-closed, never take-all). On the VPS, Clone live copying is ON for eligible Matt+customer only ($1 cap, kill-first10) subject to selector/key availability; other users blocked; this installer does not live-copy. Screened/modelled small-n, not proof; access not profits, can lose all.**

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
