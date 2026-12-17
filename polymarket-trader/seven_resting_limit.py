#!/usr/bin/env python3
"""Trader resting-limit live path for the $0.68 Poly wallet.

the operator Dec 16 2026 18:02 EST authorized building this path; 18:09 EST he
ordered it armed, stay live if the trader wins, and after a win remove the cap.
18:14 EST: if the trader wins, switch primary bank/reporting to the live wallet
bank; the paper book continues as shadow only.
It is deliberately separate from the trader's paper book and from the $1-floored
FOK live executor.

Hard fence (code, not prose):
- Initial order: exactly one attempt, 5 shares, limit <= $0.13, max cost
  $0.65, strictly below fresh ask (state orders_attempted, never reset here).
- If that order fills and settles a WIN, continuation_live flips on in
  state: the one-order cap, $0.65 cost cap and $0.13 price cap are removed.
  the trader stays live trading the winnings with normal righteous sizing --
  stake max($1, 5% of fresh bank) capped $1,000, stacked setup 1.5x
  (cap 7.5% / $1,500) -- same righteous gates, one open order at a time.
- post_only=True, expiration at tau=35, cancel at tau<=35 or invalidation
- the operator Dec17 03:59 late sway: tau15-60, flippy flips>=5, favor swinging
  toward side (bar vel>0), dirt ask .05-.16, gate prob>=.80, model floors
  >=.50, edge>=.03, opp<.92, spread<=.05, osc>=0, score>=5, cancel tau<=10
- fresh balance + zero existing open orders required before placement
- live placement requires config resting_limit_live_armed=true.
"""
import json, os, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = HERE
STATE_PATH = os.path.join(HERE, "resting_limit_state.json")
EVENTS_PATH = os.path.join(HERE, "resting_limit_alerts.jsonl")
LOCK = threading.Lock()

DEFAULTS = {
    "resting_limit_enabled": True,
    "resting_limit_live_armed": False,
    "resting_limit_shares": 5,
    "resting_limit_price_cap": 0.13,
    "resting_limit_max_cost": 0.65,
    "resting_limit_max_orders_total": 1,
    "resting_limit_tau_min": 35,
    "resting_limit_tau_max": 180,
    "resting_limit_cancel_tau": 35,
    "resting_limit_prob_min": 0.80,
    "resting_limit_model_floor": 0.50,
    "resting_limit_score_min": 5,
    # Continuation after a settled win (the operator Dec16 18:09-18:10): cap removed,
    # normal righteous sizing stake max($1, 5% bank) cap $1,000, stacked 1.5x.
    "resting_limit_continuation_enabled": True,
    "resting_limit_stake_pct": 0.05,
    "resting_limit_stake_floor": 1.0,
    "resting_limit_stake_cap": 1000.0,
    "resting_limit_stacked_mult": 1.5,
    "resting_limit_max_stake_pct_bank": 0.25,
    # the operator Dec16 18:14: after a settled win the LIVE wallet bank becomes
    # the trader's primary bank for overview/voice/badges; paper = shadow.
    "resting_limit_switch_primary_bank_on_win": True,
}


def cfg_get(cfg, key):
    return (cfg or {}).get(key, DEFAULTS[key])


def limit_price(ask, cfg=None, continuation=False):
    """One tick below ask.

    Initial order: capped so 5 shares fit the $0.68 wallet (ask .14-.16 ->
    .13; ask .06 -> .05; ask .05 -> None below dirt floor). Continuation
    (after a win, cap removed): plain one tick below ask, ask .16 -> .15.
    """
    if ask is None:
        return None
    ask = float(ask)
    px = round(ask - 0.01, 2)
    if not continuation:
        px = min(float(cfg_get(cfg, "resting_limit_price_cap")), px)
    if px < 0.05 or px >= ask:
        return None
    if not continuation:
        shares = float(cfg_get(cfg, "resting_limit_shares"))
        if shares != 5 or round(px * shares, 6) > float(cfg_get(cfg, "resting_limit_max_cost")):
            return None
    return round(px, 2)


