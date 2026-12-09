# HL Judgment Methods — Testing (Dec 9, 2026)

## Why this exists

Matt, Dec 9 ~16:09 EST: we are missing moves because our analysis is too
critical. The strict bar (deep fade + completed 15m rollover only) took ZERO
trades on Dec 9 while BTC ran +5–9% and runners printed new highs. A missed
move costs more than a small managed loss. We loosen the entry bar, test
methods in paper, tag every trade, and keep what wins.

"Never force — always find" still stands: no trade without a real pattern.
But a real pattern is enough — we do not wait for every filter to agree.

## Risk rules (UNCHANGED — loosening entries does not loosen risk)

- 1.5% risk guideline; conviction over sizing (size as small as the exchange
  allows, never tighten the stop to fit, state forced risk plainly).
- TP 2:1 minimum. Breakeven at +1R. 24h soft stop. 48h hard cap.
- Exit the moment a trade invalidates. Exit while the getting is good.
- Hand judgment only, closed 1h bars only. No scanner.

## The methods (tag every trade M1–M6 in the note)

- **M1 PULLBACK LONG** (existing): runner pulls back to a level, first green
  1h close off the pullback low, LONG. Stop below the pullback low.
- **M2 BREAKOUT LONG** (new): coin breaks a 48h high on a strong 1h close,
  LONG the breakout, stop below the breakout bar. Ride momentum instead of
  waiting for a pullback that never comes.
- **M3 STALL SHORT** (new): runner stalls at highs — two 1h closes failing
  to make a new high, wicks up, SHORT the stall. Stop above the high.
  Looser than waiting for a full rollover.
- **M4 DEEP-FADE SHORT** (existing): deep dump, completed 15m rollover,
  SHORT. The old bar — now one method among six, not the only one.
- **M5 FIRST-GREEN LONG** (new, test small): dumped coin flat at lows prints
  its first strong green 1h close, LONG small. Stop below the low. Highest
  variance — kill fast if it bleeds.
- **M6 LOWER-HIGH SHORT** (new): coin in a downtrend makes a lower high and
  rolls, SHORT the lower high. Stop above it.

## How we test

- Every `open` carries its method tag in the note (e.g. "M3 stall short").
- Review monthly (and at 5 trades/method): win rate and R per method.
- Kill a method under 40% win rate after 10 trades. Double down on what wins.
- New methods may be added when a pattern keeps printing — write it here
  first, then trade it, so the tag and the rule stay matched.
- The ledger is the proof. No method is "proven" until its own trades say so.
