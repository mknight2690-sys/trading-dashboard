#!/usr/bin/env python3
"""Bill Knight bet hand. the operator Dec17 01:22 EST: all bots off, Bill watches
bars and bets himself. Tickwise Nov28 PAPER by default (config live_enabled=false, paper=true); live copy CLOSED: fills are real FOK market orders sized
from the live wallet bank. With no credentials in env/.env the hand fails
safe - it scans and reports LIVE BLOCKED but places NO orders and never
fakes a live fill as paper. Select paper with live_enabled=false +
paper=true; the paper book then runs exactly as before.
Reuses verified quant/bar/judge code from seven_llm_agent by import;
Automation + learning fills only; no other bots. Voice = Bill only.
the operator Dec17 02:20 EST scale-past-cap doctrine: when live bank reaches
$1,000 stake cap, scale stake past cap +25% steps testing depth/
slippage/fill-rate/ROI per step until something breaks, then back off
to last good size. Paper logs would-be depth. Paper sizing unchanged.
the operator Dec17 02:37 EST settle fix: settle at window close (+300, not +330),
poll decisive outcome every scan in parallel per coin-window, idempotent
settled_keys (never re-settle), atomic bank save before new stakes sized,
settle latency logged. Audit epoch2: 31 fills=27 settled+4 open, bank
exactly 95+settled PnL, no double-settle found.
the operator Dec17 02:40 EST settle lag: gamma outcomePrices can stay
non-decisive >2min after close (DOGE/BTC/ETH window 02:35). If not
decisive 15s after close, settle from reference (Binance 5m open->close
margin >=8bp AND close vs gamma priceToBeat same sign >=5bp); else
keep polling q1s and log SETTLE-WAIT reason+outcomePrices each scan.
Fallback settles are rechecked vs gamma final; disagreement corrects
bank/W-L with a settle_correction event. Never expired >60s silent.
the operator Dec17 opposite-side ban: Bill filled SOL Down opposite open SOL Up
same window (hedge both ways locks a loss). Opposite-side fill same coin
same window banned while a position is open; flip only next window.
the operator Dec17 03:34 EST: 'Use scripts so trade numbers don't fall'
(supersedes zero-automation same minute). Script execution KEEPS
same trade numbers; Bill judgment encoded in script: learning-ranked,
probation half-stake, direction/opposite caps. Tightened per learning
evidence: seven_fav killed (n4 ROI-67%), losing groups n>=5 ROI<=-10%
half-staked (sol/xrp/snapping_down/ask.85-.92 join btc/score7+).
the operator Dec17 02:56 EST learning loop: learn as you go, same amount of
trades, higher winner percentage with time. Every settle updates
per-tier/score-band/ask-band/bar-shape/coin stats in bill_learning.json;
hourly evidence-only review ranks best shapes first (caps bind, never
force), half-stakes losing groups, probation tiers die if their next
20 settles ROI<=0. Voice/badge only when adjustments change.
Tickwise calibrated gate Dec27: calibrated pcons p_cal=ask+0.40*(pcons-ask), tau10-120, fav band ask>=0.60 raw pcons>=0.85, cluster cap 1/window unless independent offset max2, cashout revalidation, BTC excluded, dollar market orders max($1,5% bank) floor fractional no 5-share choke weighted max10%, paper only, live copy closed, unproven, can lose all.
"""
import json, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import seven_llm_agent as A
import executors, live_creds
import executors, live_creds

STATE = os.path.join(HERE, "bill_paper_state.json")
TRADES = os.path.join(HERE, "bill_paper_trades.jsonl")
ALERTS = os.path.join(HERE, "bill_alerts.jsonl")
SNAP = os.path.join(HERE, "bill_watch.json")
HB = os.path.join(HERE, "bill_heartbeat.json")
LEARN = os.path.join(HERE, "bill_learning.json")
CAND = os.path.join(HERE, "bill_candidates.json")
APPR = os.path.join(HERE, "bill_approvals.json")
OSC_SHADOW = os.path.join(HERE, "osc_shadow.jsonl")  # Dec18 all-terms skip log (skipped auto candidates)
_OSC_SHADOW_SEEN = {}  # dedupe: (window,coin,side) -> ts, pruned hourly
CAND_SHADOW = os.path.join(HERE, "candidate_shadow.jsonl")  # Dec18 shadow paper books, never orders
_CAND_SHADOW_SEEN = {}  # dedupe: (window,coin,side) -> ts, pruned hourly
PAUSE = os.path.join(HERE, "knighthand_pause.json")  # KnightHand app pause: no new fills, settle/scan continue
LIVE_STATE = os.path.join(HERE, "bill_live_state.json")
LIVE_TRADES = os.path.join(HERE, "bill_live_trades.jsonl")
OWNER = os.path.join(HERE, "knighthand_owner.json")
ZERO_AUTOMATION = False  # the operator Dec17 04:45: previous automation back ON + keep learning; Bill still judges/badges q1m, approvals also honored
AUTO_FILL = True  # the operator Dec17 04:45
DRY = "--dry" in sys.argv
LOCK = threading.Lock()
LOOP_WATCHDOG = {"last": time.time()}  # the operator Dec17 08:30 fills dried up: loop hung 08:31:39, heartbeat frozen >60s until stale-check restart; self-watchdog exits for task RestartOnFailure instead of freezing fills
def _loop_watchdog():
    while True:
        time.sleep(5)
        stall = time.time() - LOOP_WATCHDOG["last"]
        if stall > 40:
            try: log(f"LOOP WATCHDOG stall {stall:.0f}s >40s, exiting for task restart (state saved, resumes, no force)")
            except Exception: pass
            os._exit(3)

def log(m):
    try: A.log("BILL-HAND " + str(m))
    except Exception: print(m, flush=True)

def bill_announce(text):
    t = str(text).replace("Seven Knights reporting", "Bill Knight reporting").replace("Seven Knights", "Bill Knight").replace("Seven", "Bill")
    A.announce(t)


def _p_cal(ask, pcons):
    """Dec27 calibrated pcons: shrink raw pcons 60% toward the ask."""
    return ask + 0.40 * (pcons - ask)

def _all_terms_live_skip(r):
    # Tickwise calibrated Dec27 dollar-market gate (fail-closed):
    # p_cal=ask+0.40*(pcons-ask); tau10-120; ask16-92c; BTC excluded;
    # raw>=0.70; fav ask>=0.60 raw>=0.85 p_cal>=0.70 edge>=0.03;
    # mid/low p_cal>=0.45 edge>=0.05; spread<=0.05. Dollar market
    # orders max($1,5% bank) floor, fractional, no 5-share choke,
    # weighted max10% at sizing. Paper only; live copy closed.
    try:
        coin = str(r.get("coin", "")).lower()
        if coin not in ("eth","sol","xrp","doge","bnb","hype"):
            return (True, "coin_excluded")
        ask = float(r["ask"]); tau = float(r["tau"]); pc = float(r["pcons_side"])
        p_cal = _p_cal(ask, pc)
        r["p_cal"] = round(p_cal, 4); r["pcons_raw"] = pc
        if not (10 <= tau <= 120): return (True, "tau_outside_10_120")
        if not (0.16 <= ask <= 0.92): return (True, "ask_outside_16_92c")
        if pc < 0.70: return (True, "raw_pcons<0.70")
        if ask >= 0.60:
            if pc < 0.85: return (True, "fav_raw_pcons<0.85")
            if p_cal < 0.70: return (True, "fav_p_cal<0.70")
            if p_cal - ask - 0.01 < 0.03: return (True, "fav_edge<0.03")
        else:
            if p_cal < 0.45: return (True, "p_cal<0.45")
            if p_cal - ask - 0.01 < 0.05: return (True, "calibrated_edge<0.05")
        if r.get("spread") is not None and float(r["spread"]) > 0.05:
            return (True, "spread>0.05")
        return (False, "tickwise_calibrated_dec27_pass")
    except Exception:
        return (True, "fail_closed_missing")

def _cluster_skip(st, r):
    """Cluster cap: 1 fill/window; a 2nd only as an independent offset
    (different coin, opposite side to the first fill); never a 3rd.
    Counts open fills plus attempted/settled keys for this window."""
    win = r.get("window")
    fills = [x for x in st.get("open", {}).values() if x.get("window") == win]
    seen = {f"{x.get('coin')}:{x.get('side')}" for x in fills}
    for k in list(st.get("attempted", [])) + list(st.get("settled_keys", [])):
        parts = str(k).split(":")
        if len(parts) >= 3 and parts[0] == str(win):
            seen.add(f"{parts[1]}:{parts[2]}")
    n = max(len(fills), len(seen))
    if n == 0: return (False, "cluster_first")
    if n >= 2: return (True, "cluster_cap_max2")
    first = fills[0] if fills else None
    if first is not None:
        if str(first.get("coin", "")).lower() != str(r.get("coin", "")).lower() \
                and first.get("side") != r.get("side"):
            return (False, "cluster_independent_offset")
        return (True, "cluster_cap_1_per_window")
    # First fill already settled/attempted: identity only in seen set.
    only = next(iter(seen), ":")
    coin0, _, side0 = only.partition(":")
    if coin0.lower() != str(r.get("coin", "")).lower() and side0 != r.get("side"):
        return (False, "cluster_independent_offset")
    return (True, "cluster_cap_1_per_window")

def _cashout_revalidate(pos, bid, tau, fresh_pcons_side):
    """Cashout revalidation: no cashout on stale entry math. Recompute
    p_cal at the fresh bid/pcons; cash out only if calibrated value no
    longer beats the bid by >=3c (edge gone) inside tau10-120. Missing
    fresh data = hold to settle (fail-closed). No auto-cashout path is
    enabled in this build; this guards any future/manual cashout."""
    try:
        bid = float(bid); tau = float(tau); pc = float(fresh_pcons_side)
        if not (10 <= tau <= 120): return (False, "cashout_tau_outside_10_120_hold")
        p_cal = _p_cal(bid, pc)
        if p_cal - bid >= 0.03: return (False, "cashout_edge_survives_hold")
        return (True, "cashout_revalidated_edge_gone")
    except Exception:
        return (False, "cashout_fail_closed_hold")