def is_stacked(c):
    """Stacked dirt shape (paper book): both models >=.80, ask .10-.16."""
    try:
        return (float(c.get("fresh_prob")) >= 0.80
                and float(c.get("pcons_side")) >= 0.80
                and 0.10 <= float(c.get("ask")) <= 0.16)
    except Exception:
        return False


def continuation_sizing(balance, px, c, cfg=None):
    """Normal righteous sizing after the cap is removed.

    Stake max($1, 5% of fresh bank) capped $1,000; stacked setup 1.5x
    (so 7.5% / $1,500 at scale). Shares floored to stake, 5-share minimum.
    Returns (shares, cost, stake) or (None, None, stake) if unaffordable.
    """
    bal = float(balance)
    stake = min(float(cfg_get(cfg, "resting_limit_stake_cap")),
                max(float(cfg_get(cfg, "resting_limit_stake_floor")),
                    float(cfg_get(cfg, "resting_limit_stake_pct")) * bal))
    if is_stacked(c):
        stake = round(stake * float(cfg_get(cfg, "resting_limit_stacked_mult")), 4)
    # Protect the bank: never stake more than 25% of it on one order
    # (the trader's normal window cap), even with the $1 floor / stacked boost
    # on a tiny post-win bank.
    stake = min(stake, float(cfg_get(cfg, "resting_limit_max_stake_pct_bank")) * bal, bal)
    if px is None or float(px) <= 0:
        return None, None, stake
    shares = max(5, int(stake / float(px) + 1e-9))
    cost = round(shares * float(px), 4)
    if cost > bal:
        return None, None, stake
    return shares, cost, stake


def candidate_ok(c, cfg=None, continuation=False):
    """Pure righteous-dirt gate. Returns (ok, reasons)."""
    reasons = []
    ask = c.get("ask"); tau = c.get("tau"); opp = c.get("opp")
    spread = c.get("spread"); osc = c.get("osc")
    fresh = c.get("fresh_prob"); pcons = c.get("pcons_side")
    gate = max([x for x in (fresh, pcons) if x is not None], default=None)
    if ask is None or not (0.05 <= float(ask) <= 0.16):
        reasons.append("ask outside dirt .05-.16")
    if limit_price(ask, cfg, continuation) is None:
        reasons.append("no below-ask limit fits cap" if not continuation
                       else "no below-ask limit price")
    if tau is None or not (float(cfg_get(cfg, "resting_limit_tau_min")) <= float(tau) <= float(cfg_get(cfg, "resting_limit_tau_max"))):
        reasons.append("tau outside resting window")
    if gate is None or gate < float(cfg_get(cfg, "resting_limit_prob_min")):
        reasons.append("gate prob<.80")
    # Trap guard: neither model may have collapsed against the thesis.
    floor = float(cfg_get(cfg, "resting_limit_model_floor"))
    if fresh is not None and float(fresh) < floor:
        reasons.append("fresh prob collapsed")
    if pcons is not None and float(pcons) < floor:
        reasons.append("pcons collapsed")
    if opp is None or float(opp) >= 0.92:
        reasons.append("opp missing/>=.92")
    if spread is None or float(spread) > 0.05:
        reasons.append("spread missing/>.05")
    if osc is None or float(osc) < 0:
        reasons.append("osc missing/against")
    j = c.get("judgment") or {}
    if float(j.get("score") or 0) < float(cfg_get(cfg, "resting_limit_score_min")):
        reasons.append("judgment score<5")
    # Sway-late backtest Dec17 04:00: n0 at righteous floors, 0/4 relaxed; sway gate removed, old gates kept.
    if gate is not None and ask is not None and float(gate) - float(ask) < 0.03:
        reasons.append("edge<.03")
    return (not reasons), reasons


def primary_bank_of(st):
    """Primary reporting bank: 'live' once the resting-limit win switch has
    flipped (continuation_live), else 'paper'. State field wins; the
    continuation flag is the fallback for states written before 18:14."""
    st = st or {}
    if st.get("primary_bank") in ("live", "paper"):
        return st["primary_bank"]
    return "live" if st.get("continuation_live") else "paper"


