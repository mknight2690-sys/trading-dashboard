"""Score agreement between the Nov 28 v3_late_z model side and TA reads.

Reads append-only lines from /workspace/edge-ledger/ta_feed.jsonl
(Scout, Ranger, Hunter). Pure functions; no orders, no keys.

Formats:
  Scout  — agent=scout (8:10/8:15 PM ET lines omitted agent; source=binance_spot).
           Horizons 5m and 15m. Use phase=open only (phase=mid has partial-move
           lookahead). bias=none means no Scout vote.
  Ranger — agent=ranger (early lines omitted agent; have validated/offset_s). 5m only.
           bias=none means no Ranger vote.
  Hunter — agent=hunter, 1h and 4h. One vote only when both horizons agree on
           Up or Down; otherwise bias is treated as none (no vote).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

AGENTS = ("scout", "ranger", "hunter")
DEFAULT_FEED = Path("/workspace/edge-ledger/ta_feed.jsonl")
MAX_AGE_SEC = 15 * 60  # when window_start is missing, accept reads this fresh
HUNTER_MAX_AGE_SEC = 60 * 60  # 1h/4h bias stays useful a bit longer


def _norm_agent(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in AGENTS:
        return s
    for a in AGENTS:
        if a in s:
            return a
    return None


def infer_agent(obj):
    """Map a raw feed line to scout / ranger / hunter, including unsigned early lines."""
    if not isinstance(obj, dict):
        return None
    ag = _norm_agent(obj.get("agent"))
    if ag:
        return ag
    src = str(obj.get("source") or obj.get("src") or "").strip().lower()
    phase = str(obj.get("phase") or "").strip().lower()
    # Scout snapshots: source=binance_spot with phase/votes (agent missing on 8:10 and 8:15)
    if src == "binance_spot" or phase in ("open", "mid") or obj.get("votes") is not None or obj.get("secs_into_window") is not None:
        return "scout"
    # Ranger 5m: validated / offset_s / venue, no agent on the first batch
    if "validated" in obj or obj.get("offset_s") is not None or (
        obj.get("venue") and obj.get("horizon") in ("5m", "5M") and obj.get("agent") is None
    ):
        return "ranger"
    return _norm_agent(obj.get("by") or src)


def _norm_side(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("up", "buy_up", "yes", "long"):
        return "Up"
    if s in ("down", "buy_down", "no", "short"):
        return "Down"
    # "none", "flat", "neutral", "" → no vote
    return None


def _norm_asset(v):
    if v is None:
        return None
    s = str(v).strip().lower().replace("-usd", "").replace("usdt", "").replace("/", "")
    for a in ("btc", "eth", "sol", "xrp", "doge", "bnb", "hype"):
        if s == a or s.startswith(a):
            return a
    return s or None


def _norm_horizon(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("5m", "5min", "5"):
        return "5m"
    if s in ("15m", "15min", "15"):
        return "15m"
    if s in ("1h", "1hr", "60m", "60"):
        return "1h"
    if s in ("4h", "4hr", "240m", "240"):
        return "4h"
    return s or None


def _norm_phase(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    return s or None


def _ts(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        t = float(v)
        return t / 1000.0 if t > 1e12 else t
    s = str(v).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        pass
    try:
        from datetime import datetime
        ss = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(ss)
        return dt.timestamp()
    except Exception:
        return None


def parse_row(obj):
    if not isinstance(obj, dict):
        return None
    agent = infer_agent(obj)
    asset = _norm_asset(obj.get("asset") or obj.get("coin") or obj.get("symbol") or obj.get("mkt") or obj.get("market"))
    side = _norm_side(obj.get("side") or obj.get("bias") or obj.get("dir") or obj.get("direction") or obj.get("signal"))
    ts = _ts(obj.get("ts") or obj.get("ts_et") or obj.get("time") or obj.get("when"))
    # prefer unix window when present (Ranger)
    ws = obj.get("window_start_unix") or obj.get("window_start") or obj.get("ws") or obj.get("window")
    try:
        ws = float(ws) if ws is not None and not isinstance(ws, str) else _ts(ws)
    except Exception:
        ws = _ts(ws)
    p = obj.get("p") or obj.get("prob") or obj.get("confidence")
    try:
        p = float(p) if p is not None else None
    except Exception:
        p = None
    kind = _norm_horizon(obj.get("kind") or obj.get("horizon") or obj.get("tf") or obj.get("timeframe"))
    phase = _norm_phase(obj.get("phase"))
    return dict(
        agent=agent,
        asset=asset,
        side=side,
        ts=ts,
        window_start=ws,
        p=p,
        kind=kind,
        phase=phase,
        votes=obj.get("votes"),
        factors=obj.get("factors"),
        raw=obj,
    )


def load_feed(path=None):
    path = Path(path or DEFAULT_FEED)
    rows = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = parse_row(json.loads(line))
            except Exception:
                continue
            if rec and rec["asset"] and rec.get("agent"):
                rows.append(rec)
    return rows


def _is_scout_mid(rec):
    return rec.get("agent") == "scout" and (rec.get("phase") or "").lower() == "mid"


def _matches(rec, asset, window_start, now=None):
    if rec["asset"] != asset:
        return False
    if _is_scout_mid(rec):
        return False
    now = now or time.time()
    ag = rec.get("agent")
    kind = rec.get("kind")
    # Hunter has no 5m window; freshness only
    if ag == "hunter":
        ts = rec.get("ts") or rec.get("window_start")
        if ts is None:
            return False
        return (now - float(ts)) <= HUNTER_MAX_AGE_SEC
    if window_start is not None and rec.get("window_start") is not None:
        try:
            rws = float(rec["window_start"])
            tws = float(window_start)
            if abs(rws - tws) <= 2:
                return True
            # 15m Scout bar containing this 5m open
            if kind == "15m" and 0 <= tws - rws < 900:
                return True
        except Exception:
            pass
    ts = rec.get("ts") or rec.get("window_start")
    if ts is None:
        return False
    # If a window was requested, don't let a stale other-window line in on age alone
    # unless it has no window_start (shouldn't happen for scout/ranger often).
    if window_start is not None and rec.get("window_start") is not None:
        return False
    return (now - float(ts)) <= MAX_AGE_SEC


def _read(rec, agent=None, kind=None, side=None, p=None):
    return dict(
        agent=agent or rec.get("agent"),
        side=side if side is not None else rec.get("side"),
        p=p if p is not None else rec.get("p"),
        ts=rec.get("ts"),
        kind=kind or rec.get("kind"),
        window_start=rec.get("window_start"),
        phase=rec.get("phase"),
    )


def latest_matching(rows, asset, window_start=None, now=None):
    """Latest matching line per (agent, horizon), after dropping Scout mid-phase."""
    now = now or time.time()
    best = {}
    for rec in rows:
        if not _matches(rec, asset, window_start, now=now):
            continue
        key = (rec.get("agent") or "ta", rec.get("kind") or "")
        prev = best.get(key)
        score = rec.get("ts") or rec.get("window_start") or 0
        if prev is None or (prev.get("ts") or prev.get("window_start") or 0) <= score:
            best[key] = rec
    reads = _agent_reads(best)
    return reads, list(best.values())


def _agent_reads(best):
    """Collapse the latest per-agent lines into voting TA reads.

    Scout 5m and Scout 15m may each vote (phase=open, bias not none).
    Ranger votes only on 5m when bias is Up/Down.
    Hunter casts a single vote only when latest 1h and 4h agree.
    Factor/vote lists are not counted as separate votes (they inform the
    agent's official bias; bias=none means no vote).
    """
    reads = []
    # Scout
    for hor in ("5m", "15m"):
        rec = best.get(("scout", hor))
        if not rec:
            continue
        phase = (rec.get("phase") or "open").lower()
        if phase == "mid":
            continue
        if rec.get("side"):
            reads.append(_read(rec, agent="scout", kind=hor))
    # Ranger: 5m only
    rec = best.get(("ranger", "5m")) or best.get(("ranger", ""))
    if rec and rec.get("side") and (rec.get("kind") in (None, "5m", "")):
        reads.append(_read(rec, agent="ranger", kind="5m"))
    # Hunter: 1h and 4h must agree
    h1 = best.get(("hunter", "1h"))
    h4 = best.get(("hunter", "4h"))
    if h1 and h4 and h1.get("side") and h1.get("side") == h4.get("side"):
        p1, p4 = h1.get("p"), h4.get("p")
        try:
            p = min(x for x in (p1, p4) if x is not None)
        except ValueError:
            p = p1 or p4
        reads.append(_read(h1, agent="hunter", kind="1h+4h", side=h1["side"], p=p))
    return reads


def score(model_side, asset, window_start=None, feed_path=None, now=None, rows=None):
    """Return agreement dict. verdict is GO, NO_GO, or WAIT_TA.

    GO requires ALL of:
      - 0 opposing same-horizon votes (Scout phase=open and/or Ranger)
      - Hunter is not opposing (Hunter silent is OK; Hunter agreeing is OK)
    An agreeing same-horizon vote is not required. Silent Scout/Ranger, or
    Hunter-only, is GO as long as nothing opposes. Same-horizon for 5m markets
    means Scout 5m + Ranger 5m. Scout 15m is a different horizon and is not
    counted toward the same-horizon bar or as an opposing same-horizon vote.
    Filters (ask 0.25-0.65, 9bp) are applied by the scanner, not here.
    """
    model_side = _norm_side(model_side)
    asset = _norm_asset(asset)
    if rows is None:
        rows = load_feed(feed_path)
    reads, sources = latest_matching(rows, asset, window_start, now=now)
    n = len(reads)
    agree = [m for m in reads if m["side"] == model_side]
    disagree = [m for m in reads if m["side"] != model_side]
    n_agree = len(agree)
    agreement_score = (n_agree / n) if n else 0.0
    majority = n > 0 and n_agree > n / 2.0
    same_h = [m for m in reads if m.get("agent") in ("scout", "ranger") and (m.get("kind") or "5m") == "5m"]
    hunter = [m for m in reads if m.get("agent") == "hunter"]
    n_sh = len(same_h)
    n_sh_agree = sum(1 for m in same_h if m["side"] == model_side)
    n_sh_disagree = n_sh - n_sh_agree
    hunter_side = hunter[0]["side"] if hunter else None
    hunter_opposing = bool(hunter_side and model_side and hunter_side != model_side)
    reason = None
    if model_side is None:
        verdict = "WAIT_TA"
        reason = "no model side"
    elif n_sh_disagree > 0:
        verdict = "NO_GO"
        reason = f"opposing same-horizon vote ({n_sh_agree} agree / {n_sh_disagree} against of {n_sh})"
    elif hunter_opposing:
        verdict = "NO_GO"
        reason = f"Hunter opposes ({hunter_side} vs model {model_side})"
    else:
        verdict = "GO"
        reason = (f"{n_sh_agree} same-horizon vote(s) agree, none oppose; "
                  f"hunter={hunter_side or 'silent'} (agreeing vote not required)")

    def slim(m):
        return dict(
            agent=m["agent"],
            side=m["side"],
            p=m.get("p"),
            ts=m.get("ts"),
            kind=m.get("kind"),
            window_start=m.get("window_start"),
            phase=m.get("phase"),
        )

    return dict(
        model_side=model_side,
        asset=asset,
        n_ta=n,
        n_agree=n_agree,
        n_disagree=len(disagree),
        agreement_score=round(agreement_score, 3),
        majority=majority,
        verdict=verdict,
        reason=reason,
        n_same_horizon=n_sh,
        n_same_horizon_agree=n_sh_agree,
        n_same_horizon_disagree=n_sh_disagree,
        hunter_side=hunter_side,
        hunter_opposing=hunter_opposing,
        ta_reads=[slim(m) for m in reads],
        sources=sorted({(s.get("agent") or "ta") for s in sources}),
    )


if __name__ == "__main__":
    import pprint
    import sys
    asset = sys.argv[1] if len(sys.argv) > 1 else "btc"
    side = sys.argv[2] if len(sys.argv) > 2 else "Up"
    pprint.pp(score(side, asset))