def _osc_shadow_log(r):
    # Once per coin/side/window; seen-map pruned to last hour.
    try:
        now = time.time()
        for k in [k for k, v in _OSC_SHADOW_SEEN.items() if now - v > 3600]:
            del _OSC_SHADOW_SEEN[k]
        key = (r.get("window"), r.get("coin"), r.get("side"))
        if key in _OSC_SHADOW_SEEN:
            return
        _OSC_SHADOW_SEEN[key] = now
        rec = {"ts": now, "coin": r.get("coin"), "side": r.get("side"),
               "tier": r.get("tier"), "score": r.get("score"),
               "tau": r.get("tau"), "ask": r.get("ask"),
               "osc": r.get("osc"), "window": r.get("window"),
               "bar_shape": r.get("bar_shape"), "edge": r.get("edge"),
               "all_terms_reason": r.get("_all_terms_reason")}
        with open(OSC_SHADOW, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass

def _candidate_shadow_log(r):
    # Dec18 shadow paper books in conjunction with live: the
    # score3-6+tau110-180+SOL/DOGE/ETH combo retained only ~5.4% of
    # live fills (~11.7/day, roi1 +3.8% n9) = starves as a sole live
    # filter, so it shadow/paper-tests instead. Books: matt_combo,
    # score_tau, score_tau_or_osc, all_terms (osc>=0.05, not flippy,
    # edge<0, no BTC), all_terms_consist (osc>=0.10, edge<0,
    # SOL/ETH/XRP). NEVER places orders or affects live
    # decisions/stakes. Hooked on pre-fence auto-candidates (before
    # score>=7 / all-terms / mid fences and before the pause check),
    # so logging continues while paused. Settlement is offline from
    # the window outcome vs this log. Fail-safe: errors swallowed.
    try:
        now = time.time()
        for k in [k for k, v in _CAND_SHADOW_SEEN.items() if now - v > 3600]:
            del _CAND_SHADOW_SEEN[k]
        key = (r.get("window"), r.get("coin"), r.get("side"))
        if key in _CAND_SHADOW_SEEN:
            return
        _CAND_SHADOW_SEEN[key] = now
        score = r.get("score"); tau = r.get("tau"); osc = r.get("osc")
        score_tau = bool(score is not None and tau is not None
                         and 3 <= float(score) <= 6 and 110 <= float(tau) <= 180)
        matt_combo = bool(score_tau and str(r.get("coin", "")).lower() in ("sol", "doge", "eth"))
        osc_sweet = bool(osc is not None and 0.10 <= float(osc) <= 0.30)
        coin_l = str(r.get("coin", "")).lower()
        gate = r.get("gate_prob"); ask = r.get("ask")
        edge = r.get("edge")
        if edge is None and gate is not None and ask is not None:
            edge = round(float(gate) - float(ask), 3)
        all_terms = bool(osc is not None and float(osc) >= 0.05
                         and r.get("bar_shape") != "flippy"
                         and edge is not None and float(edge) < 0
                         and coin_l != "btc")
        all_terms_consist = bool(osc is not None and float(osc) >= 0.10
                                 and edge is not None and float(edge) < 0
                                 and coin_l in ("sol", "eth", "xrp"))
        win = r.get("window")
        rec = {"type": "candidate", "ts": now, "window": win,
               "window_end": (win + 300 if isinstance(win, (int, float)) else None),
               "coin": r.get("coin"), "side": r.get("side"),
               "tier": r.get("tier"), "score": score, "tau": tau,
               "ask": ask, "osc": osc, "bar_shape": r.get("bar_shape"),
               "gate_prob": gate, "edge": edge,
               "verdict": r.get("verdict"), "bar_action": r.get("bar_action"),
               "books": {"matt_combo": matt_combo, "score_tau": score_tau,
                         "score_tau_or_osc": bool(score_tau or osc_sweet),
                         "all_terms": all_terms,
                         "all_terms_consist": all_terms_consist}}
        try:
            if os.path.getsize(CAND_SHADOW) > 20 * 1024 * 1024:
                os.replace(CAND_SHADOW, CAND_SHADOW + ".1")
        except Exception:
            pass
        with open(CAND_SHADOW, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass

def open_cost(st):
    return round(sum(x.get("cost",0) for x in (st.get("open") or {}).values()),4)

def sync_bank(st):
    # the operator Dec17 bank fix: bank/equity = settled equity = cash + open cost.
    # Cash alone is NOT bank. Legacy state: equity field held cash.
    if "cash" not in st:
        st["cash"] = round(st.get("equity",95.0),4)
    st["equity"] = round(st["cash"] + open_cost(st),4)
    st["bank"] = st["equity"]
    return st

def load_state():
    try:
        st = json.load(open(STATE, encoding="utf-8-sig"))
    except Exception:
        _bank = float(os.environ.get("PAPER_BANK_USD") or 95.0)
        st = {"epoch": 1, "bank_start": _bank, "cash": _bank, "equity": _bank, "bank": _bank, "wins": 0, "losses": 0,
              "fills": 0, "open": {}, "attempted": [], "started_ts": time.time()}
        save_state(st)
    # Idempotent settle migration: seed settled_keys from attempted fills
    # no longer open, so a settled bet can never settle twice after restart.
    if "settled_keys" not in st:
        st["settled_keys"] = [k for k in st.get("attempted", []) if k not in (st.get("open") or {})]
    st.setdefault("outcome_cache", {})
    return sync_bank(st)

def save_state(st):
    sync_bank(st)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(st, f, indent=1)
    os.replace(tmp, STATE)

def alert(ev):
    ev = dict(ev); ev.setdefault("ts", time.time()); ev.setdefault("who", "Bill Knight")
    with open(ALERTS, "a", encoding="utf-8") as f: f.write(json.dumps(ev) + "\n")
    log(json.dumps(ev, default=str)[:400])


# --- the operator Dec17 02:56 learning loop -------------------------------------
# Same amount of trades, higher winner %: ranking + stake discipline,
# never forcing, never loosening a righteous gate to chase count.
_LEARN = None
_LEARN_DIMS = ("tier", "score", "ask", "shape", "coin")
_LEARN_W = {"tier": 1.0, "shape": 0.7, "coin": 0.7, "ask": 0.5, "score": 0.5}
# Audit Dec17: seven_fav_early ROI -17.5% at n14 (then -32% n17 after the
# 4-loss run, 4 of last 6 losses from this tier). Hard-disabled in code so
# the hourly learning review can never resurrect it. seven_fav already killed.
HARD_DISABLED_TIERS = ("seven_fav", "seven_fav_early")
# Dec18: bill_bar_fav_early is the main fill tier (119/167 live fills,
# joined ROI positive); learning auto-disabling it starved fills for
# 48min. Probation half-stake at most, never full-disable.
NEVER_DISABLE_TIERS = ("bill_bar_fav_early",)
# Audit Dec17: cap same coin/side/window re-entries at 2 fills. The BNB Up
# triple re-entry in one window turned one wrong read into three losses.
MAX_SAME_COIN_SIDE_WINDOW_FILLS = 1  # one attempt/market; unlimited coins/window cash-limited

def _score_band(s):
    s = s or 0
    return "<0" if s < 0 else "0-2" if s <= 2 else "3-6" if s <= 6 else "7+"

def _ask_band(a):
    a = a or 0
    return ("<.35" if a < .35 else ".35-.60" if a < .60 else ".60-.75"
            if a < .75 else ".75-.85" if a < .85 else ".85-.92" if a <= .92 else ">.92")

def _learn_keys(o):
    return {"tier": str(o.get("tier")), "score": _score_band(o.get("score")),
            "ask": _ask_band(o.get("ask")), "shape": str(o.get("bar_shape")),
            "coin": str(o.get("coin"))}

def _empty_learn():
    return {"version": 1, "updated_ts": 0, "last_review_ts": 0,
            "settled_ids": [], "stats": {d: {} for d in _LEARN_DIMS},
            "tier_recent": {}, "probation": {}, "disabled_tiers": [],
            "adjustments": {}, "reviews": []}

def _learn_apply(L, o, won, pnl, sign=1):
    stake = float(o.get("stake") or 0)
    for dim, key in _learn_keys(o).items():
        s = L["stats"][dim].setdefault(
            key, {"n": 0, "w": 0, "l": 0, "stake": 0.0, "pnl": 0.0})
        s["n"] += sign; s["w" if won else "l"] += sign
        s["stake"] = round(s["stake"] + sign * stake, 4)
        s["pnl"] = round(s["pnl"] + sign * pnl, 4)
    if sign > 0:
        rec = L["tier_recent"].setdefault(str(o.get("tier")), [])
        rec.append([round(pnl, 4), round(stake, 4)])
        L["tier_recent"][str(o.get("tier"))] = rec[-40:]
        w = L["probation"].get(str(o.get("tier")))
        if w is not None:
            w["n"] += 1; w["pnl"] = round(w["pnl"] + pnl, 4)
            w["stake"] = round(w["stake"] + stake, 4)

def _bootstrap_learn(L):
    # Rebuild from epoch trades+settled alerts so evidence starts now,
    # not from zero. Join by bet_id, else coin/side/window in order.
    try:
        trades = [json.loads(x) for x in open(TRADES, encoding="utf-8", errors="ignore") if x.strip()]
        alerts = [json.loads(x) for x in open(ALERTS, encoding="utf-8", errors="ignore") if x.strip()]
    except Exception as e:
        log(f"LEARN bootstrap read err {e!r}"); return L
    by_id = {t.get("bet_id"): i for i, t in enumerate(trades) if t.get("bet_id")}
    used = set()
    for a in alerts:
        if a.get("event") != "settled":
            continue
        idx = by_id.get(a.get("bet_id"))
        if idx is None or idx in used:
            idx = next((i for i, c in enumerate(trades) if i not in used
                        and c.get("coin") == a.get("coin") and c.get("side") == a.get("side")
                        and (a.get("window") is None or c.get("window") == a.get("window"))), None)
        if idx is None:
            continue
        used.add(idx)
        _learn_apply(L, trades[idx], bool(a.get("won")), float(a.get("pnl") or 0))
        if a.get("bet_id"):
            L["settled_ids"].append(a["bet_id"])
    L["bootstrapped_settles"] = len(used)
    log(f"LEARN bootstrap {len(used)} settled epoch trades")
    return L

def load_learning():
    global _LEARN
    if _LEARN is not None:
        return _LEARN
    try:
        _LEARN = json.load(open(LEARN, encoding="utf-8-sig"))
        for k, v in _empty_learn().items():
            _LEARN.setdefault(k, v)
    except Exception:
        _LEARN = _bootstrap_learn(_empty_learn())
        save_learning()
    for _t in HARD_DISABLED_TIERS:
        if _t not in _LEARN["disabled_tiers"]:
            _LEARN["disabled_tiers"].append(_t)
        _LEARN["probation"].pop(_t, None)
    return _LEARN

def save_learning():
    L = load_learning(); L["updated_ts"] = time.time()
    L["settled_ids"] = L["settled_ids"][-1000:]
    tmp = LEARN + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(L, f, indent=1)
    os.replace(tmp, LEARN)

def learn_record(o, won, pnl, bet_id):
    L = load_learning()
    if bet_id and bet_id in L["settled_ids"]:
        return
    _learn_apply(L, o, won, pnl)
    if bet_id:
        L["settled_ids"].append(bet_id)
    save_learning()
    # Forward kill: probation tier dies on next-20 ROI<=0, checked at 20.
    w = L["probation"].get(str(o.get("tier")))
    if w and w["n"] >= 20:
        learn_review(force=True)

def learn_correction(o, was_won, now_won, pnl_old, pnl_new):
    L = load_learning()
    _learn_apply(L, o, was_won, pnl_old, sign=-1)
    _learn_apply(L, o, now_won, pnl_new, sign=1)
    save_learning()

def _roi(s):
    return (s["pnl"] / s["stake"]) if s and s.get("stake") else 0.0

def learn_review(force=False, bank=None):
    # Hourly, evidence-only. Adjustments: disabled tiers (kill rule),
    # probation tiers (trailing-20 ROI<=0 at n>=20, or n>=2 ROI<=-50%:
    # half-stake + forward next-20 kill watch), raised groups (dim key
    # n>=5 ROI<=-10%: half-stake). Ranking does the rest. No gate loosens.
    L = load_learning(); now = time.time()
    if not force and now - L.get("last_review_ts", 0) < 3600:
        return L
    # Never-disable guard: strip main fill tier(s) from disabled and
    # re-arm probation instead (see NEVER_DISABLE_TIERS).
    for _t in NEVER_DISABLE_TIERS:
        if _t in L["disabled_tiers"]:
            L["disabled_tiers"] = [t for t in L["disabled_tiers"] if t != _t]
            L["probation"].setdefault(_t, {"n": 0, "pnl": 0.0, "stake": 0.0,
                                           "since_ts": now,
                                           "reason": "never-disable guard: probation, not disabled"})
    before = json.dumps({"d": L["disabled_tiers"], "p": sorted(L["probation"]),
                         "a": L["adjustments"]}, sort_keys=True)
    for tier, w in list(L["probation"].items()):
        if w["n"] >= 20:
            roi = w["pnl"] / w["stake"] if w["stake"] else 0.0
            if roi <= 0 and tier in NEVER_DISABLE_TIERS:
                # Main fill tier: re-arm probation watch, never disable.
                L["probation"][tier] = {"n": 0, "pnl": 0.0, "stake": 0.0,
                                        "since_ts": now,
                                        "reason": f"never-disable guard: next-20 ROI {roi:+.1%} re-armed probation"}
                log(f"LEARN probation re-arm tier {tier} next-20 ROI {roi:+.1%} n={w['n']} (never-disable)")
                continue
            if roi <= 0 and tier not in L["disabled_tiers"]:
                L["disabled_tiers"].append(tier)
                log(f"LEARN KILL tier {tier} next-20 ROI {roi:+.1%} n={w['n']}")
            del L["probation"][tier]  # survived or killed; re-arm below if still bad
    for tier, s in L["stats"]["tier"].items():
        if tier in L["disabled_tiers"]:
            continue
        if s["n"] >= 4 and _roi(s) <= -0.50 and tier not in NEVER_DISABLE_TIERS:
            L["disabled_tiers"].append(tier); L["probation"].pop(tier, None)
            log(f"LEARN KILL tier {tier} n={s['n']} ROI {_roi(s):+.1%}")
            continue
        if tier in L["probation"]:
            continue
        rec = L["tier_recent"].get(tier, [])[-20:]
        rec_roi = (sum(x[0] for x in rec) / sum(x[1] for x in rec)) if rec and sum(x[1] for x in rec) else 0.0
        if (len(rec) >= 20 and rec_roi <= 0) or (s["n"] >= 2 and _roi(s) <= -0.50):
            L["probation"][tier] = {"n": 0, "pnl": 0.0, "stake": 0.0,
                                    "since_ts": now,
                                    "reason": f"trailing{len(rec)} ROI {rec_roi:+.1%} n={s['n']} ROI {_roi(s):+.1%}"}
    adj = {}
    for dim in _LEARN_DIMS:
        for key, s in L["stats"][dim].items():
            if s["n"] >= 5 and _roi(s) <= -0.10:
                adj[f"{dim}:{key}"] = {"stake_mult": 0.5, "n": s["n"],
                                       "w": s["w"], "l": s["l"], "roi": round(_roi(s), 4)}
    L["adjustments"] = adj
    L["last_review_ts"] = now
    summary = {d: {k: {"n": s["n"], "w": s["w"], "l": s["l"], "roi": round(_roi(s), 4)}
                   for k, s in sorted(L["stats"][d].items())} for d in _LEARN_DIMS}
    L["reviews"] = (L["reviews"] + [{"ts": now, "stats": summary,
                     "probation": {k: v.get("reason") for k, v in L["probation"].items()},
                     "disabled_tiers": list(L["disabled_tiers"]),
                     "adjustments": adj}])[-50:]
    save_learning()
    after = json.dumps({"d": L["disabled_tiers"], "p": sorted(L["probation"]),
                        "a": L["adjustments"]}, sort_keys=True)
    log(f"LEARN review probation={list(L['probation'])} disabled={L['disabled_tiers']} raised={list(adj)}")
    if after != before and not DRY:
        alert({"event": "learning_review", "probation": list(L["probation"]),
               "disabled_tiers": L["disabled_tiers"], "raised": adj,
               "bank": bank})
        bits = []
        if L["disabled_tiers"]:
            bits.append("killed " + ", ".join(L["disabled_tiers"]))
        if L["probation"]:
            bits.append("probation " + ", ".join(sorted(L["probation"])))
        if adj:
            bits.append("half stake " + ", ".join(sorted(adj)))
        bill_announce("Bill Knight learning. " + ("; ".join(bits) or "ranking updated")
                      + (f". Bank {bank:.2f} dollars." if bank else "."))
    return L

def learn_rank(r):
    # Shrunk learned ROI across dims (prior ~$15 stake): best shapes
    # take cap slots first, same fill count, no forcing.
    L = load_learning(); total = 0.0
    for dim, key in _learn_keys(r).items():
        s = L["stats"][dim].get(key)
        if s and s["stake"]:
            total += _LEARN_W[dim] * (s["pnl"] / (s["stake"] + 15.0))
    return round(total, 4)

def learn_mult(r):
    L = load_learning()
    if str(r.get("tier")) in HARD_DISABLED_TIERS:
        return 0.0
    if str(r.get("tier")) in L["disabled_tiers"] and str(r.get("tier")) not in NEVER_DISABLE_TIERS:
        return 0.0
    mult = 1.0
    if str(r.get("tier")) in L["probation"]:
        mult *= 0.5
    for dim, key in _learn_keys(r).items():
        if f"{dim}:{key}" in L["adjustments"]:
            mult *= 0.5
    return max(0.5, mult)  # floor: discipline, not dust
# --- end learning loop ---------------------------------------------------

SETTLE_WAIT_LOG = {}
OPPOSITE_LOG = {}
REENTRY_LOG = {}

def _gamma_detail(coin, window):
    # Gamma resolution detail: decisive via finalPrice vs priceToBeat
    # (market Chainlink reference) or outcomePrices >0.99. Prices/ptb are
    # returned even when non-decisive so wait reasons can log them.
    try:
        r = A.S.get("https://gamma-api.polymarket.com/events",
                    params={"slug": f"{coin}-updown-5m-{window}"}, timeout=3).json()
        mk = r[0]["markets"][0]; meta = r[0].get("eventMetadata") or {}
        prices = [float(x) for x in json.loads(mk.get("outcomePrices") or "[]")]
        ptb = meta.get("priceToBeat"); final = meta.get("finalPrice")
        out = None; source = None
        if final is not None and ptb is not None:
            out = 1 if float(final) >= float(ptb) else 0; source = "gamma_final"
        elif prices and max(prices) > 0.99:
            out = 1 if prices[0] > 0.99 else 0; source = "gamma_outcomePrices"
        return {"out": out, "source": source, "prices": prices,
                "ptb": ptb, "final": final, "closed": mk.get("closed")}
    except Exception as e:
        return {"out": None, "source": None, "prices": None, "ptb": None,
                "final": None, "error": repr(e)[:120]}

def _reference_outcome(coin, window, ptb):
    # Reference fallback: Binance 5m candle open->close (same-venue margin,
    # basis cancels) must be decisive >=8bp AND close vs gamma priceToBeat
    # same sign >=5bp (Chainlink basis at open ran +8..19bp Dec17 02:35,
    # so a flat/small margin can resolve either way -- never guess it).
    try:
        ks = A.klines(coin, "5m", 1, start_ms=int(window) * 1000)
        if not ks or int(ks[0][0]) != int(window) * 1000:
            return None, {"reason": "no reference candle for window"}
        op = float(ks[0][1]); cl = float(ks[0][4])
        margin = (cl / op - 1) * 10000
        vs = None if ptb is None else (cl / float(ptb) - 1) * 10000
        info = {"ref_open": op, "ref_close": cl, "margin_bp": round(margin, 2),
                "vs_ptb_bp": None if vs is None else round(vs, 2)}
        if abs(margin) < 8:
            info["reason"] = f"reference margin {margin:.1f}bp < 8bp decisive"
            return None, info
        if vs is not None and (abs(vs) < 5 or (vs > 0) != (margin > 0)):
            info["reason"] = f"basis disagree margin {margin:.1f}bp vs_ptb {vs:.1f}bp"
            return None, info
        return (1 if margin > 0 else 0), info
    except Exception as e:
        return None, {"reason": f"reference fetch err {e!r}"[:160]}

def settle(st):
    # the operator Dec17 02:37 quicker/idempotent/atomic + 02:40 lag fallback.
    # - Poll gamma every scan from window close (+300), parallel per coin-window.
    # - Not decisive 15s after close: reference fallback (decisive margin only).
    # - Still undecided: poll q1s, log SETTLE-WAIT reason+prices each scan.
    # - Fallback settles rechecked vs gamma final; disagreement corrects bank.
    # - settled_keys dedupe; bank saved atomically before alerts/sizing.
    now = time.time()
    st.setdefault("settled_keys", [])
    st.setdefault("outcome_cache", {})
    st.setdefault("fallback_settled", [])
    settled_set = set(st["settled_keys"])
    due = []
    for key, o in list((st.get("open") or {}).items()):
        if key in settled_set:
            log(f"SETTLE dedupe skip already-settled {key}")
            del st["open"][key]
            continue
        if now >= o["window"] + 300:
            due.append((key, o))
    # fallback records awaiting gamma-final confirmation (throttled q10s)
    recheck = [r for r in st["fallback_settled"]
               if not r.get("checked") and now - r.get("ts", 0) < 1800
               and now - r.get("last_check", 0) >= 10]
    need = sorted({(o["coin"], o["window"]) for _, o in due
                   if f"{o['coin']}:{o['window']}" not in st["outcome_cache"]}
                  | {(r["coin"], r["window"]) for r in recheck})
    details = {}
    if need:
        def fetch(cw):
            return cw, _gamma_detail(cw[0], cw[1])
        with ThreadPoolExecutor(max_workers=min(7, len(need))) as ex:
            for cw, det in ex.map(fetch, need):
                details[cw] = det
                if det.get("out") is not None:
                    st["outcome_cache"][f"{cw[0]}:{cw[1]}"] = det["out"]
        if len(st["outcome_cache"]) > 200:
            for k in sorted(st["outcome_cache"], key=lambda k: int(k.split(":")[1]))[:-200]:
                del st["outcome_cache"][k]
    # reference fallback for due bets gamma has not decided 15s after close
    ref_need = sorted({(o["coin"], o["window"]) for _, o in due
                       if f"{o['coin']}:{o['window']}" not in st["outcome_cache"]
                       and now >= o["window"] + 315})
    refs = {}
    if ref_need:
        def fetch_ref(cw):
            det = details.get(cw) or {}
            return cw, _reference_outcome(cw[0], cw[1], det.get("ptb"))
        with ThreadPoolExecutor(max_workers=min(7, len(ref_need))) as ex:
            for cw, res in ex.map(fetch_ref, ref_need):
                refs[cw] = res
    events = []; corrections = []; dirty = False
    for key, o in due:
        if key in settled_set or key not in st["open"]:
            continue
        cw = (o["coin"], o["window"])
        out = st["outcome_cache"].get(f"{o['coin']}:{o['window']}")
        det = details.get(cw) or {}
        source = det.get("source") or "gamma_cached"
        ref_info = None
        if out is None and cw in refs:
            out, ref_info = refs[cw]
            if out is not None:
                source = "reference_fallback"
                st["outcome_cache"][f"{o['coin']}:{o['window']}"] = out
        if out is None:
            # never leave expired unsettled without a logged reason
            expired = round(now - (o["window"] + 300), 1)
            reason = (ref_info or {}).get("reason") or det.get("error") or \
                ("gamma outcomePrices not decisive" if expired >= 15
                 else "gamma not decisive yet (<15s, fallback pending)")
            lk = f"{o['coin']}:{o['window']}"
            if now - SETTLE_WAIT_LOG.get(lk, 0) >= 1:
                SETTLE_WAIT_LOG[lk] = now
                log(f"SETTLE-WAIT {o['coin']} {o['side']} window={o['window']} "
                    f"expired={expired}s outcomePrices={det.get('prices')} "
                    f"ptb={det.get('ptb')} final={det.get('final')} "
                    f"ref={ref_info} reason={reason}")
            continue
        won = (out == 1) == (o["side"] == "Up")
        pnl = round((o["shares"] if won else 0.0) - o["cost"], 4)
        st["cash"] = round(st["cash"] + (o["shares"] if won else 0.0), 4)
        st["wins" if won else "losses"] += 1
        del st["open"][key]
        settled_set.add(key); dirty = True
        latency = round(now - (o["window"] + 300), 1)
        if source == "reference_fallback":
            st["fallback_settled"].append(
                {"bet_id": key, "coin": o["coin"], "side": o["side"],
                 "window": o["window"], "shares": o["shares"], "cost": o["cost"],
                 "won": won, "checked": False, "ts": now, "last_check": now})
            st["fallback_settled"] = st["fallback_settled"][-100:]
        events.append((o, won, pnl, latency, key, source, det, ref_info))
    # gamma-final recheck of earlier fallback settles; correct if wrong
    for r in recheck:
        det = details.get((r["coin"], r["window"])) or {}
        r["last_check"] = now; dirty = True
        if det.get("out") is None:
            continue
        r["checked"] = True
        actual_won = (det["out"] == 1) == (r["side"] == "Up")
        if actual_won == r["won"]:
            log(f"SETTLE-FALLBACK-CHECK {r['coin']} {r['side']} window={r['window']} agree won={r['won']}")
            continue
        if r["won"]:  # booked win, actually lost: take shares back
            st["cash"] = round(st["cash"] - r["shares"], 4)
            st["wins"] -= 1; st["losses"] += 1
        else:         # booked loss, actually won: pay shares
            st["cash"] = round(st["cash"] + r["shares"], 4)
            st["losses"] -= 1; st["wins"] += 1
        pnl_new = round((r["shares"] if actual_won else 0.0) - r["cost"], 4)
        corrections.append((r, actual_won, pnl_new, det))
    if events or corrections or dirty:
        st["settled_keys"] = sorted(settled_set)[-500:]
        sync_bank(st); save_state(st)  # atomic bank before sizing/alerts
        for o, won, pnl, latency, key, source, det, ref_info in events:
            alert({"event": "settled", "paper": True, "bet_id": key, "coin": o["coin"], "side": o["side"],
                   "band": o["band"], "window": o["window"], "won": won, "pnl": pnl,
                   "settle_latency_s": latency, "settle_source": source,
                   "outcome_prices": det.get("prices"), "ref": ref_info,
                   "bank": st["equity"], "cash": st["cash"],
                   "wins": st["wins"], "losses": st["losses"]})
            log(f"SETTLE {o['coin']} {o['side']} won={won} pnl={pnl} latency={latency}s "
                f"source={source} bank={st['equity']}")
            learn_record(o, won, pnl, key)
            if not DRY:
                bill_announce(f"Bill Knight {'winner' if won else 'loser'}. {o['coin'].upper()} {o['side']} paper {'profit' if won else 'loss'} {abs(pnl):.2f} dollars. Bank {st['equity']:.2f} dollars.")
        for r, actual_won, pnl_new, det in corrections:
            alert({"event": "settle_correction", "paper": True, "bet_id": r["bet_id"], "coin": r["coin"],
                   "side": r["side"], "window": r["window"], "won": actual_won,
                   "pnl": pnl_new, "outcome_prices": det.get("prices"),
                   "bank": st["equity"], "cash": st["cash"],
                   "wins": st["wins"], "losses": st["losses"]})
            learn_correction(r, r["won"], actual_won,
                             round((r["shares"] if r["won"] else 0.0) - r["cost"], 4), pnl_new)
            log(f"SETTLE-CORRECTION {r['coin']} {r['side']} window={r['window']} "
                f"fallback won={r['won']} gamma won={actual_won} bank={st['equity']}")
            if not DRY:
                bill_announce(f"Bill Knight correction. {r['coin'].upper()} {r['side']} actually {'won' if actual_won else 'lost'}. Bank {st['equity']:.2f} dollars.")
    else:
        sync_bank(st)
    return st

def scan_once(st):
    now = A.synced_now(); ts = int(now); ts -= ts % 300; tau = ts + 300 - now
    rows = []
    if not (3 <= tau <= 300): return rows, ts, tau  # the operator Dec17 open season till end
    toks, books = A._window_books(ts)
    def coin_rows(item):
        coin, tk = item; out = []
        sides = [A._book_side(books.get(tk[i])) for i in (0, 1)]
        fpn, fosc = A.fresh_quant(coin, ts); pc = A.nov28_pcons(coin, ts)
        o = (fosc or {}).get("score_up"); bp = A.bar_path_summary(ts, coin)
        for i, side in enumerate(("Up", "Down")):
            ask, spread = sides[i]; opp = sides[1 - i][0]
            if ask is None or not (0.01 <= ask <= 0.99): continue  # surface ALL incl dirt/gap/extreme
            fresh = None if fpn is None else round(fpn if side == "Up" else 1 - fpn, 3)
            pcs = A.pcons_side(pc, side)
            gate = max([x for x in (fresh, pcs) if x is not None], default=None)
            osc = None if o is None else (o if side == "Up" else -o)
            j = A.judge_candidate(coin, side, gate, ask, opp_ask=opp, tau=tau, osc_score=osc,
                                  bar_path=bp, bar_vel=A.bar_vel_60(ts, coin, side),
                                  pcons=pcs, spread=spread, fee_rate=A.fee_rate_for(coin))
            bh = A.bar_honor(side, ask, j.get("tier"), bp)
            out.append({"coin": coin, "side": side, "ask": ask, "opp": opp, "spread": spread,
                         "fresh_prob": fresh, "pcons_side": pcs, "gate_prob": gate, "osc": osc,
                         "tau": round(tau, 1), "window": ts, "token": str(tk[i]),
                         "bar_shape": bh["shape"], "bar_fav_ours": bh["fav_ours"],
                         "bar_aligned": bh["aligned"], "bar_action": bh["action"],
                         "flips": (bp or {}).get("flips"), "vel30": (bp or {}).get("vel30_up"),
                         "bar_path": bp, "edge": (None if gate is None else round(gate-ask,3)),
                         "suggested_stake": None,
                         "verdict": j.get("verdict"), "score": j.get("score"), "tier": j.get("tier"),
                         "band": j.get("band"), "confluences": j.get("confluences"),
                         "invalidation": j.get("invalidation"), "dirt": bool(0.05<=ask<=0.16), "gap_band": bool(0.16<ask<0.35), "dirt_eligible": bool(0.05<=ask<=0.16 and (gate or 0)>=0.80 and (pcs or 0)>=0.80 and (opp is not None and opp<0.92) and (osc is not None and osc>=0) and (j.get("score") or 0)>=7)})
        return out
    with ThreadPoolExecutor(max_workers=7) as ex:
        for out in ex.map(coin_rows, list(toks.items())): rows.extend(out)
    return rows, ts, tau

def write_candidates(st, rows, window=None, tau=None):
    snap={"ts":time.time(),"window":rows[0]["window"] if rows else window,
      "tau":rows[0]["tau"] if rows else (round(tau,1) if tau is not None else None),"bank":st["equity"],"cash":st["cash"],
      "wins":st["wins"],"losses":st["losses"],"open":list(st["open"].values()),
      "zero_automation":False,"auto_fill":True,"manual_only":False,
      "approval_format":{"file":"bill_approvals.json","shape":{"approvals":[{"id":"unique","coin":"btc","side":"Up","window":0,"max_ask":0.50,"stake":2.50,"ts":0,"expires_ts":0}]},"expiry_s":60,"note":"Bill personally judges each candidate; no approval = no bet"},
      "candidates":sorted(rows,key=lambda r:-(r.get("score") or -9))}
    tmp=CAND+".tmp"
    with open(tmp,"w",encoding="utf-8") as f: json.dump(snap,f,indent=1,default=str)
    for _ in range(5):
        try: os.replace(tmp,CAND); break
        except PermissionError: time.sleep(0.2)

def load_approvals(st):
    try: d=json.load(open(APPR,encoding="utf-8-sig"))
    except Exception: return []
    items=d.get("approvals",[]) if isinstance(d,dict) else d
    now=time.time(); out=[]; consumed=set(st.get("consumed_approvals",[]))
    for a in items or []:
        if not isinstance(a,dict): continue
        aid=str(a.get("id") or f"{a.get('window')}:{a.get('coin')}:{a.get('side')}:{a.get('ts')}")
        exp=a.get("expires_ts") or a.get("expiry_ts") or ((a.get("ts") or 0)+60)
        if aid in consumed or now>float(exp): continue
        a=dict(a); a["id"]=aid; out.append(a)
    return out



# --- Live mode (enabled by default; fail-safe without credentials) --------
_LIVE_EXEC = [None]
_LIVE_BLOCK_LOG = [0.0]
def live_enabled():
    # Dec27 paper only: live copy closed, unproven. Config cannot reopen
    # live in this build; a future proven build must remove this fence.
    return False
def live_blocked_reason():
    """None if live orders may be attempted; else why they must not be.
    Credentials are env/.env only - never read from repo files."""
    try:
        live_creds.load()
    except Exception as e:
        return str(e)
    return None
def _live_executor():
    if _LIVE_EXEC[0] is None:
        _LIVE_EXEC[0] = executors.LiveExecutor(live_creds.load(), books_fn=A.books_fn)
    return _LIVE_EXEC[0]
def load_live_state():
    try:
        lst = json.load(open(LIVE_STATE, encoding="utf-8-sig"))
    except Exception:
        lst = {"wins": 0, "losses": 0, "fills": 0, "open": {}, "attempted": [],
               "settled_keys": [], "bank": None, "bank_ts": None, "blocked": None}
    lst.setdefault("open", {}); lst.setdefault("settled_keys", [])
    lst.setdefault("attempted", []); lst.setdefault("last_fill_ts", {})
    return lst
def save_live_state(lst):
    tmp = LIVE_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(lst, f, indent=1, default=str)
    os.replace(tmp, LIVE_STATE)
def live_bank(lst):
    """Fresh wallet balance; last known on read failure (never invented)."""
    try:
        v = A.wallet()
        lst["bank"] = round(float(v), 4); lst["bank_ts"] = time.time()
        A._WALLET_CACHE.update({"ts": time.time(), "val": lst["bank"]})
    except Exception as e:
        lst["blocked"] = f"wallet read failed: {e}"
    return lst.get("bank")
def live_equity(lst):
    bank = live_bank(lst)
    if bank is None: return None
    return round(bank + sum(x.get("cost", 0) for x in lst["open"].values()), 4)
def settle_live(lst):
    """Settle open live positions on true Polymarket resolution. Bank is
    always a fresh wallet read; winning shares redeem through Polymarket
    (enable auto-redeem in account settings so proceeds return to balance)."""
    now = time.time(); settled = set(lst["settled_keys"]); changed = False
    for key, o in list(lst["open"].items()):
        if key in settled:
            del lst["open"][key]; changed = True; continue
        if now < o["window"] + 300: continue
        out = A.poly_outcome(o["coin"], o["window"])
        if out is None: continue
        won = (out == 1) == (o["side"] == "Up")
        pnl = round((o["shares"] if won else 0.0) - o["cost"], 4)
        lst["wins" if won else "losses"] += 1
        del lst["open"][key]; settled.add(key); changed = True
        bank = live_bank(lst)
        alert({"event": "settled", "paper": False, "bet_id": key, "coin": o["coin"],
               "side": o["side"], "band": o.get("band"), "window": o["window"],
               "won": won, "pnl": pnl, "bank": bank,
               "wins": lst["wins"], "losses": lst["losses"]})
        log(f"LIVE SETTLE {o['coin']} {o['side']} won={won} pnl={pnl} bank={bank}")
        learn_record(o, won, pnl, key)
        if not DRY:
            bill_announce(f"Bill Knight {'winner' if won else 'loser'}. {o['coin'].upper()} {o['side']} live {'profit' if won else 'loss'} {abs(pnl):.2f} dollars. Bank {(bank or 0):.2f} dollars.")
    if changed:
        lst["settled_keys"] = sorted(settled)[-500:]
        save_live_state(lst)
    return lst

# --- Dec17 live-execution hardening (ported from the running trader) ---
def _verify_unknown_order(r, since_ts, wait_s=25.0):
    """Venue read-only verification after an order timeout/error.
    ("filled",shares,cost)|("nofill",)|("ambiguous",reason). No-fill needs
    activity reads spanning >=15s with zero matching BUY + zero open orders."""
    import urllib.request, urllib.parse
    try: funder=live_creds.load().get("FUNDER")
    except Exception as e: return ("ambiguous",f"creds load failed {e!r}")
    if not funder: return ("ambiguous","funder missing")
    slug=f"{r['coin']}-updown-5m-{r['window']}"; deadline=time.time()+wait_s
    ok_reads=0; first_ok=None
    while True:
        try:
            q=urllib.parse.urlencode(dict(user=funder,limit=100,type="TRADE",
                start=int(since_ts)-5,end=int(time.time())+60))
            req=urllib.request.Request("https://data-api.polymarket.com/v2/activity?"+q,
                headers={"User-Agent":"knighthand/1.0","Accept":"application/json"})
            data=json.loads(urllib.request.urlopen(req,timeout=6).read().decode()) or {}
            page=data.get("data") if isinstance(data,dict) else data
            sh=cost=0.0
            for row in (page or []):
                if str(row.get("type","")).upper()!="TRADE": continue
                if str(row.get("side","")).upper()!="BUY": continue
                if float(row.get("timestamp") or row.get("ts") or 0)<since_ts-5: continue
                rslug=str(row.get("slug") or "")
                if rslug and rslug!=slug: continue
                if str(row.get("outcome") or "").lower()!=str(r["side"]).lower(): continue
                rtok=str(row.get("token_id") or row.get("tokenId") or "")
                if rtok and r.get("token") and rtok!=str(r["token"]): continue
                _sz=float(row.get("size") or 0); sh+=_sz
                cost+=float(row.get("usdcSize") or row.get("usdc_size") or 0) or _sz*float(row.get("price") or 0)
            if sh>0: return ("filled",round(sh,4),round(cost,4))
            ok_reads+=1
            if first_ok is None: first_ok=time.time()
        except Exception as e: log(f"UNKNOWN-VERIFY activity read err {e!r}")
        if ok_reads>=2 and first_ok and time.time()-first_ok>=15: break
        if time.time()>=deadline: break
        time.sleep(3)
    if ok_reads<2: return ("ambiguous",f"activity verification failed ({ok_reads} ok reads)")
    _box={}
    def _oo():
        try:
            cl,_how=live_creds.make_client(live_creds.load()); _box["oo"]=cl.get_open_orders()
        except Exception as e: _box["e"]=e
    _th=threading.Thread(target=_oo,daemon=True); _th.start(); _th.join(8)
    if _th.is_alive() or "e" in _box: return ("ambiguous",f"open-orders check failed {_box.get('e')!r}")
    if _box.get("oo"): return ("ambiguous",f"open orders present: {str(_box['oo'])[:160]}")
    return ("nofill",)
def _fresh_book(r):
    """Fresh CLOB book immediately pre-order (24% FOK no-fills on stale ask).
    Fail-open (None) on read error."""
    try:
        b=A.S.get("https://clob.polymarket.com/book",params={"token_id":str(r["token"])},timeout=2).json()
        asks=sorted((float(x["price"]),float(x["size"])) for x in b.get("asks",[]))
        return asks or None
    except Exception as e:
        log(f"FRESH-BOOK read err {r['coin']} {r['side']} {e!r} - fail-open old guard"); return None
def _guard_cap(r):
    import math as _m
    sig=float(r["ask"]); ref=max([float(r.get("gate_prob") or 0),float(r.get("pcons_side") or 0),
        float(r.get("bar_fav_ours") or 0)/100.0])
    # Wider than ask+0.05 only while edge vs righteous reference survives;
    # hard cap signal+0.10/0.98, tick-rounded 0.01 (3dp guard = venue reject).
    return _m.floor(min(0.98,sig+0.10,max(sig+0.05,ref+0.02))*100)/100.0
def _depth_guard(asks,stake,cap):
    cum=0.0; need=None
    for price,size in asks:
        if price>cap: break
        cum+=price*size
        if need is None and cum>=stake: need=price
    return asks[0][0],round(cum,4),need
_UNKNOWN_VERIFY={"key":None,"thread":None,"result":None,"last_try":0.0}
def _auto_verify_blocked(lst):
    """Persisted unknown-outcome fence must self-verify (retry q30s):
    venue no-fill clears it, late fill books it, ambiguous keeps it.
    Without this a >100s order thread blocks all fills forever."""
    blocked=str(lst.get("blocked") or "")
    try:
        key=blocked.split("key=",1)[1].split()[0]
        win_s,coin,side,ms_s=key.split(":"); window=int(win_s); since=int(ms_s)/1000.0
        stake=float(blocked.split("$",1)[1].split()[0])
    except Exception as e:
        log(f"UNKNOWN-AUTO parse err {e!r} blocked={blocked[:120]}"); return lst
    uv=_UNKNOWN_VERIFY
    if uv["key"]!=key: uv.update({"key":key,"thread":None,"result":None,"last_try":0.0})
    if uv["result"] is not None:
        verdict=uv["result"]; uv["result"]=None; uv["last_try"]=time.time()
        log(f"UNKNOWN-AUTO {coin} {side} key={key} verdict={verdict}")
        if verdict[0]=="nofill":
            lst["blocked"]=None; save_live_state(lst)
            alert({"event":"live_block_cleared","paper":False,"coin":coin,"side":side,
                   "stake":stake,"bank":lst.get("bank"),
                   "reason":f"venue verified no-fill, fence auto-cleared key={key}"})
            return lst
        if verdict[0]=="filled":
            shares,cost=float(verdict[1]),float(verdict[2] or stake)
            if cost>1.5*stake:
                log(f"UNKNOWN-AUTO fill cost ${cost} >> stake ${stake} - possible manual trade, fence stays"); return lst
            if key not in lst["open"] and key not in lst.get("settled_keys",[]):
                lst["open"][key]={"coin":coin,"side":side,"window":window,"stake":stake,
                    "cost":round(cost,4),"fee":0.0,"shares":shares,
                    "ask":round(cost/shares,4) if shares else 0,"tier":"unknown_recovered",
                    "band":"unknown","score":0,"bet_id":key,"order_id":None,
                    "ghost_verified":True,"paper":False,"filled_ts":since}
                lst["fills"]+=1; lst["last_fill_ts"][f"{coin}:{side}"]=since
                alert({"event":"fill","paper":False,"bet_id":key,"coin":coin,"side":side,
                       "tier":"unknown_recovered","stake":stake,"shares":shares,
                       "cost":round(cost,4),"window":window,"bank":lst.get("bank"),
                       "wins":lst["wins"],"losses":lst["losses"],
                       "reason":"late fill booked by unknown-order auto-verify"})
            lst["blocked"]=None; save_live_state(lst); return lst
        return lst
    if uv["thread"] is not None and uv["thread"].is_alive(): return lst
    if time.time()-uv["last_try"]<30: return lst
    uv["last_try"]=time.time()
    def _run():
        try: uv["result"]=_verify_unknown_order({"coin":coin,"side":side,"window":window,"token":""},since,wait_s=25.0)
        except Exception as e: uv["result"]=("ambiguous",f"verify thread err {e!r}")
    uv["thread"]=threading.Thread(target=_run,daemon=True); uv["thread"].start()
    log(f"UNKNOWN-AUTO verifying {coin} {side} key={key} on venue"); return lst

def live_fill(lst, cands):
    """Real FOK market orders under the same gates/caps as paper. A fill is
    recorded only when the venue confirms ok + order_id; anything else is a
    logged no-fill. Never falls back to paper bookkeeping."""
    if str(lst.get("blocked") or "").startswith("order outcome unknown"):
        lst=_auto_verify_blocked(lst)
        if str(lst.get("blocked") or "").startswith("order outcome unknown"):
            if time.time()-_LIVE_BLOCK_LOG[0]>=60:
                _LIVE_BLOCK_LOG[0]=time.time()
                log(f"LIVE BLOCKED - {lst['blocked']}; no orders attempted (auto-verify running)")
            return lst
    reason = live_blocked_reason()
    if reason:
        lst["blocked"] = reason; save_live_state(lst)
        if time.time() - _LIVE_BLOCK_LOG[0] >= 60:
            _LIVE_BLOCK_LOG[0] = time.time()
            log(f"LIVE BLOCKED - no orders attempted: {reason}")
        return lst
    lst["blocked"] = None
    equity = live_equity(lst)
    if equity is None or equity <= 0:
        log(f"LIVE BLOCKED - wallet bank unreadable/empty ({lst.get('blocked')}); no orders attempted")
        save_live_state(lst); return lst
    cash = lst["bank"]
    cap_usd = float(A.CFG.get("live_stake_cap_usd") or 1000.0)
    for r in cands:
        now = time.time()
        opp_open = [x for x in lst["open"].values()
                    if x["coin"] == r["coin"] and x.get("window") == r["window"]
                    and x["side"] != r["side"]]
        if opp_open: continue
        _prefix = f"{r['window']}:{r['coin']}:{r['side']}:"
        _prior = {k for k in (list(lst.get("attempted", [])) + list(lst.get("settled_keys", [])) + list(lst["open"].keys())) if str(k).startswith(_prefix)}
        if len(_prior) >= MAX_SAME_COIN_SIDE_WINDOW_FILLS: continue
        if now - lst["last_fill_ts"].get(f"{r['coin']}:{r['side']}", 0) < 30: continue
        open_stake = sum(x["stake"] for x in lst["open"].values())
        coin_stake = sum(x["stake"] for x in lst["open"].values() if x["coin"] == r["coin"])
        dir_window_stake = sum(x["stake"] for x in lst["open"].values()
                               if x.get("window") == r["window"] and x["side"] == r["side"])
        coin_window_stake = sum(x["stake"] for x in lst["open"].values()
                                if x.get("window") == r["window"] and x["coin"] == r["coin"])
        base = min(cap_usd, max(1.0, 0.05 * equity))
        mult = 1.0
        if r["tier"] in ("seven_fav", "seven_fav_early", "bill_favhi", "bill_bar_fav_early"): mult = 0.5
        if r["band"] == "dirt" and ((r["gate_prob"] or 0) >= 0.80 or r.get("tier") in ("bill_bar_mid","bill_bar_fav_early","bill_mid_early","bill_favhi")) and (r["pcons_side"] or 0) >= 0.80 and 0.10 <= r["ask"] <= 0.16: mult = 1.5
        if r["verdict"] == "TEST-SMALL" or r["bar_action"] == "test_small": mult *= 0.5
        mult *= r.get("learn_mult", 1.0)
        stake = round(float(r["_approval"]["stake"]), 2) if r.get("_approval") else round(base * mult, 2)
        stake = min(stake, cap_usd)
        if (open_stake + stake > 0.25 * equity
                or coin_stake + stake > 0.10 * equity
                or dir_window_stake + stake > 0.05 * equity
                or coin_window_stake + stake > 0.05 * equity
                or stake > cash):
            log(f"LIVE CAP skip {r['coin']} {r['side']} ${stake} equity ${equity:.2f} cash ${cash:.2f}")
            continue
        cap=_guard_cap(r); limit=round(min(0.98, r["ask"]+0.05),2)
        asks=_fresh_book(r)
        if asks:
            fresh,depth,need=_depth_guard(asks,float(stake),cap)
            if fresh>cap:
                log(f"LIVE SKIP stale {r['coin']} {r['side']} fresh ask {fresh:.3f} > edge cap {cap} (signal {r['ask']})"); continue
            if need is None:
                log(f"LIVE SKIP thin {r['coin']} {r['side']} depth ${depth} within cap {cap} < stake ${stake}"); continue
            import math as _m
            limit=min(cap,_m.ceil(max(r["ask"]+0.05,fresh+0.02,need)*100)/100.0)
            log(f"FRESH-BOOK {r['coin']} {r['side']} signal {r['ask']} fresh {fresh:.3f} depth ${depth} guard {limit} cap {cap}")
        shares = round(stake / limit, 2)
        if DRY:
            log(f"DRY would place LIVE order {r['coin']} {r['side']} ${stake} {shares} shares limit {limit} {r['verdict']} score{r['score']}")
            continue
        key = f"{r['window']}:{r['coin']}:{r['side']}:{int(now*1000)}"
        lst["attempted"] = (lst["attempted"] + [key])[-200:]
        cash_before=cash
        def _attempt(lim,shr):
            _box={}
            def _go():
                try: _box["res"]=_live_executor().execute([{"token":r["token"],"shares":shr,"limit":lim}])
                except Exception as e: _box["e"]=e
            _since=time.time(); _th=threading.Thread(target=_go,daemon=True); _th.start(); _th.join(100)
            if _th.is_alive(): return {"ok":False,"unknown":True,"error":"order still in flight after 100s"},_since
            if "e" in _box: return {"ok":False,"error":repr(_box["e"])[:300]},_since
            _r=_box.get("res"); return (_r[0] if _r else {"ok":False,"error":"empty executor result"}),_since
        res,_since=_attempt(limit,shares)
        if not (res.get("ok") and res.get("order_id")) and not res.get("unknown"):
            # definite reject/error: venue-verify; one retry on verified no-fill
            verdict=_verify_unknown_order(r,_since,wait_s=20.0)
            if verdict[0]=="filled":
                res={"ok":True,"order_id":None,"taking_amount":verdict[1],"making_amount":verdict[2]}
            elif verdict[0]=="nofill":
                asks2=_fresh_book(r)
                if asks2:
                    fresh2,depth2,need2=_depth_guard(asks2,float(stake),cap)
                    if need2 is not None and fresh2<=cap:
                        import math as _m
                        limit2=min(cap,_m.ceil(max(limit,fresh2+0.03,need2)*100)/100.0)
                        log(f"FOK RETRY {r['coin']} {r['side']} fresh {fresh2:.3f} depth ${depth2} guard {limit2}")
                        res,_since=_attempt(limit2,round(stake/limit2,2)); limit=limit2
                        if not (res.get("ok") and res.get("order_id")) and not res.get("unknown"):
                            verdict=_verify_unknown_order(r,_since,wait_s=20.0)
                            if verdict[0]=="filled":
                                res={"ok":True,"order_id":None,"taking_amount":verdict[1],"making_amount":verdict[2]}
                            elif verdict[0]!="nofill": res["unknown"]=True
            else:
                res["unknown"]=True
        if res.get("unknown"):
            # balance drop = fill until proven otherwise; fence + auto-verify
            lst["blocked"]=f"order outcome unknown {r['coin']} {r['side']} ${stake} key={key} - verify venue before clearing"
            log(f"LIVE UNKNOWN {r['coin']} {r['side']} ${stake} key={key}: {res.get('error')} - fenced, auto-verify will clear/book")
            alert({"event":"live_unknown","paper":False,"coin":r["coin"],"side":r["side"],
                   "stake":stake,"bank":lst.get("bank"),"reason":lst["blocked"]})
            save_live_state(lst); return lst
        if not res.get("ok"):
            log(f"LIVE NO-FILL {r['coin']} {r['side']} ${stake} limit {limit}: {res.get('error') or res.get('raw') or res}")
            alert({"event":"live_no_fill","paper":False,"coin":r["coin"],"side":r["side"],
                   "stake":stake,"ask":r["ask"],"bank":lst.get("bank"),
                   "reason":str(res.get('error') or res.get('raw') or res)[:200]})
            save_live_state(lst); continue
        filled_shares = float(res.get("taking_amount") or res.get("shares") or shares)
        cost = round(float(res.get("making_amount") or stake), 4)
        fee = round(max(0.0, cost - filled_shares * r["ask"]), 4)
        o = dict(r); o.update({"bill_approved": bool(r.get("_approval")),
            "approval_id": (r.get("_approval") or {}).get("id"), "bet_id": key,
            "stake": stake, "cost": cost, "fee": fee, "shares": filled_shares,
            "limit": limit, "order_id": res.get("order_id"), "paper": False,
            "filled_ts": time.time()})
        lst["open"][key] = o; lst["fills"] += 1
        lst["last_fill_ts"][f"{r['coin']}:{r['side']}"] = now
        if r.get("_approval"):
            lst["consumed_approvals"] = (lst.get("consumed_approvals", []) + [r["_approval"]["id"]])[-200:]
        cash = round(cash - cost, 4); lst["bank"] = cash
        save_live_state(lst)
        with open(LIVE_TRADES, "a", encoding="utf-8") as f: f.write(json.dumps(o, default=str) + "\n")
        alert({"event": "fill", "paper": False, "coin": r["coin"], "side": r["side"],
               "band": r["band"], "tier": r["tier"], "stake": stake, "ask": r["ask"],
               "prob": r["gate_prob"], "score": r["score"], "bar_shape": r["bar_shape"],
               "bar_fav_ours": r["bar_fav_ours"], "bank": round(cash + sum(x.get("cost",0) for x in lst["open"].values()), 4),
               "cash": cash, "order_id": res["order_id"]})
        bill_announce(f"Bill Knight live fill. {r['coin'].upper()} {r['side']} {stake:.2f} dollars at {r['ask']:.2f}. Bank {cash:.2f} dollars.")
    save_live_state(lst)
    return lst

def maybe_fill(st, rows, lst=None):
    # Bill hand fence on top of judge: no collapsed model, bar-honor binds.
    def late_fav(r):
        # the operator Dec17 01:46: late favs favouring one side <=60s not bet.
        # Why missed: judge PASSed 13/13 evidence shapes, pcons None/0.58-0.78
        # (never >=.97, 0/13 >=.80) while fresh prob .92-.97 + bar fav>=76.
        # Evidence learning tau15-60 ask.60-.92 prob>=.90 fav_ours>=75
        # edge>=.03 steady/snapping/leaning: n13 W12/L1 ROI+7.1% slip1c+5.8
        # (H1+17.9/H2-2.3 small); calib t60 pcons>=.90 edge>=.03 n44
        # ROI+6.7 halves+13.3/+0.1 slip+5.3. Test-small half-size only.
        # Bar-honor trap/fading veto stays, ask>.92 banned, never force.
        return (15 <= r["tau"] <= 60 and 0.60 <= r["ask"] <= 0.92
                and (r["gate_prob"] or 0) >= 0.90
                and (r["fresh_prob"] is None or r["fresh_prob"] >= 0.85)
                and (r["gate_prob"] - r["ask"]) >= 0.03
                and r["bar_aligned"] and (r["bar_fav_ours"] or 0) >= 75
                and r["bar_action"] != "veto"
                and r.get("bar_shape") in ("steady_strong", "steady_lean",
                    "snapping_up", "snapping_down", "leaning_up", "leaning_down")
                and (r["osc"] is None or r["osc"] >= -0.20))
    def open_season(r):
        # tau<35 / tau>240: judge hard-PASSes; Bill may still bet righteous
        # only, test-small: late fav (bill_late_fav above), or
        # early fav prob>=.85 edge>=.08 bar aligned. Never force.
        if r["tau"] < 35:
            return late_fav(r)
        if r["tau"] > 240:
            return (0.60 <= r["ask"] <= 0.92 and (r["gate_prob"] or 0) >= 0.85
                    and (r["gate_prob"] - r["ask"]) >= 0.08 and r["bar_aligned"])
        return False
    # the operator Dec17 01:46 conversion audit ship (test-small, kill next-20 ROI<=0):
    # calib mid-early ask.35-.60 pcons>=.80 tau110-180 inc n21 ROI+18 halves
    # +6/+29 +2c+13; favhi ask.92-.95 pcons>=.97 tau15-80 n8 8W ROI+6.6
    # tiny only; learning bar-div mid fav60-75 prob<.60 osc>0 n51 ROI+40
    # halves+/+; fav prob<.60 fav>=75 tau110-240 n95 ROI+11.7 halves+/+.
    def conv_tier(r):
        fav=r["bar_fav_ours"] or 0
        if r["bar_action"]=="veto" or fav<50: return None
        if 0.92<r["ask"]<=0.95 and 15<=r["tau"]<=80 and (r["pcons_side"] or 0)>=0.97 and (r["pcons_side"]-r["ask"])>=0.03 and r["bar_aligned"] and fav>=75: return "bill_favhi"
        if 0.35<=r["ask"]<0.60 and 110<=r["tau"]<=180 and (r["pcons_side"] or 0)>=0.80 and fav>=60: return "bill_mid_early"
        # Dec18 evidence: mid tau110-180 non-flippy ROI+54% all/+38% live;
        # mid tau180+ -14/-24%, flippy live -41%. Selective mid only.
        if 0.35<=r["ask"]<0.60 and 110<=r["tau"]<=180 and 60<=fav<=75 and r["fresh_prob"] is not None and r["fresh_prob"]<0.60 and (r["osc"] or -1)>0 and r.get("bar_shape")!="flippy": return "bill_bar_mid"
        if 0.60<=r["ask"]<=0.92 and 110<=r["tau"]<=240 and fav>=75 and r["fresh_prob"] is not None and r["fresh_prob"]<0.60 and (r["osc"] is None or r["osc"]>=-0.20): return "bill_bar_fav_early"
        return None
    for r in rows:
        ct=conv_tier(r) if r["verdict"] not in ("TAKE","TEST-SMALL") else None
        if ct:
            r["verdict"]="TEST-SMALL"; r["tier"]=ct
        elif r["verdict"] not in ("TAKE", "TEST-SMALL") and late_fav(r):
            r["verdict"] = "TEST-SMALL"; r["tier"] = "bill_late_fav"
        elif r["verdict"] not in ("TAKE", "TEST-SMALL") and open_season(r):
            r["verdict"] = "TEST-SMALL"; r["tier"] = "bill_open_season"
    cands = [r for r in rows if r["verdict"] in ("TAKE", "TEST-SMALL")
             and ((r["gate_prob"] or 0) >= 0.80 or r.get("tier") in ("bill_bar_mid","bill_bar_fav_early","bill_mid_early","bill_favhi"))
             and (r["fresh_prob"] is None or r["fresh_prob"] >= 0.50 or r.get("tier") in ("bill_bar_mid","bill_bar_fav_early"))
             and (r["pcons_side"] is None or r["pcons_side"] >= 0.50
                  or r.get("tier") in ("bill_late_fav","bill_bar_mid","bill_bar_fav_early"))
             and r["bar_action"] != "veto" and (r["spread"] is None or r["spread"] <= 0.05)]
    for r in cands:  # shadow books: pre-fence, pre-pause, never orders
        _candidate_shadow_log(r)
    # the operator Dec17 02:56 learning: best learned shapes first (caps bind,
    # same count), raw score breaks ties. Disabled tiers never fill.
    for r in cands:
        r["learn_rank"] = learn_rank(r); r["learn_mult"] = learn_mult(r)
    # Dec18 pick-winners fence: score7+ ROI-42% all n33/-14% live; mid
    # outside tau110-180 non-flippy slice is the leak. Approvals bypass
    # (added after). Dec18 ALL-TERMS GATE: auto only osc>=0.05, not
    # flippy, edge<0, no BTC (see _all_terms_live_skip; missing fields
    # fail open, approvals bypass, shadow books above log all
    # candidates pre-fence, skips log to osc_shadow.jsonl).
    for r in cands:
        _skip, _why = _all_terms_live_skip(r)
        r["_all_terms_skip"] = _skip; r["_all_terms_reason"] = _why
        if _skip:
            _osc_shadow_log(r)
    cands = [r for r in cands if not r.get("_all_terms_skip")
             and (r.get("tier") != "bill_bar_mid"
                  or (110 <= r["tau"] <= 180 and r.get("bar_shape") != "flippy"))]
    # Dec27: calibrated-gate pass is itself a paper candidate (tau10-120
    # is wider than the old judge tiers); bar veto still binds.
    _have = {id(r) for r in cands}
    for r in rows:
        if id(r) in _have or r.get("bar_action") == "veto": continue
        _skip, _why = _all_terms_live_skip(r)
        if not _skip:
            r["verdict"] = "TEST-SMALL"; r["tier"] = r.get("tier") or "tickwise_calibrated"
            cands.append(r)
    cands.sort(key=lambda r: (-r["learn_rank"], -(r["score"] or 0), r["ask"]))
    for r in rows:
        _m = r.get("learn_mult", 1.0)
        if r["verdict"] == "TEST-SMALL" or r["bar_action"] == "test_small": _m *= 0.5
        r["suggested_stake"] = round(min(max(1.0, 0.05*st["equity"]), max(1.0, 0.10*st["equity"])), 2)
    _now=A.synced_now(); _w=int(_now); _w-=_w%300; write_candidates(st, rows, window=_w, tau=_w+300-_now)
    if True:  # automation ON + Bill manual approvals both honored
        apprs=load_approvals(st if lst is None else {**st, "consumed_approvals": list(st.get("consumed_approvals", [])) + list(lst.get("consumed_approvals", []))}); approved=[]
        for a in apprs:
            for r in rows:
                if (str(a.get("coin","")).lower()==r["coin"] and a.get("side")==r["side"]
                    and int(a.get("window") or 0)==int(r["window"])
                    and r["ask"]<=float(a.get("max_ask") or 0) and float(a.get("stake") or 0)>0):
                    rr=dict(r); rr["_approval"]=a; rr["verdict"]="BILL-APPROVED"; approved.append(rr); break
            else:
                log(f"APPROVAL unmatched/expired-price {a.get('coin')} {a.get('side')} window {a.get('window')} max_ask {a.get('max_ask')}")
        cands=(approved if ZERO_AUTOMATION else cands+approved)
    try:
        if json.load(open(PAUSE, encoding="utf-8-sig")).get("paused"):
            if cands: log(f"KNIGHTHAND PAUSED: {len(cands)} candidate(s) held, no new fills (settlement continues)")
            cands = []
    except Exception: pass
    # the operator Dec17 01:44: multiple bets per window, incl same coin/side re-entry
    # when righteous shape re-forms. Caps: total open <=25% equity, per-coin
    # <=10% equity, 30s cooldown same coin-side. Gates unchanged, never force.
    # the operator Dec17 02:30: doubled down on correlated losses (7 Up same window,
    # ~17.5% bank). Add per-window direction cap: same side, all coins, same
    # window <=10% equity; per-coin-window <=5% equity (one full stake).
    # Multiple bets still allowed across coins/sides/windows when righteous.
    if live_enabled():
        if lst is None: lst = load_live_state()
        live_fill(lst, cands)
        return st
    if live_enabled():
        if lst is None: lst = load_live_state()
        live_fill(lst, cands)
        return st
    st.setdefault("last_fill_ts", {})
    for x in st["open"].values():
        k = f"{x['coin']}:{x['side']}"
        st["last_fill_ts"][k] = max(st["last_fill_ts"].get(k, 0), x.get("filled_ts", 0))
    for r in cands:
        now = time.time()
        # Opposite-side ban (the operator Dec17): never hedge both ways same coin
        # same window while a position is open -- locks a loss. Flip next window.
        opp_open = [x for x in st["open"].values()
                    if x["coin"] == r["coin"] and x.get("window") == r["window"]
                    and x["side"] != r["side"]]
        if opp_open:
            lk = f"{r['window']}:{r['coin']}:{r['side']}"
            if now - OPPOSITE_LOG.get(lk, 0) >= 30:
                OPPOSITE_LOG[lk] = now
                log(f"OPPOSITE skip {r['coin']} {r['side']} window {r['window']} open {opp_open[0]['side']} stake ${opp_open[0]['stake']:.2f} -- flip only next window")
            continue
        _prefix = f"{r['window']}:{r['coin']}:{r['side']}:"
        _prior = {k for k in (list(st.get("attempted", [])) + list(st.get("settled_keys", [])) + list(st["open"].keys())) if str(k).startswith(_prefix)}
        if len(_prior) >= MAX_SAME_COIN_SIDE_WINDOW_FILLS:
            if now - REENTRY_LOG.get(_prefix, 0) >= 30:
                REENTRY_LOG[_prefix] = now
                log(f"REENTRY-CAP skip {r['coin']} {r['side']} window {r['window']} already {len(_prior)} fills same coin/side/window (cap {MAX_SAME_COIN_SIDE_WINDOW_FILLS})")
            continue
        if now - st["last_fill_ts"].get(f"{r['coin']}:{r['side']}", 0) < 30: continue
        _cskip, _cwhy = _cluster_skip(st, r)
        if _cskip:
            log(f"CLUSTER-CAP skip {r['coin']} {r['side']} window {r['window']} {_cwhy}")
            continue
        open_stake = sum(x["stake"] for x in st["open"].values())
        coin_stake = sum(x["stake"] for x in st["open"].values() if x["coin"] == r["coin"])
        dir_window_stake = sum(x["stake"] for x in st["open"].values()
                               if x.get("window") == r["window"] and x["side"] == r["side"])
        coin_window_stake = sum(x["stake"] for x in st["open"].values()
                                if x.get("window") == r["window"] and x["coin"] == r["coin"])
        # Dollar market orders: max($1,5% bank) floor, makeup weighting
        # above floor (ETH/SOL, Down, ask16-35c: 3 traits10% 2=8% 1=6%
        # 0=5%), fractional shares, no 5-share choke, max10% period.
        _traits = (1 if str(r["coin"]).lower() in ("eth","sol") else 0) \
            + (1 if r["side"] == "Down" else 0) \
            + (1 if 0.16 <= float(r["ask"]) <= 0.35 else 0)
        _pct = {3:0.10, 2:0.08, 1:0.06, 0:0.05}[_traits]
        _cap = max(1.0, 0.10 * st["equity"])
        stake = round(min(max(1.0, _pct * st["equity"]), _cap), 2)
        if r.get("_approval"):
            stake = round(min(float(r["_approval"]["stake"]), _cap), 2)
        sync_bank(st)
        if stake > st["cash"]:  # unlimited fills/window, cash-limited only
            log(f"CAP skip {r['coin']} {r['side']} ${stake} dir_window ${dir_window_stake:.2f} coin_window ${coin_window_stake:.2f} equity ${st['equity']:.2f}")
            continue
        key = f"{r['window']}:{r['coin']}:{r['side']}:{int(now*1000)}"
        fee = round(stake * 0.01, 4); cost = round(stake + fee, 4)
        shares = round(stake / r["ask"], 4)
        st["attempted"] = (st["attempted"] + [key])[-200:]
        if r.get("_approval"):
            st["consumed_approvals"]=(st.get("consumed_approvals",[])+[r["_approval"]["id"]])[-200:]
        if DRY:
            log(f"DRY would fill {r['coin']} {r['side']} ${stake} @{r['ask']} {r['verdict']} score{r['score']} bar {r['bar_shape']} fav_ours {r['bar_fav_ours']}")
            continue
        st["cash"] = round(st["cash"] - cost, 4); st["fills"] += 1
        st["last_fill_ts"][f"{r['coin']}:{r['side']}"] = now
        o = dict(r); o.update({"bill_approved": bool(r.get("_approval")), "approval_id": (r.get("_approval") or {}).get("id"), "bet_id": key, "stake": stake, "cost": cost, "fee": fee, "shares": shares, "filled_ts": time.time()})
        st["open"][key] = o; sync_bank(st); save_state(st)
        with open(TRADES, "a", encoding="utf-8") as f: f.write(json.dumps(o) + "\n")
        alert({"event": "fill", "paper": True, "coin": r["coin"], "side": r["side"], "band": r["band"], "tier": r["tier"],
               "stake": stake, "ask": r["ask"], "prob": r["gate_prob"], "score": r["score"],
               "bar_shape": r["bar_shape"], "bar_fav_ours": r["bar_fav_ours"], "bank": st["equity"], "cash": st["cash"]})
        bill_announce(f"Bill Knight paper fill. {r['coin'].upper()} {r['side']} {stake:.2f} dollars at {r['ask']:.2f}. Bank {st['equity']:.2f} dollars.")
    return st

def main():
    try:
        import ctypes
        ctypes.windll.kernel32.CreateMutexW(None, False, "BillBetHandMutex")
        if ctypes.windll.kernel32.GetLastError() == 183:
            log("duplicate Bill hand blocked"); return
    except Exception: pass
    A.load_cfg(); A.sync_clock()
    st = load_state(); lst = load_live_state(); lst = load_live_state()
    learn_review(force=True, bank=st["equity"])
    _live = live_enabled(); _blocked = live_blocked_reason() if _live else None
    log(f"Bill hand online mode={'LIVE' if _live else 'PAPER'} paper bank {st['equity']} W{st['wins']}/L{st['losses']} live W{lst['wins']}/L{lst['losses']} dry={DRY}" + (f" LIVE BLOCKED - no orders will be attempted: {_blocked}" if _blocked else ""))
    threading.Thread(target=A.bar_sampler, daemon=True).start()
    threading.Thread(target=A.tickwise_bar_sampler, daemon=True).start()
    if DRY:
        time.sleep(8)
        rows, ts, tau = scan_once(st); maybe_fill(st, rows, lst)
        print(json.dumps({"window": ts, "tau": round(tau, 1), "rows": rows[:14],
                          "mode": "LIVE" if live_enabled() else "PAPER",
                          "live_enabled": live_enabled(),
                          "live_blocked": live_blocked_reason() if live_enabled() else None,
                          "orders_attempted": 0, "bank": st["equity"]}, default=str))
        return
    LOOP_WATCHDOG["last"] = time.time()
    threading.Thread(target=_loop_watchdog, daemon=True).start()
    bill_announce(f"Bill Knight reporting. Automation back on, learning as I go. Bank {st['equity']:.2f} dollars.")
    save_state(st)
    last_snap = 0; scans = 0
    while True:
        _t0 = time.time()
        try:
            with LOCK:
                st = settle(load_state()); lst = settle_live(load_live_state()); lst = settle_live(load_live_state())
                rows, ts, tau = scan_once(st); scans += 1
                st = settle(st)  # atomic bank recalc before sizing new stakes
                learn_review(bank=st["equity"])
                st = maybe_fill(st, rows, lst)
                if time.time() - last_snap >= 5:
                    last_snap = time.time()
                    _live = live_enabled()
                    _lbank = live_bank(lst) if _live else lst.get("bank")
                    _lequity = (round(_lbank + sum(x.get("cost",0) for x in lst["open"].values()), 4)
                                if _lbank is not None else None)
                    snap = {"ts": time.time(), "window": ts, "tau": round(tau, 1),
                            "mode": "LIVE" if _live else "PAPER", "live_enabled": _live,
                            "live_blocked": lst.get("blocked") if _live else None,
                            "bank": _lequity if _live else st["equity"],
                            "cash": _lbank if _live else st["cash"],
                            "wins": lst["wins"] if _live else st["wins"],
                            "losses": lst["losses"] if _live else st["losses"],
                            "fills": lst["fills"] if _live else st["fills"],
                            "paper": {"bank": st["equity"], "cash": st["cash"], "wins": st["wins"],
                                      "losses": st["losses"], "fills": st["fills"],
                                      "open": list(st["open"].values())},
                            "live": {"bank": _lequity, "cash": _lbank, "wins": lst["wins"],
                                     "losses": lst["losses"], "fills": lst["fills"],
                                     "blocked": lst.get("blocked") if _live else None,
                                     "open": list(lst["open"].values())},
                            "scans": scans, "zero_automation": ZERO_AUTOMATION, "auto_fill": AUTO_FILL, "manual_only": ZERO_AUTOMATION,
                            "open": list(lst["open"].values()) if _live else list(st["open"].values()),
                            "learning": {"probation": list(load_learning()["probation"]),
                                         "disabled_tiers": load_learning()["disabled_tiers"],
                                         "raised": list(load_learning()["adjustments"])},
                            "top": sorted(rows, key=lambda r: -(r["score"] or -9))[:14]}
                    tmp = SNAP + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f: json.dump(snap, f, indent=1, default=str)
                    os.replace(tmp, SNAP)
                    with open(HB, "w", encoding="utf-8") as f:
                        json.dump({"ts": time.time(), "who": "Bill Knight",
                                   "mode": snap["mode"], "live_enabled": _live, "live_blocked": snap["live_blocked"],
                                   "bank": snap["bank"], "cash": snap["cash"],
                                   "wins": snap["wins"], "losses": snap["losses"],
                                   "open": len(snap["open"]), "scans": scans,
                                   "host": os.environ.get("COMPUTERNAME", "")}, f)
                    with open(OWNER, "w", encoding="utf-8") as f:
                        json.dump({"host": os.environ.get("COMPUTERNAME", ""), "ts": time.time(),
                                   "app": "KnightHand", "bank": st["equity"]}, f)
        except Exception as e:
            log(f"loop err {e!r}")
        _dur = time.time() - _t0
        if _dur > 8: log(f"SLOW LOOP {_dur:.1f}s scans={scans}")
        LOOP_WATCHDOG["last"] = time.time()
        time.sleep(max(0.0, 1.0 - _dur))  # the operator Dec17 q1s every second

if __name__ == "__main__":
    main()
