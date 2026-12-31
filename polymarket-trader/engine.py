#!/workspace/polymarket_paper_venv/bin/python
"""Polymarket 5m crypto Up/Down PAPER trader.  PUBLIC READ-ONLY endpoints only.
NO wallet, NO keys, NO order placement.  Every fill is simulated against the real CLOB book.
Variants are FROZEN (VERSION below).  Changing a variant's rules => new VERSION + fresh ledgers.
"""
import os, sys, json, math, time, random, threading, collections, signal, traceback, hashlib, re
import requests
from websockets.sync.client import connect
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fillmodel as fm
import executors
import feeds
from requests.adapters import HTTPAdapter

VERSION = "v2-2026-11-28"
BASE = os.path.dirname(os.path.abspath(__file__))
BANKROLL = 15.40
ASSETS = {"btc": "BTC-USD", "eth": "ETH-USD", "sol": "SOL-USD", "xrp": "XRP-USD",
          "doge": "DOGE-USD", "bnb": "BNB-USD", "hype": "HYPE-USD"}
DUR = 300
TENORS = (300, 900, 3600)  # INSTALLER-AUTO-1541 5m/15m/1h
TENOR_SLUG = {300: "5m", 900: "15m", 3600: "1h"}
BAND_STAKE = {"dirt":0.075,"mid":0.05,"fav":0.025,"honedfav":0.025,"gap":0.05,"late":0.025,"mid5":0.05,"favvol250":0.025,"opp95":0.025,"early_dirt":0.075,"early_mid":0.05,"early_fav":0.025}
POLL = 3.0                 # seconds between evaluations
LAT_RANGE = (1.0, 2.5)     # simulated order latency (s) -> book is RE-FETCHED after this delay
SLIP_TICKS = 1             # FOK limit = decision ask + 1 tick
GAMMA = "https://gamma-api.polymarket.com/events"
CLOB = "https://clob.polymarket.com"
TO = (4, 8)
S = requests.Session()
S.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=0))
S.mount("http://", HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=0))
S.headers.update({"User-Agent": "pm-paper-live/1.0", "Connection": "keep-alive", "Accept": "application/json"})
now = time.time
TICK = threading.Event()
BOOK = None  # set in main()
def kick(*_a, **_k):
    TICK.set()
def prewarm_http():
    for url in ("https://clob.polymarket.com/time", "https://gamma-api.polymarket.com/markets?limit=1",
                "https://api.exchange.coinbase.com/products/BTC-USD/ticker"):
        try: S.get(url, timeout=4)
        except Exception: pass


def G(url, **p):
    return S.get(url, params=p, timeout=TO).json()

def log(msg):
    with open(f"{BASE}/engine.log", "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")

def Phi(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))