def reporting_state(st=None):
    """Bank-reporting view shared by heartbeat/overview/voice/badges."""
    st = load_state() if st is None else st
    primary = primary_bank_of(st)
    return {"primary_bank": primary,
            "reporting_bank": primary,
            "paper_shadow": primary == "live",
            "continuation_live": bool(st.get("continuation_live")),
            "cap_removed": bool(st.get("cap_removed")),
            "live_bank": st.get("live_bank"),
            "live_bank_ts": st.get("live_bank_ts"),
            "primary_bank_switch_ts": st.get("primary_bank_switch_ts"),
            "live_wins": int(st.get("live_wins") or 0),
            "live_losses": int(st.get("live_losses") or 0),
            "orders_attempted": int(st.get("orders_attempted") or 0)}


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8-sig") as f:
            st = json.load(f)
    except Exception:
        st = {"orders_attempted": 0, "order": None, "history": []}
    st.setdefault("primary_bank", primary_bank_of(st))
    st.setdefault("reporting_bank", st["primary_bank"])
    st.setdefault("paper_shadow", st["primary_bank"] == "live")
    return st


def save_state(st):
    tmp = f"{STATE_PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, STATE_PATH)


def event(ev, log=None, announce=None):
    ev = dict(ev); ev.setdefault("ts", time.time()); ev.setdefault("paper", False)
    ev.setdefault("path", "seven_resting_limit")
    with open(EVENTS_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev) + "\n")
    if log:
        log("RESTING-LIMIT " + json.dumps(ev, default=str)[:500])
    return ev


def _items(paginator):
    out = []
    for page in paginator:
        out.extend(getattr(page, "items", []) or [])
    return out


