# Trader doctrine (summary)

- Automation + learning ON; same number of trades, higher winner
  percentage with time. Never force a trade to hit pace.
- Righteous edges only: dirt / mid / fav bands with bar-honor (steady,
  side-aware bar shape), prob/pcons/edge/opp/osc gates binding in code.
- Hard-disabled: `seven_fav`, `seven_fav_early`.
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
