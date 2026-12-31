> **KnightHand 1.9.2 - current VPS Tickwise logic (INSTALLER-0050 Dec31 2026, auto-synced from VPS): Polymarket 5m/15m/1h up/down, all 7 coins, tau20-120 entry (late20-35, original/honed/gap/mid5/favvol250/opp95/spread07 35-80, early80-120), tenor warm-fetch tau<=240 entry unchanged, pc=pcons(TWAP60), edge=pc-ask-fee, spread<=0.05 (spread07 <=0.07 edge>=0.05), depth>=10 summed best ask, book age<=2s, opp<0.92 (opp95 fav opp<0.95); dirt ask0.05-0.16 pc>=0.50 edge<=0.50 agree>=0.15 stake7.5%; mid ask0.25-<0.60 pc>=0.80 edge>=0.03 mv>=9bp vol60>=50 WEED>=3 stake5%; fav ask0.55-0.95 pc>=0.80 edge>=-0.02 vol60>=1000 WEED>=7 stake2.5%; honedfav ask0.70-0.80 pc>=0.80 edge>=-0.02 stake2.5%; gap ask0.16-0.25 pc>=0.80 mv>=9 vol60>=50 WEED>=3 edge>=0.03 stake5%; late fav pc>=0.90 stake2.5%; mid5 mv>=5 pc>=0.85 edge>=0.05 stake5%; favvol250 fav vol60>=250 WEED>=7 stake2.5%; opp95 fav stake2.5%; spread07 band stakes; early = dirt/mid/fav at tau80-120. WEED=mv_side_bp*(ask/pc). Max2/window distinct coin same side, max2 open same coin+side across tenors, total open stake<=20% equity. Stake max($1 app minimum, band_frac*equity capped cash), fee on top, limit ask+min(0.03,edge/2) walk<=limit; mid/gap cash-out bid>=0.80 tau<=45, others hold. Glide Knight PAPER-SHADOW only (smooth-slide tau20-80 ER>=0.7 reversals<=1 mv_side>=3bp ask0.55-0.93 pc>=ask-0.05 stake5% paper, kill-first30, never live/customer); Q team LIVE PAPER-SHADOW only on VPS (chart+metrics interlap, deterministic proxy scorers genuine LLM 0, modelled ask pc+2c, kill-first30, never live/customer). Installer ships paper-default, live fenced off in this desktop build. KnightHand live copying is LIVE on the VPS for Matt + customer accounts only on verified Tickwise/Maus fills; this installer does not live-copy. HL/Kalshi paper only. Unproven, access not profits, can lose all.**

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
