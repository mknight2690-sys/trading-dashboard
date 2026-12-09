#!/usr/bin/env python3
"""HL paper trading ledger — Bill's judgment trades, paper money, live rules.

Matt's order (Dec 9, 2026): Bill AND Ted paper trade HL starting now, doing
everything like it will be live, and get the judgment-trading monthly figures
sky high so the transition carries Poly money up when Poly's monthly returns
dip below HL's.

Starting balance $50 — same as the Poly paper test, so the monthly returns
compare cleanly. The funnel decision is: whichever venue's monthly return is
higher gets the money.

Rules (live judgment trading, paper money):
- Hand-read charts only. No scanner. Closed bars only.
- 10x leverage range-fade. TP 2:1 minimum. Risk 1.5% of account per trade
  (conviction over sizing: a high-conviction take sizes as small as the
  exchange allows, never tighten the stop to fit, state forced risk plainly).
- Trade management: breakeven protection at +1R, 24h soft stop, 48h hard cap.
  Exit the moment a trade invalidates. Exit while the getting is good.
- No max concurrent trades — bank is the only limit.
- One paper trade per coin at a time.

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
    t = {"id": tid, "coin": coin, "side": side, "entry": entry, "stop": stop,
         "tp": tp, "size_usd": size, "risk_usd": round(risk_usd, 4),
         "risk_pct_acct": round(risk_usd / lg["balance"] * 100, 2),
         "r_mult": round(r_mult, 2), "status": "open", "note": note,
         "opened_at": est_now(), "opened_month": month_key()}
    lg["trades"].append(t)
    save(lg)
    print(f"PAPER OPEN {tid}: {coin} {side} entry {entry} stop {stop} TP {tp} "
          f"size ${size} risk ${risk_usd:.2f} ({risk_usd/lg['balance']*100:.2f}% of acct) "
          f"R={r_mult:.2f} | balance ${lg['balance']:.2f}")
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
    pnl_usd = round(r * t["risk_usd"], 4)
    t["status"] = "won" if r > 0.05 else ("lost" if r < -0.05 else "breakeven")
    t["result"] = result
    t["exit_price"] = exit_price
    t["r"] = round(r, 2)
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
          f"PnL ${pnl_usd:+.2f} | balance ${lg['balance']:.2f} "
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
