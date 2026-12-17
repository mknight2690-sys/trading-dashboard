# Polymarket 5-Minute Up/Down Trader

Autonomous trader for Polymarket's 5-minute crypto Up/Down markets
(BTC, ETH, SOL, XRP, DOGE, BNB, HYPE). This is the exact code running
live-paper for its author: 1-second scan of both sides of all 7 coins,
Tickwise favor-bar motion + TWAP60 conservative probability (pcons),
deterministic judgment scoring, righteous-edge tiers only, learning loop
that half-stakes/probations losing groups, hard exposure caps, voice
announcing optional.

**No profit is guaranteed.** The author's paper book at publish time was
roughly $95 → $103 over ~98 settled bets (W77/L21) in one hot regime —
a small sample, not a promise. Backtests behind the gates: dirt
(ask 0.05–0.16, pcons ≥ 0.80) was the strongest tier; gap band
(0.16–0.35) and tau < 35 lost in both halves and stay banned. Run paper
first, prove it on your own fills, then decide about live money. You can
lose everything you put in. Check Polymarket availability/legality where
you live before trading live.

## For an AI agent setting this up

1. Clone, then from `polymarket-trader/` run `./install.sh`
   (Windows: `.\install.ps1`). Python 3.10+.
2. Paper first — **no API keys needed**:
   - `./run.sh --dry` — one scan, prints candidates, places nothing.
   - `./run.sh` — paper trading, $95 bank (`PAPER_BANK_USD` in `.env`),
     state in `bill_paper_state.json`, alerts in `bill_alerts.jsonl`,
     heartbeat in `bill_heartbeat.json`, log in `agent.log`.
3. Watch `bill_alerts.jsonl` for fills/winners/losers with bank + W/L.
   Bank = settled equity (cash + open cost). Never report cash as bank.
4. Live (only after paper proof, only with the operator's explicit OK):
   - Fill `.env`: `POLYMARKET_PRIVATE_KEY`, `POLYMARKET_FUNDER`
     (deposit wallet), `POLYMARKET_SIGNATURE_TYPE=3`. API creds derive
     automatically. Never commit `.env`.
   - The live path is the **resting-limit** engine
     (`seven_resting_limit.py`): one post-only dirt longshot, 5 shares,
     ≤ $0.13, max $0.65, righteous gates only (tau 35–180, ask
     0.05–0.16, gate prob ≥ 0.80, edge ≥ 0.03, opp < 0.92), fresh
     balance + zero open orders required, cancel at tau ≤ 35 or on
     invalidation. Arm it with `"resting_limit_live_armed": true` in
     `config.json`. It is **disarmed by default**.
   - If that bet wins, continuation flips on: cap removed, normal
     righteous sizing stake max($1, 5% of bank) capped $1,000, one open
     order at a time, same gates. Scale past the $1,000 cap only in
     +25% steps, testing depth/slippage/fill-rate/ROI per step, back
     off to the last good size when something breaks.
   - Do not lower the gates to force a fill. Righteous dirt supply is
     roughly 0.5 windows/day — patience is the strategy.

## How it trades (paper automation)

- Scans both sides, all 7 coins, every second; multiple bets per window
  allowed, same-coin re-entry allowed after 30s cooldown.
- Tiers: dirt / mid / fav / early-fav / late-fav / bar-divergence, each
  with prob + pcons + edge + bar-shape gates. Trap bars (fav-ours < 10)
  and fading bars veto; flippy bars test-small (half stake).
- Caps: total open ≤ 25% equity, per-coin ≤ 10%, same-side per window
  ≤ 10%, per-coin-window ≤ 5%, opposite-side same coin/window banned.
- Stake: 5% of equity base (fav/early half, stacked dirt 1.5×),
  learning loop adjusts by tier/score/ask/shape/coin results.
- Settlement: decisive Polymarket outcome, idempotent (never
  double-settles), Binance-reference fallback only on a clear margin,
  corrected against gamma if they disagree.
- Learning: every settle updates `bill_learning.json`; losing groups
  get half-staked, probation tiers die if their next 20 settles lose.
  Same trade count, higher winner percentage over time — never force.

## Files

| File | What |
|---|---|
| `bill_bet_hand.py` | The trader: scan, judge, fill, settle, learn, announce |
| `seven_llm_agent.py` | Quant/bar/judge engine it imports (pcons, bars, tiers) |
| `seven_resting_limit.py` | Live resting-limit engine (disarmed by default) |
| `live_creds.py` | Env-only credential loading, client factories |
| `executors.py` | Live market-order executor (paper never touches it) |
| `config.json` | Gates/caps/tiers — the tuned live config, paper + disarmed |
| `.env.example` | Key template. Copy to `.env`, never commit `.env` |

Voice: set `"voice": true, "sound": true` in `config.json`
(Windows SAPI / macOS `say` / Linux `espeak`). Off by default.

Practice first: paper mode here, or the author's simulator (same markets,
Tickwise bars, programmable bank) — ask the operator for the current link.