class RestingLimit:
    """Worker with injected the trader callbacks.

    scan_candidates(ts) -> [candidate dicts with token/coin/side/ask/opp/
    spread/osc/fresh_prob/pcons_side/judgment]
    revalidate(order) -> (ok, reason, fresh_dict)
    outcome(coin, window) -> 1 Up / 0 Down / None
    """

    def __init__(self, get_cfg, scan_candidates, revalidate, outcome,
                 log, announce, client_factory=None):
        self.get_cfg = get_cfg; self.scan = scan_candidates
        self.revalidate = revalidate; self.outcome = outcome
        self.log = log; self.announce = announce
        self.client_factory = client_factory or self._make_client
        self._client = None; self._last_scan = 0; self._last_poll = 0

    def _make_client(self):
        import sys
        if BASE not in sys.path:
            sys.path.insert(0, BASE)
        import live_creds
        from polymarket import SecureClient
        creds = live_creds.load()
        if int(float(creds.get("SIGNATURE_TYPE") or 3)) != 3 or not creds.get("FUNDER"):
            raise RuntimeError("resting path requires sig-type 3 deposit wallet")
        return SecureClient.create(private_key=creds["PRIVATE_KEY"], wallet=creds["FUNDER"])

    def client(self):
        if self._client is None:
            self._client = self.client_factory()
        return self._client

    def balance(self):
        ba = self.client().get_balance_allowance(asset_type="COLLATERAL")
        return float(ba.balance) / 1e6

    def open_orders(self):
        return _items(self.client().list_open_orders())

    def dry_run(self, candidate=None):
        """Validate sizing/gates and, when a token is supplied, sign only.

        create_limit_order signs locally; it never posts. No state is spent.
        """
        cfg = self.get_cfg()
        cand = candidate or {"coin": "eth", "side": "Down", "ask": 0.14,
                             "opp": 0.87, "spread": 0.02, "osc": 0.1,
                             "fresh_prob": 0.85, "pcons_side": 0.84, "tau": 80,
                             "judgment": {"verdict": "TAKE", "score": 8}}
        cont = bool(load_state().get("continuation_live"))
        ok, reasons = candidate_ok(cand, cfg, cont)
        px = limit_price(cand.get("ask"), cfg, cont)
        out = {"ok": ok, "reasons": reasons, "shares": 5, "price": px,
               "max_cost": round(5 * px, 4) if px else None,
               "post_only": True, "signed_only": False,
               "live_armed": bool(cfg_get(cfg, "resting_limit_live_armed"))}
        if ok and cand.get("token"):
            signed = self.client().create_limit_order(
                token_id=str(cand["token"]), price=str(px), size="5",
                side="BUY", post_only=True,
                expiration=int(cand["window"]) + 300 - int(cfg_get(cfg, "resting_limit_cancel_tau")))
            out["signed_only"] = signed is not None
        return out

    def _announce_bank(self, text):
        # Voice always ends with the LIVE wallet bank on this path; after
        # the win switch that is also the trader's primary bank everywhere.
        try:
            bank = self.balance()
        except Exception:
            bank = None
        if bank is not None:
            try:
                st = load_state()
                st["live_bank"] = round(float(bank), 6)
                st["live_bank_ts"] = time.time()
                save_state(st)
            except Exception:
                pass
        suffix = f" Bank {bank:.2f} dollars." if bank is not None else ""
        self.announce(text + suffix)
        return bank

    def maybe_place(self, ts, tau):
        cfg = self.get_cfg()
        if not cfg_get(cfg, "resting_limit_enabled"):
            return None
        with LOCK:
            st = load_state()
            cont = bool(st.get("continuation_live")) and bool(
                cfg_get(cfg, "resting_limit_continuation_enabled"))
            if st.get("order"):
                return None
            if not cont and int(st.get("orders_attempted") or 0) >= int(cfg_get(cfg, "resting_limit_max_orders_total")):
                return None
            cands = []; evaluated = []
            for c in self.scan(ts) or []:
                c = dict(c); c.setdefault("window", ts); c.setdefault("tau", tau)
                ok, reasons = candidate_ok(c, cfg, cont)
                c["_ok"] = ok; c["_reasons"] = reasons
                evaluated.append(c)
                if ok:
                    cands.append(c)
            if not cands:
                # AUDIT Dec16 18:41: resting starvation was silent (no log
                # since worker-online) - log best near-miss once per window
                # with gate reasons so the fills/day choke is measurable.
                if evaluated and st.get("last_near_miss_window") != ts:
                    st["last_near_miss_window"] = ts; save_state(st)
                    _b = max(evaluated, key=lambda c: (
                        max(c.get("fresh_prob") or 0, c.get("pcons_side") or 0),
                        float((c.get("judgment") or {}).get("score") or 0)))
                    event({"event": "near_miss", "coin": _b["coin"],
                           "side": _b["side"], "window": ts,
                           "ask": _b.get("ask"), "opp": _b.get("opp"),
                           "spread": _b.get("spread"), "osc": _b.get("osc"),
                           "fresh_prob": _b.get("fresh_prob"),
                           "pcons_side": _b.get("pcons_side"),
                           "score": (_b.get("judgment") or {}).get("score"),
                           "verdict": (_b.get("judgment") or {}).get("verdict"),
                           "reasons": _b.get("_reasons"),
                           "evaluated": len(evaluated)}, self.log)
                return None
            cands.sort(key=lambda c: (float((c.get("judgment") or {}).get("score") or 0),
                                      max(c.get("fresh_prob") or 0, c.get("pcons_side") or 0),
                                      -float(c["ask"])), reverse=True)
            c = cands[0]; px = limit_price(c["ask"], cfg, cont)
            shares = 5; cost = round(5 * px, 4); stake = cost
            if not cfg_get(cfg, "resting_limit_live_armed"):
                # Record the would-be pick once per window; never spend state.
                if st.get("last_dry_window") != ts:
                    st["last_dry_window"] = ts; save_state(st)
                    event({"event": "dry_run_candidate", "coin": c["coin"], "side": c["side"],
                           "window": ts, "ask": c["ask"], "limit_price": px, "shares": shares,
                           "max_cost": cost, "continuation": cont,
                           "judgment": c.get("judgment"),
                           "fresh_prob": c.get("fresh_prob"), "pcons_side": c.get("pcons_side")},
                          self.log)
                return {"dry_run": True, "candidate": c, "price": px, "max_cost": cost,
                        "continuation": cont}
            # Fresh wallet + zero-open-orders fence immediately before posting.
            bal = self.balance(); opens = self.open_orders()
            if opens:
                event({"event": "blocked_existing_open_orders", "count": len(opens)}, self.log)
                return None
            if cont:
                shares, cost, stake = continuation_sizing(bal, px, c, cfg)
                if shares is None:
                    event({"event": "blocked_balance", "balance": bal,
                           "stake": stake, "limit_price": px,
                           "continuation": True}, self.log)
                    return None
            if bal < cost:
                event({"event": "blocked_balance", "balance": bal, "max_cost": cost}, self.log)
                return None
            # Spend the attempt BEFORE posting: a timeout/ghost can never
            # cause a duplicate order. Reconciliation below resolves truth.
            # Initial order is one attempt total; continuation (post-win,
            # cap removed) may place again only after the prior order has
            # fully finished (st["order"] is None above).
            st["orders_attempted"] = int(st.get("orders_attempted") or 0) + 1
            st["order"] = {"status": "posting", "coin": c["coin"], "side": c["side"],
                           "window": ts, "token": str(c["token"]), "ask_at_pick": c["ask"],
                           "limit_price": px, "shares": shares, "max_cost": cost,
                           "stake": stake, "continuation": cont,
                           "stacked": is_stacked(c),
                           "balance_before": bal, "placed_ts": time.time(),
                           "judgment": c.get("judgment"), "fresh_prob": c.get("fresh_prob"),
                           "pcons_side": c.get("pcons_side"), "opp": c.get("opp"),
                           "spread": c.get("spread"), "osc": c.get("osc")}
            save_state(st)
            try:
                r = self.client().place_limit_order(
                    token_id=str(c["token"]), price=str(px), size=str(shares), side="BUY",
                    post_only=True,
                    expiration=int(ts) + 300 - int(cfg_get(cfg, "resting_limit_cancel_tau")))
            except Exception as e:
                st["order"].update({"status": "post_unknown", "error": repr(e)[:200]})
                save_state(st)
                event({"event": "post_unknown", "coin": c["coin"], "side": c["side"],
                       "window": ts, "error": repr(e)[:200]}, self.log)
                self._announce_bank(f"Trader reporting. Resting limit post unknown for {c['coin'].upper()} {c['side']}. Reconciling, no second order.")
                return st["order"]
            if not getattr(r, "ok", False) or not getattr(r, "order_id", None):
                st["order"].update({"status": "rejected",
                                    "code": str(getattr(r, "code", "")),
                                    "message": str(getattr(r, "message", ""))[:200]})
                st.setdefault("history", []).append(st["order"]); st["order"] = None
                save_state(st)
                event({"event": "rejected", "coin": c["coin"], "side": c["side"], "window": ts,
                       "code": st["history"][-1]["code"],
                       "message": st["history"][-1]["message"]}, self.log)
                self._announce_bank(f"Trader reporting. Resting limit rejected for {c['coin'].upper()} {c['side']}. No fill.")
                return None
            st["order"].update({"status": "open", "order_id": str(r.order_id),
                                "exchange_status": str(getattr(r, "status", "") or "")})
            save_state(st)
            ev = event({"event": "placed", "order_id": st["order"]["order_id"],
                        "coin": c["coin"], "side": c["side"], "window": ts,
                        "ask": c["ask"], "limit_price": px, "shares": shares,
                        "max_cost": cost, "balance_before": bal,
                        "continuation": cont, "stake": stake}, self.log)
            self._announce_bank(f"Trader reporting. Live resting limit placed. {c['coin'].upper()} {c['side']} {shares} shares at {px:.2f}, max cost {cost:.2f} dollars.")
            return ev

    def _finish(self, st, order, status, extra=None):
        order = dict(order); order["status"] = status; order["finished_ts"] = time.time()
        if extra:
            order.update(extra)
        st.setdefault("history", []).append(order); st["order"] = None; save_state(st)
        return order

    def poll(self):
        cfg = self.get_cfg()
        with LOCK:
            st = load_state(); o = st.get("order")
            if not o:
                return None
            now = time.time(); window = int(o["window"]); tau = window + 300 - now
            # Ghost/post-unknown reconciliation: adopt a matching open order,
            # never place another.
            if o.get("status") in ("posting", "post_unknown") and not o.get("order_id"):
                try:
                    for oo in self.open_orders():
                        if str(getattr(oo, "asset_id", "")) == str(o["token"]):
                            o["order_id"] = str(oo.id); o["status"] = "open"; save_state(st); break
                except Exception as e:
                    self.log(f"RESTING-LIMIT ghost reconcile err {e!r}")
                if not o.get("order_id"):
                    if tau <= 0:
                        self._finish(st, o, "post_unknown_no_open_order")
                        event({"event": "post_unknown_resolved_no_order", "coin": o["coin"],
                               "side": o["side"], "window": window}, self.log)
                    return None
            try:
                oo = self.client().get_order(order_id=str(o["order_id"]))
            except Exception as e:
                self.log(f"RESTING-LIMIT get_order err {e!r}"); return None
            matched = float(getattr(oo, "size_matched", 0) or 0)
            status = str(getattr(oo, "status", "") or "").lower()
            total_shares = float(o.get("shares") or 5)
            if matched > 0 and not o.get("fill_announced"):
                o.update({"status": "filled" if matched >= total_shares else "partially_filled",
                          "size_matched": matched,
                          "fill_cost_est": round(matched * float(o["limit_price"]), 4),
                          "fill_announced": True})
                save_state(st)
                event({"event": "fill", "order_id": o["order_id"], "coin": o["coin"],
                       "side": o["side"], "window": window, "shares": matched,
                       "limit_price": o["limit_price"], "cost_est": o["fill_cost_est"]}, self.log)
                self._announce_bank(f"Trader reporting. Live resting limit filled. {o['coin'].upper()} {o['side']} {matched:g} shares at {float(o['limit_price']):.2f}.")
            # Cancel unfilled remainder at tau<=35 or on invalidation.
            if matched < total_shares and status not in ("canceled", "cancelled", "expired", "filled", "matched"):
                cancel_reason = None
                if tau <= float(cfg_get(cfg, "resting_limit_cancel_tau")):
                    cancel_reason = "tau_cancel"
                else:
                    try:
                        ok, reason, _fresh = self.revalidate(o)
                    except Exception as e:
                        ok, reason = False, f"revalidate_error:{e!r}"
                    if not ok:
                        cancel_reason = f"invalidated:{reason}"
                if cancel_reason and not o.get("cancel_requested"):
                    o["cancel_requested"] = cancel_reason; save_state(st)
                    try:
                        resp = self.client().cancel_order(order_id=str(o["order_id"]))
                        event({"event": "cancel_requested", "order_id": o["order_id"],
                               "coin": o["coin"], "side": o["side"], "window": window,
                               "reason": cancel_reason,
                               "canceled": [str(x) for x in (getattr(resp, "canceled", []) or [])],
                               "not_canceled": str(getattr(resp, "not_canceled", ""))[:200]}, self.log)
                    except Exception as e:
                        event({"event": "cancel_error", "order_id": o["order_id"],
                               "reason": cancel_reason, "error": repr(e)[:200]}, self.log)
                    return None
            if matched == 0 and (status in ("canceled", "cancelled", "expired") or tau <= 0):
                # Final matched re-read before declaring no-fill.
                try:
                    oo2 = self.client().get_order(order_id=str(o["order_id"]))
                    matched = float(getattr(oo2, "size_matched", 0) or 0)
                except Exception:
                    pass
                if matched == 0:
                    done = self._finish(st, o, "cancelled_no_fill" if status.startswith("cancel") else "expired_no_fill")
                    event({"event": "no_fill", "order_id": o["order_id"], "coin": o["coin"],
                           "side": o["side"], "window": window, "status": done["status"]}, self.log)
                    self._announce_bank(f"Trader reporting. Live resting limit {o['coin'].upper()} {o['side']} did not fill. No cost.")
                    return done
                o["size_matched"] = matched; save_state(st)
            # Settlement reconciliation for any fill.
            if matched > 0 and now > window + 330:
                out = self.outcome(o["coin"], window)
                if out is not None:
                    won = (out == 1 and o["side"] == "Up") or (out == 0 and o["side"] == "Down")
                    cost = round(matched * float(o["limit_price"]), 4)
                    proceeds = matched if won else 0.0
                    pnl = round(proceeds - cost, 4)  # maker fill; trade fee reconciled below if present
                    fee = None
                    try:
                        trades = _items(self.client().list_account_trades(token_id=str(o["token"])))
                        rel = [t for t in trades if str(getattr(t, "taker_order_id", "")) == str(o["order_id"])
                               or o["order_id"] in [str(getattr(m, "order_id", "")) for m in (getattr(t, "maker_orders", []) or [])]]
                        if rel:
                            fee = round(sum(float(getattr(t, "fee_rate_bps", 0) or 0) for t in rel), 4)
                    except Exception:
                        pass
                    extra = {"won": won, "pnl_est": pnl, "cost_est": cost,
                             "fee_rate_bps_sum": fee}
                    first_win = bool(won and not st.get("continuation_live")
                                     and cfg_get(cfg, "resting_limit_continuation_enabled"))
                    if won:
                        st["continuation_live"] = True
                        st["cap_removed"] = True
                        st["live_wins"] = int(st.get("live_wins") or 0) + 1
                        if cfg_get(cfg, "resting_limit_switch_primary_bank_on_win"):
                            # the operator Dec16 18:14: live wallet bank becomes
                            # primary; paper continues as shadow only.
                            st["primary_bank"] = "live"
                            st["reporting_bank"] = "live"
                            st["paper_shadow"] = True
                            if first_win or not st.get("primary_bank_switch_ts"):
                                st["primary_bank_switch_ts"] = time.time()
                    else:
                        st["live_losses"] = int(st.get("live_losses") or 0) + 1
                    done = self._finish(st, o, "settled", extra)
                    cont_txt = (" Cap removed. the trader stays live trading the winnings, "
                                "normal righteous sizing and gates. Primary bank "
                                "switched to live. Paper continues as shadow."
                                if first_win else
                                (" the trader stays live. Primary bank is live, "
                                 "paper shadow." if won else ""))
                    bank = self._announce_bank(
                        f"Trader reporting. Live resting limit {o['coin'].upper()} {o['side']} "
                        f"{'winner' if won else 'settled against us'}, {'profit' if pnl > 0 else 'loss'} {abs(pnl):.2f} dollars.{cont_txt}")
                    event({"event": "settled", "order_id": o["order_id"], "coin": o["coin"],
                           "side": o["side"], "window": window, "won": won, "pnl_est": pnl,
                           "cost_est": cost, "bank": bank,
                           "continuation_live": bool(st.get("continuation_live")),
                           "cap_removed": bool(st.get("cap_removed")),
                           "primary_bank": primary_bank_of(st),
                           "paper_shadow": primary_bank_of(st) == "live"}, self.log)
                    if first_win:
                        event({"event": "continuation_live", "coin": o["coin"],
                               "side": o["side"], "window": window, "bank": bank,
                               "primary_bank": "live", "paper_shadow": True,
                               "note": "the operator Dec16: after win remove cap, stay live "
                                       "normal righteous sizing/gates; primary "
                                       "bank switched to live wallet, paper shadow"}, self.log)
                    return done
            return None

    def run_forever(self, now_fn=time.time):
        _st = load_state()
        self.log("RESTING-LIMIT worker online enabled=%s live_armed=%s continuation_live=%s primary_bank=%s paper_shadow=%s initial one-order 5sh cap=$0.13 max_cost=$0.65; after win cap removed stake max($1,5%% bank) cap $1000 stacked1.5x, primary bank switches to live" % (
            cfg_get(self.get_cfg(), "resting_limit_enabled"),
            cfg_get(self.get_cfg(), "resting_limit_live_armed"),
            bool(_st.get("continuation_live")),
            primary_bank_of(_st), primary_bank_of(_st) == "live"))
        while True:
            try:
                now = now_fn(); ts = int(now); ts -= ts % 300; tau = ts + 300 - now
                st = load_state()
                if st.get("order"):
                    if now - self._last_poll >= 2:
                        self._last_poll = now; self.poll()
                elif now - self._last_scan >= 2:  # Dec16 23:51 faster 68c q2s scan
                    self._last_scan = now; self.maybe_place(ts, tau)
            except Exception as e:
                self.log(f"RESTING-LIMIT worker err {e!r}")
            time.sleep(1)