# ------------------------------------------------------------------ spot feed (Coinbase ws, 1 Hz sampler)
class Spot:
    def __init__(s):
        s.last = {}                      # asset -> (bid, ask)
        s.hist = {a: collections.deque(maxlen=3600 * 2) for a in ASSETS}   # (ts, mid) 1Hz
        s.sig_long = {}                  # asset -> per-sqrt-sec log-vol from 1m candles
        s.lock = threading.Lock(); s.ok = 0.0
    def ws_loop(s):
        prod2a = {v: k for k, v in ASSETS.items()}
        while True:
            try:
                with connect("wss://ws-feed.exchange.coinbase.com", open_timeout=10) as ws:
                    ws.send(json.dumps({"type": "subscribe", "product_ids": list(ASSETS.values()), "channels": ["ticker"]}))
                    while True:
                        m = json.loads(ws.recv(timeout=30))
                        if m.get("type") == "ticker" and m.get("best_bid") and m.get("best_ask"):
                            a = prod2a.get(m["product_id"])
                            if a:
                                s.last[a] = (float(m["best_bid"]), float(m["best_ask"])); s.ok = now(); kick()
            except Exception as e:
                log(f"ws error {e!r}; reconnect in 3s"); time.sleep(3)
    def bn_loop(s):
        """Binance bookTicker — usually the fastest crypto spot feed. Merges into the same last[] (whichever tick arrives last wins)."""
        streams = "/".join(f"{sym.replace('-USD', 'USDT').lower()}@bookTicker" for sym in ASSETS.values())
        url = "wss://stream.binance.com:9443/stream?streams=" + streams
        while True:
            try:
                with connect(url, open_timeout=10) as ws:
                    while True:
                        m = json.loads(ws.recv(timeout=30))
                        d = m.get("data") or m
                        if not d.get("s"): continue
                        a = next((k for k, v in ASSETS.items() if v.replace("-USD", "USDT") == d["s"]), None)
                        if a and d.get("b") and d.get("a"):
                            s.last[a] = (float(d["b"]), float(d["a"])); s.ok = now(); kick()
            except Exception as e:
                log(f"binance ws {type(e).__name__}; reconnect in 3s"); time.sleep(3)
    def sampler(s):
        while True:
            t = int(now())
            for a, (b, k) in list(s.last.items()):
                with s.lock:
                    s.hist[a].append((t, (b + k) / 2))
            time.sleep(max(0.05, t + 1 - now()))
    def candles(s):
        while True:
            for a, p in ASSETS.items():
                try:
                    c = S.get(f"https://api.exchange.coinbase.com/products/{p}/candles", params=dict(granularity=60), timeout=TO).json()
                    cl = [x[4] for x in sorted(c, key=lambda x: x[0])][-61:]
                    r = [math.log(cl[i] / cl[i - 1]) for i in range(1, len(cl))]
                    m = sum(r) / len(r); sd = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1))
                    s.sig_long[a] = sd / math.sqrt(60)
                except Exception as e:
                    log(f"candle err {a} {e!r}")
                time.sleep(0.3)
            time.sleep(300)
    def backfill(s, minutes=15):
        """Seed 1Hz hist from Coinbase 1-minute candles so P(up) can evaluate the current window after a restart."""
        end = int(now()); start = end - minutes * 60
        for a, p in ASSETS.items():
            try:
                c = S.get(f"https://api.exchange.coinbase.com/products/{p}/candles",
                          params=dict(granularity=60, start=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start)),
                                      end=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(end))), timeout=TO).json()
                if not isinstance(c, list) or not c: continue
                rows = sorted((int(x[0]), float(x[3]), float(x[4])) for x in c)  # t, open, close
                for i, (t0, op, cl) in enumerate(rows):
                    t1 = rows[i+1][0] if i+1 < len(rows) else t0 + 60
                    span = max(1, t1 - t0)
                    for sec in range(0, span):
                        px = op + (cl - op) * (sec / span)
                        with s.lock:
                            s.hist[a].append((t0 + sec, px))
                if rows:
                    s.last[a] = (rows[-1][2], rows[-1][2]); s.ok = now()
            except Exception as e:
                log(f"backfill {a} {type(e).__name__}")
        with s.lock:
            n = {a: len(s.hist[a]) for a in ASSETS}
        log(f"spot backfill hist={n}")
    def start(s, backfill=True):
        if backfill:
            try: s.backfill()
            except Exception as e: log(f"backfill {type(e).__name__}")
        for f in (s.ws_loop, s.bn_loop, s.sampler, s.candles): threading.Thread(target=f, daemon=True).start()
    def mid(s, a):
        v = s.last.get(a); return (v[0] + v[1]) / 2 if v else None
    def _hist_copy(s, a, last_n=None):
        with s.lock:
            snap = list(s.hist[a])
        return snap[-last_n:] if last_n else snap
    def window(s, a, t0, t1):
        return [p for (t, p) in s._hist_copy(a) if t0 <= t <= t1]
    def at(s, a, t):
        best = None
        for (ts, p) in s._hist_copy(a):
            if ts <= t: best = (ts, p)
            else: break
        return best[1] if best and t - best[0] <= 10 else None
    def sigma(s, a):
        """per-sqrt-second relative vol: blend of own 10s-return realised vol (last 10m) and 60m 1m-candle vol"""
        long_ = s.sig_long.get(a)
        h = [p for (t, p) in s._hist_copy(a, 600)]
        short = None
        if len(h) >= 120:
            r = [math.log(h[i] / h[i - 10]) for i in range(10, len(h), 10)]
            if len(r) >= 8:
                m = sum(r) / len(r); short = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1) / 10)
        if short and long_: return math.sqrt(0.5 * short ** 2 + 0.5 * long_ ** 2)
        return short or long_

SPOT = Spot()

