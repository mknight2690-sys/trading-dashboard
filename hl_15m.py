"""HL 15m reversal read — RAW CANDLES ONLY. No signals, no flags.

When a coin sits where a reversal method lives (flat at lows for M1/M5,
stalled at highs for M3/M6), read its closed 15m bars by hand and judge
whether the turn has printed. The turn is defined in judgment_methods.md:
two consecutive closed 15m bars in the reversal direction, the second
closing beyond the first's extreme.

Usage: python3 hl_15m.py COIN [COIN ...]
Output: one sparkline + raw closes per coin (closed 15m bars only).
"""
import sys, time
import requests

URL = "https://api.hyperliquid.xyz/info"
NOW = int(time.time() * 1000)
BLOCKS = " .:-=+*#%@"

def spark(closes):
    if not closes:
        return ""
    lo, hi = min(closes), max(closes)
    if hi == lo:
        return "-" * len(closes)
    return "".join(BLOCKS[int((c - lo) / (hi - lo) * (len(BLOCKS) - 1))] for c in closes)

def read_15m(coin):
    r = requests.post(URL, json={"type": "candleSnapshot",
        "req": {"coin": coin, "interval": "15m",
                "startTime": NOW - 3 * 3600 * 1000, "endTime": NOW}},
        timeout=30)
    r.raise_for_status()
    raw = r.json()
    bars = []
    for d in raw:
        try:
            bars.append([int(d["t"]), float(d["o"]), float(d["h"]),
                         float(d["l"]), float(d["c"]), float(d["v"])])
        except (KeyError, TypeError, ValueError):
            continue
    bars.sort(key=lambda b: b[0])
    bars = [b for b in bars if b[0] + 15 * 60 * 1000 <= NOW]  # closed only
    return bars

def main():
    coins = sys.argv[1:]
    if not coins:
        print("usage: python3 hl_15m.py COIN [COIN ...]")
        sys.exit(1)
    for coin in coins:
        try:
            bars = read_15m(coin)
        except Exception as e:
            print(f"{coin:12s} ERROR {e}")
            continue
        if not bars:
            print(f"{coin:12s} EMPTY (API returned 0 bars)")
            continue
        closes = [b[4] for b in bars]
        last = bars[-1]
        print(f"{coin:12s} {spark(closes)}  n={len(bars)} last={last[4]:<12g} "
              f"o={last[1]:<12g} h={last[2]:<12g} l={last[3]:<12g} "
              f"closes={' '.join(str(c) for c in closes)}")

if __name__ == "__main__":
    main()
