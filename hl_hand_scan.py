"""HL hand-scan evidence — RAW CANDLES ONLY. No signals, no ADX/ATR/breakout
math, no vetoes, no flags. Bill reads every coin's shape by hand and judges.
Fetches 1h candleSnapshot for every HL perp, closed bars only, and writes a
compact evidence file: one sparkline + raw facts per coin. The sparkline IS the
chart in text form. Anything Bill's instinct flags gets a full chart read
before any trade.

Usage: python3 hl_hand_scan.py [outfile]
Output: evidence text file (default hl_hand_scan_<UTC date>_<HHMM>.txt)
"""
import json, sys, time, os, random
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

URL = "https://api.hyperliquid.xyz/info"
NOW = int(time.time() * 1000)
DAYS = 3  # 72h of 1h bars is plenty for a 48-bar read

BLOCKS = " .:-=+*#%@"

def spark(closes):
    if not closes:
        return ""
    lo, hi = min(closes), max(closes)
    if hi == lo:
        return "-" * len(closes)
    out = []
    for c in closes:
        idx = int((c - lo) / (hi - lo) * (len(BLOCKS) - 1))
        out.append(BLOCKS[idx])
    return "".join(out)

def post_with_retry(payload, timeout, attempts=4):
    """POST to the HL info endpoint, retrying 429/5xx with backoff.

    The API rate-limits bursts (429) — a single failed request used to mark
    the whole coin SHORT-DATA. Retrying keeps the evidence file complete
    without changing what is fetched: raw candles only, no signals.
    """
    last = None
    for i in range(attempts):
        try:
            r = requests.post(URL, json=payload, timeout=timeout)
            if r.status_code == 429 or r.status_code >= 500:
                last = Exception(f"HTTP {r.status_code}")
                time.sleep((2 ** i) * 2 + random.uniform(0, 1))
                continue
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            time.sleep((2 ** i) * 2 + random.uniform(0, 1))
    raise last

def fetch(coin):
    r = post_with_retry({"type": "candleSnapshot",
        "req": {"coin": coin, "interval": "1h",
                "startTime": NOW - DAYS * 24 * 3600 * 1000, "endTime": NOW}},
        timeout=120)
    return coin, r.json()

def to_bars(raw):
    bars = []
    for d in raw:
        try:
            bars.append([int(d["t"]), float(d["o"]), float(d["h"]),
                         float(d["l"]), float(d["c"]), float(d["v"])])
        except (KeyError, TypeError, ValueError):
            continue
    bars.sort(key=lambda b: b[0])
    bars = [b for b in bars if b[0] + 3600 * 1000 <= NOW]
    return bars

def main():
    outdir = "/home/hatch/workspace/goals/bobby-capital-hyperliquid-operations/hidden_files"
    ts = time.strftime("%Y-%m-%d_%H%M", time.gmtime(NOW / 1000))
    outfile = sys.argv[1] if len(sys.argv) > 1 else os.path.join(outdir, f"hl_hand_scan_{ts}.txt")
    r = post_with_retry({"type": "meta"}, timeout=60)
    coins = sorted(u["name"] for u in r.json()["universe"])
    print(f"universe: {len(coins)} perps (meta)", flush=True)
    results = {}
    failures = {}   # coin -> last error string (fetch raised after retries)
    empties = set() # coin -> API returned 200 with 0 bars (dead/renamed?)
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch, c): c for c in coins}
        for f in as_completed(futs):
            try:
                c, raw = f.result()
                if isinstance(raw, list) and len(raw) == 0:
                    empties.add(c)
                results[c] = to_bars(raw)
            except Exception as e:
                failures[futs[f]] = str(e)
                print(f"FAIL {futs[f]}: {e}", flush=True)
    # Second-chance pass: transient 429s fail in a burst inside one exhausted
    # rate-limit window, and retries inside that same window stampede it.
    # One 60s pause + serial re-fetch gives the bucket time to refill.
    # EMPTY coins are NOT retried: a 200-with-0-bars answer will not change.
    if failures:
        print(f"second-chance pass: {len(failures)} fetch-failures, "
              f"waiting 60s for the rate-limit window to refill", flush=True)
        time.sleep(60)
        for c in sorted(failures):
            for attempt in range(2):
                try:
                    _, raw = fetch(c)
                    if isinstance(raw, list) and len(raw) == 0:
                        empties.add(c)
                    results[c] = to_bars(raw)
                    del failures[c]
                    break
                except Exception as e:
                    failures[c] = str(e)
                    time.sleep(5)
            time.sleep(0.5)
        print(f"second-chance pass done: {len(failures)} still failing", flush=True)
    lines = []
    lines.append(f"HL HAND SCAN — raw 1h candles, closed bars only — {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(NOW/1000))}")
    lines.append(f"Universe: {len(coins)} perps. Last bar close time: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime((NOW//3600000)*3600))}")
    lines.append("Per coin: 48-bar close sparkline (oldest->newest, . = low, @ = high), last close, 48h high/low, % off 48h high, % off 48h low, 24h chg%, 48h chg%.")
    lines.append("")
    for c in coins:
        bars = results.get(c, [])
        if len(bars) < 48:
            if c in failures:
                reason = f"fetch-fail: {failures[c]}"
            elif c in empties:
                reason = "empty (API returned 0 bars)"
            else:
                reason = "short history"
            lines.append(f"{c:12s} SHORT-DATA n={len(bars)} ({reason})")
            continue
        b48 = bars[-48:]
        closes = [b[4] for b in b48]
        hi48 = max(b[2] for b in b48)
        lo48 = min(b[3] for b in b48)
        last = closes[-1]
        chg24 = (closes[-1] / closes[-24] - 1) * 100 if closes[-24] else 0
        chg48 = (closes[-1] / closes[0] - 1) * 100 if closes[0] else 0
        off_hi = (last / hi48 - 1) * 100
        off_lo = (last / lo48 - 1) * 100
        lines.append(f"{c:12s} {spark(closes)}  last={last:<12g} hi48={hi48:<12g} lo48={lo48:<12g} offHi={off_hi:+6.1f}% offLo={off_lo:+6.1f}% 24h={chg24:+6.1f}% 48h={chg48:+6.1f}%")
    with open(outfile, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"wrote {outfile} ({len(lines)} lines)", flush=True)

if __name__ == "__main__":
    main()
