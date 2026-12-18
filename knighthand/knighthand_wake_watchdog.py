"""KnightHand 1-second wake watchdog . Detects/alerts/wakes only.
Existing KnightHandTraderWatchdog remains sole restarter unless it is dead.
the operator Dec17 2026: silent mode except wake triggers.
"""
import json, os, subprocess, sys, time, uuid

DIR = os.environ.get("KNIGHTHAND_TRADER_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","polymarket-trader")
HB = os.path.join(DIR, "bill_heartbeat.json")
LEARN = os.path.join(DIR, "bill_learning.json")
ALERTS = os.path.join(DIR, "bill_alerts.jsonl")
STATE = os.path.join(DIR, "knighthand_wake_state.json")
WAKE = os.path.join(DIR, "knighthand_wake_alert.json")
WAKE_LOG = os.path.join(DIR, "knighthand_wake_alerts.jsonl")
TEST_FLAG = os.path.join(DIR, "knighthand_wake_test.flag")
NO_WINDOW = 0x08000000

HB_STALE_S = 45
LOOP_AGE_S = 60
SCANS_FROZEN_S = 60
LEARN_REVIEW_LAPSE_S = 75 * 60
LEARN_STALE_S = 2 * 3600
NO_TRADE_S = 30 * 60
COOLDOWN_S = 15 * 60
STARTUP_GRACE_S = 600
RESTART_COOLDOWN_S = 600

def read_json(path):
    with open(path, encoding="utf-8", errors="ignore") as f:
        return json.load(f)

def read_json_retry(path, attempts=6, delay=0.25):
    # Dec17 16:37 EST repair: heartbeat is os.replace()d q2s; a 1s reader
    # landing in the replace instant gets PermissionError(13) though the
    # file/trader are healthy (false freeze wakes x3 Dec17). Retry briefly
    # before declaring missing/corrupt; genuine stale still trips 45s.
    last = None
    for _ in range(attempts):
        try:
            return read_json(path)
        except Exception as e:
            last = e
            time.sleep(delay)
    raise last

def atomic_write(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)

def voice(text):
    try:
        safe = text.replace("'", "")[:180]
        ps = ("Add-Type -AssemblyName System.Speech;"
              "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;$s.Rate=1;"
              f"$s.Speak('{safe}')")
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                         creationflags=NO_WINDOW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass

def proc_snapshot():
    """Trader / existing-watchdog / KnightHand app presence. {} on failure."""
    ps = r"""
$procs = Get-CimInstance Win32_Process
$trader = @($procs | Where-Object {$_.CommandLine -match 'trader_hidden|bill_bet_hand'}).Count
$wd = @($procs | Where-Object {$_.CommandLine -match 'watchdog_hidden|trader_watchdog'}).Count
$app = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {$_.ProcessName -match 'KnightHand|electron'})
$appAlive = $app.Count
$appResp = @($app | Where-Object {$_.Responding}).Count
@{trader=$trader; watchdog=$wd; app=$appAlive; app_responding=$appResp} | ConvertTo-Json -Compress
"""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                           text=True, timeout=25, creationflags=NO_WINDOW)
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {}

def init_last_fill():
    try:
        size = os.path.getsize(ALERTS)
        with open(ALERTS, "rb") as f:
            f.seek(max(0, size - 524288))
            data = f.read().decode("utf-8", "ignore")
        last = None
        for line in data.splitlines():
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("event") == "fill" and e.get("paper") is False and e.get("ts"):
                last = max(last or 0, float(e["ts"]))
        if last:
            return last, size
        return os.path.getmtime(ALERTS), size
    except Exception:
        return time.time(), 0

