# Bishop Trader — Hyperliquid paper (separate component)

Bishop Knight is a **separate** Hyperliquid paper trader. It is not part
of KnightHand or the Polymarket trader, and neither of those depends on
it. **Paper only: no live keys, no live orders, ever, in this code.**

## How it works

- Every 15 minutes it fetches closed candles (15m/1h/4h/1d) for the HL
  universe from the public info API and surfaces finalists.
- An LLM judge reads each finalist chart by hand (structure, range
  position, EMA9/21, higher-highs/lower-lows, volume), tallies long and
  short confluences, and decides alignment, method, invalidation.
  No scanner decides; PASS is honorable.
- Code gates bind: alignment >= 3 full risk (1.5%), alignment 2 only
  M3/M5/M6 capped 0.75%, natural target must reach 2R, chase <= 0.25R,
  fees counted, Rule 1 invalidation exit, Rule 2 winner protection
  (BE +1R, lock +1R at +1.25R, step-trail past +1.75R), 24h soft /
  48h hard caps. See `DOCTRINE_BISHOP.md`.
- Every take gets a violet BISHOP KNIGHT chart (`bishop_chart.py`,
  needs Python + Pillow). Learning and coach lessons are fed into every
  judgment; see `coach_lessons.example.md` (copy to
  `bishop_trader/coach_lessons.md` to use).
- Pace goal: beat and sustain >20%/month on paper before any real-money
  discussion. That pace is a target, not a proven result, and nothing
  here guarantees profit.

## Run

Requires Node.js 18+ (global fetch) and an OpenAI-compatible LLM
endpoint you provide (a local model router works well).

```bash
cp .env.example .env   # set BISHOP_LLM_BASE_URL / KEY / MODEL
node bishop_trader.js
```

State, trades, alerts, heartbeat, learning and charts are written under
`bishop_trader/` and are git-ignored. Default paper bank $50
(`BISHOP_PAPER_BANK_USD`). Voice announcements use Windows speech
synthesis when available and fail soft elsewhere.
