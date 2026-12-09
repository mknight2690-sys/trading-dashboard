#!/usr/bin/env python3
"""HL paper trading ledger — Bill's judgment trades, paper money, live rules.

Matt's order (Dec 9, 2026 ~18:14 EST): FUNNEL REINSTATED — Poly paper trading
resumes alongside the HL 50% mission; both engines running. Sole mission
still: Bill AND Ted get to a 50%+ per month pace on HL, proven beyond the
shadow of a doubt and holdable reliably forever, in LESS than a month — then
two weeks holding that pace to make damn sure. Funding (Dec 9 ~18:18 EST):
initial $50 to start the funnel (Poly, by Dec 18), then ZERO more deposits.
The $95 Dec 18 + $95/mo schedule from the cancelled HL-only path is off.

Starting balance $50. Paper money, live rules, everything like it will be
live. The ledger is the proof: monthly return, net of fees and funding.

Rules (live judgment trading, paper money):
- Hand-read charts only. No scanner. Closed bars only.
- 10x leverage. Pullback LONGs on runners + deep-fade SHORTs. TP 2:1 minimum. Risk 1.5% of account per trade
  (conviction over sizing: a high-conviction take sizes as small as the
  exchange allows, never tighten the stop to fit, state forced risk plainly).
- Trade management: breakeven protection at +1R, 24h soft stop, 48h hard cap.
  Exit the moment a trade invalidates. Exit while the getting is good.
- No max concurrent trades — bank is the only limit.
- One paper trade per coin at a time.
- Costs are real: taker fee 0.035% of notional on entry AND exit (market
  orders = taker), and hourly funding from Hyperliquid's actual
  fundingHistory, signed by side (LONG pays when the rate is positive,
  SHORT earns it). PnL is always NET of fees and funding.

Usage:
  hl_paper.py open COIN SIDE ENTRY STOP TP SIZE_USD [note]
      SIDE: LONG or SHORT. SIZE_USD: notional (margin x leverage).
      Risk is computed from entry/stop/size; must be stated.
  hl_paper.py close TRADE_ID RESULT [exit_price]
      RESULT: win | loss | be (breakeven) | invalid (exited on invalidation)
  hl_paper.py status
      Show open trades, balance, W/L, monthly return.
  hl_paper.py monthly
      Show month-by-month returns since start.

Ledger: hl_paper_ledger.json in this directory.
"""
import json, os, sys, time

LEDGER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hl_paper_ledger.json")
START_BAL = 50.0
FEE_TAKER = 0.00035  # Hyperliquid perp taker fee, 0.035% of notional per side
HL_INFO_URL = "https://api.hyperliquid.xyz/info"

def load():
    if os.path.exists(LEDGER):
        with open(LEDGER) as f:
            return json.load(f)
    return {"start_balance": START_BAL, "balance": START_BAL, "trades": [],
            "wins": 0, "losses": 0, "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())}

def save(lg):
    with open(LEDGER, "w") as f:
        json.dump(lg, f, indent=2)

def est_now():
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())

def month_key(ts=None):
    return time.strftime("%Y-%m", time.localtime(ts or time.time()))

def funding_sum(coin, start_ms, end_ms):
    """Sum of hourly funding rates for coin over [start_ms, end_ms).
    Returns (total_rate, n_hours, ok). Uses HL fundingHistory — real rates,
    not an assumption. Positive rate = longs pay shorts."""
    try:
        import requests
    except ImportError:
        return 0.0, 0, False
    payload = {"type": "fundingHistory", "coin": coin,
               "startTime": int(start_ms), "endTime": int(end_ms)}
    attempts = ({}, {"proxies": {"https": "http://hatch-egress-proxy:3130",
                                 "http": "http://hatch-egress-proxy:3130"}})
    for kwargs in attempts:
        try:
            r = requests.post(HL_INFO_URL, json=payload, timeout=15, **kwargs)
            d = r.json()
            return sum(float(x["fundingRate"]) for x in d), len(d), True
        except Exception:
            continue
    return 0.0, 0, False