def p_up(a, ws, end, t, ref_kind, mult, basis_bp):
    """P(TWAP60_end >= ref).  Brownian model of the last-60s average."""
    sg = SPOT.sigma(a); S_t = SPOT.mid(a)
    if sg is None or S_t is None: return None
    if ref_kind == "twap":
        w = SPOT.window(a, ws - 60, ws)
        if len(w) < 40: return None
        ref = sum(w) / len(w)
    else:
        ref = SPOT.at(a, ws)
        if ref is None: return None
    tau = end - t; sg *= mult
    if tau > 60:
        M = S_t; var = (sg * S_t) ** 2 * ((tau - 60) + 20.0)
    else:
        known = SPOT.window(a, end - 60, t)
        if len(known) < 2 and tau < 59: return None
        # FIX v2: weight by elapsed FRACTION (60-tau)/60 times mean of observed samples (v1 summed samples/60 -> off-by-one-sample bias of S/60)
        elapsed = min(60.0, max(0.0, 60.0 - tau))
        A = (sum(known) / len(known)) * elapsed / 60.0 if known else 0.0
        M = A + (max(tau, 0) / 60.0) * S_t
        var = (sg * S_t) ** 2 * (max(tau, 0) ** 3) / (3 * 3600.0)
    var += (basis_bp * 1e-4 * S_t) ** 2
    sd = math.sqrt(var)
    return min(0.98, max(0.02, Phi((M - ref) / sd)))

def prob_set(a, ws, end, t):
    """central p_up and conservative [lo, hi] over ref-definition x vol-multiplier x basis uncertainty"""
    c = p_up(a, ws, end, t, "twap", 1.0, 1.0)
    if c is None: return None
    allp = [c]
    for rk in ("twap", "spot"):
        for m in (1.0, 1.3):
            for b in (1.0, 2.5):
                p = p_up(a, ws, end, t, rk, m, b)
                if p is not None: allp.append(p)
    return dict(c=c, lo=min(allp), hi=max(allp))

# ------------------------------------------------------------------ polymarket public data
MK = {}   # (asset, ws) -> market info
def market(a, ws, tenor=300):
    k = (a, ws, tenor)
    if k in MK: return MK[k]
    if k in MK_MISS and now() - MK_MISS[k] < 20: return None
    try:
        r = G(GAMMA, slug=f"{a}-updown-{TENOR_SLUG[tenor]}-{ws}")
        if not r: MK_MISS[k] = now(); return None
        m = r[0]["markets"][0]; tok = json.loads(m["clobTokenIds"]); outs = json.loads(m["outcomes"])
        fs = m.get("feeSchedule") or {}
        MK[k] = dict(asset=a, ws=ws, tenor=tenor, end=ws + tenor, slug=r[0]["slug"], q=m["question"], cid=m["conditionId"],
                     up=tok[outs.index("Up")], down=tok[outs.index("Down")],
                     fee=float(fs.get("rate", 0.05 if a == "btc" else 0.01)),
                     tick=float(m.get("orderPriceMinTickSize", 0.01)), minsz=float(m.get("orderMinSize", 5)))
        return MK[k]
    except Exception as e:
        log(f"gamma err {a} {ws} {e!r}"); MK_MISS[k] = now(); return None
MK_MISS = {}

def books(tokens, max_age=1.0, rest=True):
    """Prefer the CLOB websocket book. Skip REST when every token has a book fresher than max_age (default 1s)."""
    tokens = list(tokens)
    out = {}
    if BOOK is not None:
        out.update(BOOK.get_many(tokens, max_age=max_age))
    missing = [t for t in tokens if t not in out or not (out[t].get("asks"))]
    if not missing or not rest:
        return out
    r = S.post(f"{CLOB}/books", json=[{"token_id": x} for x in missing], timeout=TO)
    for b in r.json():
        asks = sorted([(float(x["price"]), float(x["size"])) for x in b.get("asks", [])])
        bids = sorted([(float(x["price"]), float(x["size"])) for x in b.get("bids", [])], reverse=True)
        rec = dict(asks=asks, bids=bids, ts=now())
        out[b["asset_id"]] = rec
        if BOOK is not None:
            with BOOK.lock:
                BOOK.books[b["asset_id"]] = rec
                BOOK.ok = now()
    return out

fee_usdc = fm.fee_usdc

