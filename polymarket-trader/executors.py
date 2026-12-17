#!/usr/bin/env python3
"""Live market-order executor (FOK-style via polymarket-client).

Only constructed in live mode (live_enabled=true, the default) after
credentials load successfully. Paper mode and the no-credentials
fail-safe never touch this.
Each intent: {token, shares, limit, ...}. Buys at market with the intent's
limit as worst-price guard where the SDK supports it; result dicts carry
ok/shares/order_id so callers can verify real fills before announcing.
"""
import live_creds

class LiveExecutor:
    def __init__(self, creds, books_fn=None):
        self.creds = creds
        self.books_fn = books_fn
        self.new = live_creds.make_secure_client(creds)

    def execute(self, intents):
        results = []
        for i in intents or []:
            try:
                shares = float(i.get("shares") or 0)
                limit = float(i.get("limit") or 0)
                r = self.new.place_market_order(
                    token_id=str(i["token"]), side="BUY",
                    shares=str(shares),
                    max_price=str(limit) if limit else None,
                    order_type="FOK")
                ok = bool(getattr(r, "ok", False) and getattr(r, "order_id", None))
                results.append({"ok": ok, "order_id": getattr(r, "order_id", None),
                                "shares": shares if ok else 0,
                                "making_amount": getattr(r, "making_amount", None),
                                "taking_amount": getattr(r, "taking_amount", None),
                                "raw": str(r)[:300]})
            except TypeError:
                # Older/newer SDK signature drift: retry minimal kwargs once.
                try:
                    r = self.new.place_market_order(
                        token_id=str(i["token"]), side="BUY",
                        shares=str(i.get("shares")))
                    ok = bool(getattr(r, "ok", False) and getattr(r, "order_id", None))
                    results.append({"ok": ok, "order_id": getattr(r, "order_id", None),
                                    "shares": float(i.get("shares") or 0) if ok else 0,
                                    "raw": str(r)[:300]})
                except Exception as e:
                    results.append({"ok": False, "shares": 0, "error": repr(e)[:300]})
            except Exception as e:
                results.append({"ok": False, "shares": 0, "error": repr(e)[:300]})
        return results