def cmd_open(args):
    if len(args) < 6:
        print("usage: open COIN SIDE ENTRY STOP TP SIZE_USD [note]")
        return 1
    coin, side = args[0].upper(), args[1].upper()
    entry, stop, tp = float(args[2]), float(args[3]), float(args[4])
    size = float(args[5])
    note = " ".join(args[6:]) if len(args) > 6 else ""
    if side not in ("LONG", "SHORT"):
        print("SIDE must be LONG or SHORT")
        return 1
    lg = load()
    # One open trade per coin.
    for t in lg["trades"]:
        if t.get("status") == "open" and t["coin"] == coin:
            print(f"{coin} already has an open paper trade ({t['id']}). Close it first.")
            return 1
    # Risk: distance entry->stop as % of entry, times size = dollars at risk.
    risk_pct = abs(entry - stop) / entry
    risk_usd = risk_pct * size
    # R multiple: TP distance / stop distance.
    r_mult = abs(tp - entry) / abs(entry - stop) if entry != stop else 0
    tid = f"HL-P{len(lg['trades']) + 1:03d}"
    entry_fee = round(size * FEE_TAKER, 4)
    t = {"id": tid, "coin": coin, "side": side, "entry": entry, "stop": stop,
         "tp": tp, "size_usd": size, "risk_usd": round(risk_usd, 4),
         "risk_pct_acct": round(risk_usd / lg["balance"] * 100, 2),
         "r_mult": round(r_mult, 2), "status": "open", "note": note,
         "entry_fee_usd": entry_fee,
         "opened_at": est_now(), "opened_at_ms": int(time.time() * 1000),
         "opened_month": month_key()}
    lg["trades"].append(t)
    save(lg)
    print(f"PAPER OPEN {tid}: {coin} {side} entry {entry} stop {stop} TP {tp} "
          f"size ${size} risk ${risk_usd:.2f} ({risk_usd/lg['balance']*100:.2f}% of acct) "
          f"R={r_mult:.2f} entry fee ${entry_fee:.2f} | balance ${lg['balance']:.2f}")
    return 0

def cmd_close(args):
    if len(args) < 2:
        print("usage: close TRADE_ID RESULT [exit_price]  RESULT: win|loss|be|invalid")
        return 1
    tid, result = args[0], args[1].lower()
    exit_price = float(args[2]) if len(args) > 2 else None
    lg = load()
    t = next((x for x in lg["trades"] if x["id"] == tid), None)
    if not t:
        print(f"no trade {tid}")
        return 1
    if t["status"] != "open":
        print(f"{tid} already {t['status']}")
        return 1
    # PnL in R: win = +R_mult (capped at TP), loss = -1R, be = 0, invalid = partial.
    # If exit_price given, compute exact R from price move.
    if exit_price is not None:
        move = (exit_price - t["entry"]) / t["entry"]
        if t["side"] == "SHORT":
            move = -move
        stop_dist = abs(t["entry"] - t["stop"]) / t["entry"]
        r = move / stop_dist if stop_dist else 0
    else:
        r = {"win": t["r_mult"], "loss": -1.0, "be": 0.0, "invalid": 0.0}[result]
    # Net PnL: price move minus taker fees both sides plus funding accrued
    # while open (LONG pays when the rate is positive, SHORT earns it).
    price_pnl = round(r * t["risk_usd"], 4)
    entry_fee = t.get("entry_fee_usd", round(t["size_usd"] * FEE_TAKER, 4))
    exit_fee = round(t["size_usd"] * FEE_TAKER, 4)
    opened_ms = t.get("opened_at_ms") or 0
    if opened_ms:
        fsum, fhrs, fok = funding_sum(t["coin"], opened_ms,
                                      int(time.time() * 1000))
    else:
        fsum, fhrs, fok = 0.0, 0, False
    funding_usd = round((fsum if t["side"] == "SHORT" else -fsum)
                        * t["size_usd"], 4)
    pnl_usd = round(price_pnl - entry_fee - exit_fee + funding_usd, 4)
    t["status"] = "won" if r > 0.05 else ("lost" if r < -0.05 else "breakeven")
    t["result"] = result
    t["exit_price"] = exit_price
    t["r"] = round(r, 2)
    t["price_pnl_usd"] = price_pnl
    t["exit_fee_usd"] = exit_fee
    t["funding_usd"] = funding_usd
    t["funding_hours"] = fhrs
    t["funding_note"] = "ok" if fok else "funding fetch failed - set to 0"
    t["pnl_usd"] = pnl_usd
    t["closed_at"] = est_now()
    t["closed_month"] = month_key()
    lg["balance"] = round(lg["balance"] + pnl_usd, 4)
    if t["status"] == "won":
        lg["wins"] += 1
    elif t["status"] == "lost":
        lg["losses"] += 1
    save(lg)
    print(f"PAPER CLOSE {tid}: {t['coin']} {t['side']} {result} R={r:.2f} "
          f"PnL ${pnl_usd:+.2f} (price ${price_pnl:+.2f} "
          f"fees -${entry_fee + exit_fee:.2f} funding ${funding_usd:+.2f} "
          f"over {fhrs}h) | balance ${lg['balance']:.2f} "
          f"W{lg['wins']}/L{lg['losses']}")
    return 0