def main():
    # single instance
    try:
        import ctypes
        mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "KnightHandWakeWatchdog")
        if ctypes.windll.kernel32.GetLastError() == 183:
            return
    except Exception:
        mutex = None
    start = time.time()
    checks = 0
    last_fill_ts, alerts_offset = init_last_fill()
    last_scans, scans_since = None, time.time()
    active, last_wake = {}, {}
    procs, procs_ts = {}, 0
    learn, learn_ts, learn_err = {}, 0, None
    last_restart = 0
    hb = {}
    while True:
        t0 = time.time()
        checks += 1
        now = t0
        cond = {}  # type -> detail
        # --- heartbeat / freeze ---
        try:
            hb = read_json_retry(HB)
            age = now - float(hb.get("ts") or 0)
            loop_age = float(hb.get("loop_age_s") or 0)
            scans = hb.get("scans")
            if scans != last_scans:
                last_scans, scans_since = scans, now
            scans_frozen = now - scans_since
            if age > HB_STALE_S or loop_age > LOOP_AGE_S:
                cond["heartbeat_stale"] = f"heartbeat age {age:.0f}s loop_age {loop_age:.0f}s scans {scans}"
            if scans_frozen > SCANS_FROZEN_S and age > 10:
                cond["freeze"] = f"scans frozen at {scans} for {scans_frozen:.0f}s"
        except Exception as e:
            age, loop_age, scans_frozen = None, None, None
            cond["heartbeat_stale"] = f"heartbeat unreadable: {e!r}"
            cond["freeze"] = "heartbeat file missing/corrupt"
        # --- processes (every 15s) ---
        if now - procs_ts >= 15:
            snap = proc_snapshot()
            if snap:
                procs, procs_ts = snap, now
        if procs:
            if procs.get("trader", 1) == 0:
                cond["freeze"] = (cond.get("freeze", "") + " trader process missing").strip()
            if procs.get("app", 1) > 0 and procs.get("app_responding", 1) == 0:
                cond["freeze"] = (cond.get("freeze", "") + " KnightHand app not responding").strip()
        # --- alerts tail: fills ---
        try:
            size = os.path.getsize(ALERTS)
            if size < alerts_offset:
                alerts_offset = 0
            if size > alerts_offset:
                with open(ALERTS, "rb") as f:
                    f.seek(alerts_offset)
                    chunk = f.read().decode("utf-8", "ignore")
                alerts_offset = size
                for line in chunk.splitlines():
                    try:
                        e = json.loads(line)
                    except Exception:
                        continue
                    if e.get("event") == "fill" and e.get("paper") is False and e.get("ts"):
                        last_fill_ts = max(last_fill_ts, float(e["ts"]))
        except Exception:
            pass
        if now - last_fill_ts > NO_TRADE_S and now - start > 60:
            cond["no_trade"] = f"no live fill for {(now-last_fill_ts)/60:.0f} min"
        # --- learning (every 10s) ---
        if now - learn_ts >= 10:
            learn_ts = now
            try:
                learn = read_json_retry(LEARN)
                learn_err = None
            except Exception as e:
                learn, learn_err = {}, repr(e)
        if now - start > STARTUP_GRACE_S:
            if learn_err:
                cond["learning_lapse"] = f"learning file missing/corrupt: {learn_err}"
            elif learn:
                updated = float(learn.get("updated_ts") or 0)
                review = float(learn.get("last_review_ts") or 0)
                settled = len(learn.get("settled_ids") or [])
                at_review = int(learn.get("last_review_settled") or 0)
                if updated and now - updated > LEARN_STALE_S:
                    cond["learning_lapse"] = f"learning stale {(now-updated)/60:.0f} min"
                elif review and now - review > LEARN_REVIEW_LAPSE_S and settled > at_review:
                    cond["learning_lapse"] = (f"no learning review for {(now-review)/60:.0f} min "
                                               f"with {settled-at_review} settles since")
        # --- test flag ---
        if os.path.exists(TEST_FLAG):
            cond["test"] = "watchdog test trigger (flag file)"
        # --- episode / cooldown / wake ---
        for typ in list(active):
            if typ not in cond:
                del active[typ]
        for typ, detail in cond.items():
            if typ in active:
                continue
            active[typ] = now
            if now - last_wake.get(typ, 0) < COOLDOWN_S:
                continue
            last_wake[typ] = now
            restarted = False
            # Restart only if existing watchdog is dead; it stays sole restarter otherwise.
            trader_down = procs.get("trader", 1) == 0 or "heartbeat_stale" in cond
            if typ in ("freeze", "heartbeat_stale") and trader_down \
                    and procs.get("watchdog", 1) == 0 \
                    and now - last_restart > RESTART_COOLDOWN_S:
                try:
                    subprocess.run(["schtasks", "/Run", "/TN", "BillBetHand"], capture_output=True,
                                   timeout=20, creationflags=NO_WINDOW)
                    last_restart, restarted = now, True
                except Exception:
                    pass
            alert = {
                "id": uuid.uuid4().hex, "ts": now, "type": typ, "detail": detail,
                "bank": hb.get("bank"), "wins": hb.get("wins"), "losses": hb.get("losses"),
                "open": hb.get("open"), "scans": hb.get("scans"),
                "live_blocked": hb.get("live_blocked"),
                "last_fill_ts": last_fill_ts,
                "last_review_ts": (learn or {}).get("last_review_ts"),
                "procs": procs, "restarted_trader": restarted, "host": "DESKTOP-RS3ICOK",
            }
            try:
                atomic_write(WAKE, alert)
                with open(WAKE_LOG, "a", encoding="utf-8") as f:
                    f.write(json.dumps(alert) + "\n")
            except Exception:
                pass
            if typ != "test":
                voice(f"KnightHand watchdog. {typ.replace('_', ' ')}. {detail}. "
                      f"Bank {hb.get('bank')} dollars.")
        # --- state every second ---
        try:
            atomic_write(STATE, {
                "last_check": now, "checks": checks, "started": start,
                "heartbeat_age_s": age, "loop_age_s": loop_age, "scans": hb.get("scans"),
                "bank": hb.get("bank"), "wins": hb.get("wins"), "losses": hb.get("losses"),
                "open": hb.get("open"), "live_blocked": hb.get("live_blocked"),
                "last_fill_ts": last_fill_ts,
                "last_review_ts": (learn or {}).get("last_review_ts"),
                "learning_updated_ts": (learn or {}).get("updated_ts"),
                "conditions": cond, "active": active, "last_wake": last_wake,
                "procs": procs, "thresholds": {
                    "hb_stale_s": HB_STALE_S, "loop_age_s": LOOP_AGE_S,
                    "scans_frozen_s": SCANS_FROZEN_S,
                    "learn_review_lapse_s": LEARN_REVIEW_LAPSE_S,
                    "learn_stale_s": LEARN_STALE_S, "no_trade_s": NO_TRADE_S,
                    "cooldown_s": COOLDOWN_S, "startup_grace_s": STARTUP_GRACE_S},
            })
        except Exception:
            pass
        time.sleep(max(0.05, 1.0 - (time.time() - t0)))

if __name__ == "__main__":
    main()
