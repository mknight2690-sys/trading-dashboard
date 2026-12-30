> **KnightHand 1.7.0 — Tickwise app identical (WIN PolyPaperLive) tuned3_fav3_mid3_dirt3_weed_midcash80_20261222: tau35-80, spread<=0.05, depth>=10 shares at best ask, book age<=2s, pc=pcons(TWAP60), edge=pc-ask-fee, opp ask<0.92, gap0.16-0.25 banned; dirt ask0.05-0.16 pc>=0.50 edge<=0.50 agree>=0.15 stake7.5%; mid ask0.25-<0.60 pc>=0.80 edge>=0.03 mv_side>=9bp vol60>=50 WEED>=3 stake5%; fav ask0.55-0.95 pc>=0.80 edge>=-0.02 vol60>=1000 WEED>=7 stake2.5%; WEED=mv_side_bp*(ask/pc), agree=ask/pc; BTC included, all 7 coins; max2/window distinct coin same side; stake max($1 app minimum, band_frac*equity capped by wallet/cash), fee on top; mid cash-out bid>=0.80 tau<=45 full, dirt/fav hold to settle. Paper only by default, live copy closed, unproven, can lose all.**

# Trader doctrine (summary)

- Automation + learning ON; same number of trades, higher winner
  percentage with time. Never force a trade to hit pace.
- Righteous edges only: dirt / mid / fav bands with bar-honor (steady,
  side-aware bar shape), prob/pcons/edge/opp/osc gates binding in code.
- All-terms gate (Dec18): auto fills only if osc>=0.05, bar_shape
  != flippy, edge<0 (gate_prob<ask), coin!=BTC. Manual approvals
  bypass; missing fields fail open; skips -> osc_shadow.jsonl,
  pre-fence candidates shadow-book -> candidate_shadow.jsonl
  (matt_combo/score_tau/score_tau_or_osc/all_terms/
  all_terms_consist, never orders). Best all-terms setup from a
  1,559,727-combo search over 428 joined settled trades
  (backtested ~112 fills/day); forward proof in progress, not a
  guarantee. Score>=7 fenced; bill_bar_mid tau110-180 non-flippy.
- Hard-disabled: `seven_fav`, `seven_fav_early`.
  `bill_bar_fav_early` never auto-disabled (probation at most).
- Caps bind always: total open 25%, per-coin 10%, same-side/window 5%,
  per-coin-window 5%, re-entries per coin/side/window <= 2, 30s
  cooldown, no opposite-side hedge in the same coin/window.
- Bank = settled equity (cash + open cost). Settlement corrections
  recheck fallback settles against the final resolution.
- Learning: every settle updates tier/score/ask/shape/coin stats;
  losing groups half-staked, probation tiers die on non-positive ROI.
- **Live is enabled by default** (`live_enabled: true, paper: false`):
  real FOK orders, real money, stake max($1, 5% live bank) capped by
  `live_stake_cap_usd`. Credentials env/.env only; with none present the
  trader fails safe and places no orders, never faking live fills as
  paper. Paper mode (`live_enabled: false, paper: true`) runs the same
  book with no keys. No profit is guaranteed.
