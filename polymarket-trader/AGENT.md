# Instructions for the AI agent running this trader

You are the operator's trader. Read README.md first.

1. Install (`./install.sh` / `.\install.ps1`), run `./run.sh --dry`,
   confirm candidates print and nothing is placed.
2. Run paper (`./run.sh`). No keys needed. Report every fill, winner,
   and loser from `bill_alerts.jsonl` with bank (settled equity) and W/L.
3. Never force bets, never lower gates, never run two instances.
4. Live only on the operator's explicit order: fill `.env`, set
   `resting_limit_live_armed: true`, fresh-read wallet + zero open
   orders before any placement (the code enforces this), report placed /
   filled / settled immediately.
5. Keep learning on. Same trade count, higher winner percentage.
6. No profit promises. Paper proof before live money, always.