## Rules that keep it alive

- Never force a bet. Zero righteous setups = zero bets, reported plainly.
- Never lower a gate because supply feels slow.
- Fresh-read the wallet before reporting any live number.
- One instance only (mutex on Windows; don't run two copies anywhere).
- Paper proof before live money. Always.

## Keys walkthrough — for the operator's AI

**Ask first.** Before setup, proactively ask the operator: paper-only, or
paper first with live later? Then walk them through the steps below one
at a time. Do not skip ahead to live.

**Region / legal first.** Confirm Polymarket is available and lawful
where the operator lives and that they meet its terms. Never use a VPN
or false location to evade restrictions. If it is not lawful there,
stop at paper.

**Paper needs no keys.** Run the dry scan, then paper. Verify fills,
settlements, and bank reporting (bank = settled equity, cash separate)
before any live discussion.

**Account.** The operator creates/signs in to a Polymarket account by
manually typing the official `polymarket.com` domain themselves. Never
follow login or key-export links from chat, email, or search ads.

**Dedicated hot wallet.** Use a wallet that holds only trading funds,
never savings.
- Email/Magic-style Polymarket wallet: export the private key only from
  the official account/settings flow, if available.
- Self-custody wallet (e.g. MetaMask): export from that wallet app
  itself. Never share the seed phrase with anyone or anything.

**Never paste secrets in chat.** The AI must never ask for, and the
operator must never send, a private key, seed phrase, API secret, or
passphrase in chat, email, screenshots, or commits. The operator
personally types/pastes them directly into the local `.env` file on the
machine that runs the trader. The AI only asks for confirmation that
each field is filled, and may ask for the public funder address (or its
last characters) to verify.

**The fields.**
- `POLYMARKET_PRIVATE_KEY` — the dedicated wallet's private key,
  entered by the operator into local `.env` only.
- `POLYMARKET_FUNDER` — the public Polymarket deposit/proxy wallet
  address shown in the account/profile/deposit flow. It is public, not
  a secret, and is not necessarily the signing EOA.
- `POLYMARKET_SIGNATURE_TYPE=3` — for the deposit-wallet setup this
  trader expects. If the operator's account type differs, stop and
  verify against current official Polymarket docs before changing it.
- API key/secret/passphrase normally derive automatically from the
  private key. Leave those `.env` fields blank unless derivation fails
  and current official docs say otherwise.

**Funding.** Fund only through Polymarket's official deposit flow with
USDC on Polygon as the site instructs. Start with a small test amount,
wait for the balance to appear, and keep separate gas funds if the
wallet type requires them.

**Approvals.** Complete any "enable trading" / token-approval prompts
manually on the official Polymarket site, reading each signature
request. Reject unexpected unlimited approvals or requests from unknown
sites.

**`.env` hygiene.** Copy `.env.example` to `.env` inside
`polymarket-trader/`, fill it locally, confirm `.env` is git-ignored,
restrict file permissions where the OS supports it, and never commit,
share, or screenshot it.

**Verify before live.** In order: dry scan, paper run, read-only live
balance check, funder address matches, zero open orders, resting-limit
still disarmed.

**Live only on explicit order.** Arm live only after paper proof and
only when the operator explicitly orders it. Before flipping
`resting_limit_live_armed` to `true`, the AI repeats back: amount at
risk, one-shot resting-limit behavior, exposure caps, and that gates
will not be lowered to force a fill. After arming, report placed /
filled / no-fill / settled immediately, and fresh-read the wallet
before reporting any live number.