# ------------------------------------------------------------------ variants (FROZEN)
def spread_ok(bk): return bool(bk["bids"]) and bool(bk["asks"]) and bk["asks"][0][0] - bk["bids"][0][0] <= 0.05 + 1e-9

def edge_net(pside, ask, rate): return pside - ask - rate * ask * (1 - ask)

def v_nov28(ctx):
    """INSTALLER-0050 current VPS Tickwise: all bands, Tickwise only, tau20-120, tenors 5m/15m/1h warm-fetch tau<=240.
    late tau20-35 fav pc>=0.90; original/honed/gap/mid5/favvol250/opp95/spread07 tau35-80;
    early dirt/mid/fav tau80-120. First source wins overlap (original>gap>mid5>favvol250>opp95>spread07>late, honed in its range)."""
    tau = ctx["tau"]
    if not (20 <= tau <= 120): return None
    best = None
    for side in ("Up", "Down"):
        bk = ctx["bk"][side]; opp = ctx["bk"]["Down" if side == "Up" else "Up"]
        if not bk.get("asks") or not bk.get("bids") or not opp.get("asks"): continue
        if bk.get("ts") and now() - bk["ts"] > 2: continue
        ask = bk["asks"][0][0]
        dep = sum(sz for px, sz in bk["asks"] if px <= ask + 1e-9)
        if dep < 10: continue
        spread = ask - bk["bids"][0][0]
        pc = ctx["p"]["lo"] if side == "Up" else 1 - ctx["p"]["hi"]
        e = edge_net(pc, ask, ctx["rate"]); band = None
        opp_ask = opp["asks"][0][0]
        mv_up = ctx.get("mv_up"); mv_side = (mv_up if side == "Up" else -mv_up) if mv_up is not None else None
        vol60 = (ctx.get("vol60") or {}).get(side)
        agree = (ask / pc) if pc > 0 else 0.0
        weed = (mv_side * agree) if mv_side is not None else None
        fav = (0.55 <= ask <= 0.95 and pc >= 0.80 and e >= -0.02 and vol60 is not None and weed is not None and weed >= 7)
        mid = (0.25 <= ask < 0.60 and pc >= 0.80 and mv_side is not None and vol60 is not None and vol60 >= 50 and weed is not None and weed >= 3)
        dirt = (0.05 <= ask <= 0.16 and pc >= 0.50 and e <= 0.50 and agree >= 0.15)
        if spread <= 0.05 + 1e-9 and opp_ask < 0.92:
            if 80 < tau <= 120:
                if fav and vol60 >= 1000: band = "early_fav"
                elif mid and e >= 0.03 and mv_side >= 9: band = "early_mid"
                elif dirt: band = "early_dirt"
            elif 35 <= tau <= 80:
                if fav and vol60 >= 1000: band = "fav"
                elif 0.70 <= ask <= 0.80 and pc >= 0.80 and e >= -0.02: band = "honedfav"
                elif mid and e >= 0.03 and mv_side >= 9: band = "mid"
                elif dirt: band = "dirt"
                elif 0.16 < ask < 0.25 and pc >= 0.80 and e >= 0.03 and mv_side is not None and mv_side >= 9 and vol60 is not None and vol60 >= 50 and weed is not None and weed >= 3: band = "gap"
                elif 0.25 <= ask < 0.60 and pc >= 0.85 and e >= 0.05 and mv_side is not None and mv_side >= 5 and vol60 is not None and vol60 >= 50 and weed is not None and weed >= 3: band = "mid5"
                elif fav and vol60 >= 250: band = "favvol250"
            elif 20 <= tau < 35:
                if 0.55 <= ask <= 0.95 and pc >= 0.90 and e >= -0.02 and vol60 is not None and vol60 >= 1000 and weed is not None and weed >= 7: band = "late"
        if band is None and 35 <= tau <= 80 and spread <= 0.05 + 1e-9 and opp_ask < 0.95 and fav and vol60 >= 1000:
            band = "opp95"
        if band is None and 35 <= tau <= 80 and spread <= 0.07 + 1e-9 and opp_ask < 0.92 and e >= 0.05 and (dirt or (mid and mv_side >= 9) or (fav and vol60 >= 1000)):
            band = "spread07"
            ctx["nov28_stake_frac"] = 0.075 if dirt else 0.05 if mid else 0.025
