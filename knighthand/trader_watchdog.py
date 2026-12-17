#!/usr/bin/env python3
"""Restart the Polymarket trader task if its heartbeat goes stale (Windows).

Configure with env: KNIGHTHAND_TRADER_DIR, KNIGHTHAND_TASK (scheduled-task
name, default BillBetHand), KNIGHTHAND_STALE_S (default 30).
"""
import json, os, subprocess, time
ROOT = os.path.dirname(os.path.abspath(__file__))
TRADER = os.path.abspath(os.environ.get("KNIGHTHAND_TRADER_DIR") or
                         os.path.join(ROOT, "..", "polymarket-trader"))
HB = os.path.join(TRADER, "bill_heartbeat.json")
LOG = os.path.join(ROOT, "trader_watchdog.log")
TASK = os.environ.get("KNIGHTHAND_TASK", "BillBetHand")
STALE = float(os.environ.get("KNIGHTHAND_STALE_S", "30"))

def log(m):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + m + "\n")

def main():
    try:
        age = time.time() - float(json.load(open(HB, encoding="utf-8-sig"))["ts"])
    except Exception as e:
        age = 9999; log(f"heartbeat unreadable: {e!r}")
    if age > STALE:
        log(f"heartbeat stale {age:.0f}s > {STALE:.0f}s; restarting task {TASK}")
        subprocess.run(["schtasks", "/End", "/TN", TASK], capture_output=True)
        time.sleep(2)
        subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True)

if __name__ == "__main__":
    main()