def monthly_returns(lg):
    """Month -> (start, end, return%). Uses trade close months + open months."""
    months = {}
    bal = lg["start_balance"]
    # Walk trades in order, attributing PnL to close month.
    for t in sorted(lg["trades"], key=lambda x: x.get("closed_at") or x["opened_at"]):
        m = t.get("closed_month") or t.get("opened_month")
        if m not in months:
            months[m] = {"start": bal, "pnl": 0.0}
        if t.get("status") in ("won", "lost", "breakeven") and "pnl_usd" in t:
            months[m]["pnl"] += t["pnl_usd"]
            bal += t["pnl_usd"]
    # Recompute starts sequentially.
    bal = lg["start_balance"]
    for m in sorted(months):
        months[m]["start"] = bal
        bal += months[m]["pnl"]
        months[m]["end"] = bal
        months[m]["ret"] = (months[m]["pnl"] / months[m]["start"] * 100) if months[m]["start"] else 0
    return months

def cmd_status(args):
    lg = load()
    open_trades = [t for t in lg["trades"] if t.get("status") == "open"]
    print(f"HL PAPER — balance ${lg['balance']:.2f} (start ${lg['start_balance']:.2f}) "
          f"W{lg['wins']}/L{lg['losses']} | open: {len(open_trades)}")
    for t in open_trades:
        print(f"  OPEN {t['id']}: {t['coin']} {t['side']} entry {t['entry']} "
              f"stop {t['stop']} TP {t['tp']} size ${t['size_usd']} "
              f"risk ${t['risk_usd']:.2f} R={t['r_mult']} opened {t['opened_at']}")
    months = monthly_returns(lg)
    for m in sorted(months):
        d = months[m]
        print(f"  {m}: ${d['start']:.2f} -> ${d['end']:.2f} "
              f"({d['ret']:+.1f}% / {d['pnl']:+.2f})")
    closed = [t for t in lg["trades"]
              if t.get("status") in ("won", "lost", "breakeven")]
    tot_fees = sum(t.get("entry_fee_usd", 0) + t.get("exit_fee_usd", 0)
                   for t in closed)
    tot_fund = sum(t.get("funding_usd", 0) for t in closed)
    print(f"  FEES: -${tot_fees:.2f} | FUNDING: ${tot_fund:+.2f} (net, closed trades)")
    total_ret = (lg["balance"] / lg["start_balance"] - 1) * 100
    print(f"  TOTAL: {total_ret:+.1f}% since {lg['started']}")
    return 0

def cmd_monthly(args):
    lg = load()
    months = monthly_returns(lg)
    if not months:
        print("no closed trades yet")
        return 0
    for m in sorted(months):
        d = months[m]
        print(f"{m}: start ${d['start']:.2f} end ${d['end']:.2f} "
              f"PnL ${d['pnl']:+.2f} return {d['ret']:+.1f}%")
    return 0

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    cmd = sys.argv[1].lower()
    if cmd == "open":
        sys.exit(cmd_open(sys.argv[2:]))
    if cmd == "close":
        sys.exit(cmd_close(sys.argv[2:]))
    if cmd == "status":
        sys.exit(cmd_status(sys.argv[2:]))
    if cmd == "monthly":
        sys.exit(cmd_monthly(sys.argv[2:]))
    print("unknown command:", cmd)
    sys.exit(1)
