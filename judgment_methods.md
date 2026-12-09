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
- Hand judgment only, closed bars only — 1h for structure, 15m for the
  reversal turn (see Reversal read below). No scanner.

## The methods (tag every trade M1–M6 in the note)

- **M1 PULLBACK LONG** (existing): runner pulls back to a level, first green
  1h close off the pullback low, LONG. Stop below the pullback low. Or take
  the 15m turn (see Reversal read) when the pullback low is in.
- **M2 BREAKOUT LONG** (new): coin breaks a 48h high on a strong 1h close,
  LONG the breakout, stop below the breakout bar. Ride momentum instead of
  waiting for a pullback that never comes.
- **M3 STALL SHORT** (new): runner stalls at highs — two 1h closes failing
  to make a new high, wicks up, SHORT the stall. Stop above the high.
  Looser than waiting for a full rollover. Or take the 15m turn down
  (see Reversal read) when the stall is in.
- **M4 DEEP-FADE SHORT** (existing): deep dump, completed 15m rollover,
  SHORT. The old bar — now one method among six, not the only one.
- **M5 FIRST-GREEN LONG** (new, test small): dumped coin flat at lows prints
  its first strong green 1h close, LONG small. Stop below the low. Highest
  variance — kill fast if it bleeds. Or take the 15m turn (see Reversal
  read) — this is the reversal method, and the 15m turn is how it gets
  taken before the move is half over.
- **M6 LOWER-HIGH SHORT** (new): coin in a downtrend makes a lower high and
  rolls, SHORT the lower high. Stop above it. Or take the 15m turn down
  (see Reversal read).

## Reversal read (15m) — added Dec 9 ~18:00 EST, Matt: judgment must
## detect and capitalize on reversals

The 1h-only bar is too slow for reversals. APE proved it today: we took
the M2 breakout on the 1h close at 16:41 and the reversal came within one
bar — out invalid at 17:11 for -0.68R. The turn happens on 15m bars while
the 1h bar is still forming. From now on, when a coin sits where a
reversal method lives — flat at lows (M1/M5 territory) or stalled at
highs (M3/M6 territory) — read its 15m closed bars with hl_15m.py:

- LONG turn: two consecutive green 15m closes off the low, the second
  closing above the first's high. Take on the second close. Stop below
  the low. Tag the method (M1 or M5) with "15m" in the note.
- SHORT turn: two consecutive red 15m closes off the high, the second
  closing below the first's low. Take on the second close. Stop above
  the high. Tag the method (M3 or M6) with "15m" in the note.
- The 1h bar still governs invalidation: if the next 1h close goes
  against the trade (back below the low / above the high), exit per
  INVALID = EXIT — same as the APE close today. The 15m turn gets us in
  early; the 1h close keeps us honest.
- Flat is not a turn. A coin sitting flat at lows with no two green 15m
  closes is still a falling knife — do not take it. Same at highs: no
  two red closes, no short. The turn must print on closed bars.

## How we test

- Every `open` carries its method tag in the note (e.g. "M3 stall short").
- Review monthly (and at 5 trades/method): win rate and R per method.
- Kill a method under 40% win rate after 10 trades. Double down on what wins.
- New methods may be added when a pattern keeps printing — write it here
  first, then trade it, so the tag and the rule stay matched.
- The ledger is the proof. No method is "proven" until its own trades say so.

## Lessons (live — written down the same day, not from memory)

- **HL-P001 APE M2 LONG, Dec 9: entry 0.04876, out invalid 0.04608,
  -0.68R.** The 1h bar took the breakout at 16:41 and invalidated it at
  17:11. But the 15m bars showed the failure an hour earlier: three
  straight red 15m closes after the breakout bar (0.04743, 0.04640,
  0.04614) before the 1h close printed 0.04608. Lesson: the 15m turn
  read is not just an entry tool — it reads failures early too.
  Candidate to test, NOT adopted yet: a 15m early-exit check on open
  trades (two closes against the position after entry = exit early
  instead of waiting for the 1h invalidation close). It would have saved
  ~0.2R here. One trade is not proof — test it on the ledger before it
  becomes a rule. Do not let it cut winners early on 15m noise.
