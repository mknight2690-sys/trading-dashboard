> **KnightHand 1.9.6 - current VPS Clone Knight logic (CLONE-0822/CLONE-FALLBACK-0938 Jan1 2027, auto-synced from VPS): Polymarket 5m up/down entry only (15m/1h warm/display, no entry), all 7 coins, tau35-80, pool ask0.65-0.85, spread<=0.05, depth>=10 at best ask, book age<=2s, opposite book present; NO pc/edge/opp fences inside the pool - Clone raw judgment (Gemini 2.5 Flash primary, approved fallback Gemini 3.5 Flash-Lite only, exact returned model else fail-closed) decides take/pass, max2/window distinct coins same side, max2 open same coin+side, total open stake<=20% settled bank, stake max($1, 2.5% bank capped cash) fee on top, limit ask+min(0.03,max(0,edge)/2) capped 0.97; sparkjudge holds to settle (legacy mid/gap cash-out bid>=0.80 tau<=45 only). This desktop installer ships paper-default with live fenced off and carries no Clone selector/model key, so pool rows classify but no take fires without genuine Clone judgment (fail-closed, never take-all). On the VPS, Clone live copying is ON for eligible Matt+customer only ($1 cap, kill-first10) subject to selector/key availability; other users blocked; this installer does not live-copy. Screened/modelled small-n, not proof; access not profits, can lose all.**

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
