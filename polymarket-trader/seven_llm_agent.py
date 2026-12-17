#!/usr/bin/env python3
"""7 LLM Polymarket 5m agents. One specialist per coin.
Binance history profile + live chart features + Tickwise bar motion -> Nous LLM p_up.
LiveExecutor FOK market orders, stake max($1,5% wallet). Persistent learning ledger.
"""
import os,sys,json,time,math,threading,statistics,requests,subprocess,queue,re,shutil
from concurrent.futures import ThreadPoolExecutor
HERE=os.path.dirname(os.path.abspath(__file__)); BASE=HERE
sys.path.insert(0,HERE)
import live_creds, executors
COINS=["btc","eth","sol","xrp","doge","bnb","hype"]
MODELS={c:"upstage/solar-mini-4-5:free" for c in COINS}  # only free model; accounts have no credits for paid
FALLBACK=["upstage/solar-mini-4-5:free"]
S=requests.Session(); S.headers.update({"User-Agent":"seven-llm/1.0"})
CLOCK_OFFSET=[0.0]  # Polymarket CLOB server time minus local, seconds
def synced_now():return time.time()+CLOCK_OFFSET[0]
def sync_clock():
 try:
  t0=time.time();r=S.get("https://clob.polymarket.com/time",timeout=5);t1=time.time()
  srv=float(r.json() if isinstance(r.json(),(int,float)) else r.json().get("time",r.json().get("timestamp",0)))
  if srv>1e12:srv/=1000.0
  if srv>0:
   CLOCK_OFFSET[0]=srv-(t0+t1)/2;log(f"clock sync CLOB offset {CLOCK_OFFSET[0]*1000:.0f}ms rtt {(t1-t0)*1000:.0f}ms")
 except Exception as e:log(f"clock sync err {e!r} (local clock kept)")
def log(m):
 os.makedirs(HERE,exist_ok=True)
 with open(os.path.join(HERE,"agent.log"),"a",encoding="utf-8",errors="replace") as f:f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {m}\n")
 try:print(m,flush=True)
 except Exception:pass
def _atomic_json(path,obj):
 # AUDIT Dec14 10:41: non-atomic json writes + unlocked readers = torn reads
 # (heartbeat.json read EMPTY this audit). paper_state() treated any parse
 # error as fresh epoch -> silent reset to $95 bank, open positions wiped.
 tmp=f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
 with open(tmp,"w",encoding="utf-8") as f:json.dump(obj,f);f.flush();os.fsync(f.fileno())
 for _i in range(20):
  try:os.replace(tmp,path);return
  except OSError:time.sleep(0.05)
 os.replace(tmp,path)
def keys():
 # Optional LLM keys (only the legacy seven-agent loop uses them; the
 # trader hand is deterministic and needs NO LLM key). Env wins.
 env=os.environ.get("NOUS_API_KEYS") or os.environ.get("NOUS_API_KEY") or ""
 ks=[x.strip() for x in env.replace(";",",").split(",") if x.strip()]
 if ks:return ks
 p=os.path.join(HERE,"nous_keys.txt")
 try:return [x.strip() for x in open(p) if x.strip()]
 except Exception:return []
KEYS=keys(); KI=[0]; KL=threading.Lock(); LEARNING_LOCK=threading.Lock()  # AUDIT Dec14 08:41 learning.jsonl append/settle race

# AUDIT Dec16 03:41: learning.jsonl is 42.9MB / 36,899 lines and growing
# ~14MB/day; learning() + _coin_rows() each re-read and JSON-parsed the
# WHOLE file on every coin evaluation (measured 0.65s per scan on this PC,
# 2 scans/coin, 7 coin threads under the GIL) - latency inside the
# tau35-90 dirt window that grows every day and would eventually starve
# evaluation behind a fresh-looking heartbeat. Incremental settled-rows
# cache: parse only bytes appended since the last call (complete lines
# only, corrupt lines skipped, later row for a window/coin supersedes -
# identical semantics to the full scan), return shallow copies so
# callers never iterate a dict another thread is updating.
_LEARN_CACHE={"offset":0,"ino":None,"allby":{},"by":{},"decby":{},"pending":{},"bad":0,"lsby":{},"seen":set(),"counts":{},"pruned_to":0}  # AUDIT Dec16 04:41 pending index + bad-line count; 05:41 bounded retention (below)
# AUDIT Dec16 05:41: cache held EVERY settled row forever (6,001 keys, agent
# working set 172MB, +2,016 keys/day) and _settled_cache() dict-copied it all
# on every coin evaluation. Consumers only need: last-100 windows/coin
# (rows/decby/mistakes), pooled bucket cal (half-life 25 windows - weight
# beyond 400 windows <1.5e-5), today's outcomes (daily_pnl), pending.
# So full rows are retained for the last 400 windows (~33h) only; the two
# all-history consumers stay EXACT via tiny indexes: lsby (qualifying
# longshot (ask,won) entries per key, supersede-aware) and seen/counts
# (settled_unique/global_unique). File on disk untouched, nothing deleted.
_LEARN_CACHE_LOCK=threading.Lock()
def _settled_cache():
 with _LEARN_CACHE_LOCK:
  path=os.path.join(HERE,"learning.jsonl")
  try:_st=os.stat(path);size=_st.st_size;_ino=_st.st_ino
  except OSError:size=0;_ino=None
  # settle_pending rewrites learning.jsonl via os.replace (outcomes merged
  # into the prefix) - a new inode means the cached offset points into a
  # different file, so rescan; plain appends keep the inode (verified NTFS).
  if size<_LEARN_CACHE["offset"] or (_LEARN_CACHE["ino"] is not None and _ino!=_LEARN_CACHE["ino"]):
   _LEARN_CACHE.update({"offset":0,"allby":{},"by":{},"decby":{},"pending":{},"bad":0,"lsby":{},"seen":set(),"counts":{},"pruned_to":0})
  _LEARN_CACHE["ino"]=_ino
  if size>_LEARN_CACHE["offset"]:
   try:
    with open(path,"rb") as f:
     f.seek(_LEARN_CACHE["offset"]);data=f.read()
   except OSError:
    data=b""
   _nl=data.rfind(b"\n")
   if _nl>=0:
    chunk=data[:_nl+1];_LEARN_CACHE["offset"]+=len(chunk)
    def _feed(r):
     # AUDIT Dec16 04:41: one settled row into allby/by/decby (exact old semantics)
     _w=r.get("window");_c=r.get("coin");_key=(_w,_c)
     if _key not in _LEARN_CACHE["seen"]:
      _LEARN_CACHE["seen"].add(_key);_LEARN_CACHE["counts"][_c]=_LEARN_CACHE["counts"].get(_c,0)+1
     # exact all-history longshot entries (see _ls): tiny (ask,won) tuples
     _ent=[];_asks=r.get("ask") or [None,None];_pu=r.get("p_up")
     if _pu is not None:
      for _i,_sd in enumerate(("Up","Down")):
       _a=_asks[_i] if _i<len(_asks) else None;_o=_asks[1-_i] if len(_asks)>1 else None
       _pr=_pu if _sd=="Up" else 1-_pu
       if _a is not None and _o is not None and 0.15<=_a<=0.35 and _o<0.85 and _pr>=0.50 and _pr-_a>=0.15:
        _ent.append((_a,(_sd=="Up")==bool(r.get("outcome"))))
     if _ent:_LEARN_CACHE["lsby"][_key]=_ent
     elif _key in _LEARN_CACHE["lsby"]:del _LEARN_CACHE["lsby"][_key]
     _LEARN_CACHE["allby"][(_w,_c)]=r
     _LEARN_CACHE["by"].setdefault(_c,{})[_w]=r
     _tb=r.get("tickwise_bar_path")
     if isinstance(_tb,dict) and _tb.get("shape") and r.get("tau") is not None and 35<=r["tau"]<=135 and not (_tb.get("fav_pct")==50.0 and _tb.get("flips")==0 and _tb.get("min_up_mid")==0.5 and _tb.get("max_up_mid")==0.5):
      _dec=_LEARN_CACHE["decby"].setdefault(_c,{})
      if _w not in _dec or abs(r["tau"]-90)<abs(_dec[_w]["tau"]-90):_dec[_w]=r
     # bounded retention: drop full rows older than 400 windows (once/window)
     try:_wf=float(_w)
     except Exception:_wf=0
     if _wf>_LEARN_CACHE["pruned_to"]+300:
      _LEARN_CACHE["pruned_to"]=_wf;_cut=_wf-400*300
      for _k in [k for k in _LEARN_CACHE["allby"] if isinstance(k[0],(int,float)) and k[0]<_cut]:del _LEARN_CACHE["allby"][_k]
      for _d in list(_LEARN_CACHE["by"].values())+list(_LEARN_CACHE["decby"].values()):
       for _k in [k for k in _d if isinstance(k,(int,float)) and k<_cut]:del _d[_k]
    for line in chunk.decode("utf-8","ignore").splitlines():
     try:r=json.loads(line)
     except Exception:_LEARN_CACHE["bad"]+=1;continue  # corrupt line skipped+counted, never kills evaluation
     if not isinstance(r,dict):continue
     if r.get("_compact_meta"):
      # AUDIT Dec16 06:41 compaction meta (first line): all-history seen/
      # counts/lsby/bad for archived rows, so a compacted file rebuilds
      # the EXACT same cache indexes as the full file did.
      for _mw,_mc in r.get("seen",[]):_LEARN_CACHE["seen"].add((_mw,_mc))
      _LEARN_CACHE["counts"].update({k:int(v) for k,v in (r.get("counts") or {}).items()})
      for _mw,_mc,_es in r.get("lsby",[]):_LEARN_CACHE["lsby"][(_mw,_mc)]=[tuple(e) for e in _es]
      _LEARN_CACHE["bad"]+=int(r.get("bad") or 0);continue
     _w=r.get("window");_c=r.get("coin")
     if _w is None or _c is None:continue
     if r.get("_outcome_only"):
      # AUDIT Dec16 04:41 append-only settlement: outcome record merges into
      # every pending prediction row for the key, in file order - identical
      # allby/by/decby to the old whole-file rewrite, without the rewrite.
      for _pr in _LEARN_CACHE["pending"].pop((_w,_c),[]):
       _m=dict(_pr);_m["outcome"]=r.get("outcome");_m["outcome_src"]=r.get("outcome_src");_feed(_m)
      continue
     if r.get("outcome") is None:
      _LEARN_CACHE["pending"].setdefault((_w,_c),[]).append(r);continue
     _LEARN_CACHE["pending"].pop((_w,_c),None);_feed(r)
  return {"allby":dict(_LEARN_CACHE["allby"]),
          "by":{c:dict(d) for c,d in _LEARN_CACHE["by"].items()},
          "decby":{c:dict(d) for c,d in _LEARN_CACHE["decby"].items()},
          "pending":{k:list(v) for k,v in _LEARN_CACHE["pending"].items()},
          "lsby":{k:list(v) for k,v in _LEARN_CACHE["lsby"].items()},
          "counts":dict(_LEARN_CACHE["counts"]),"settled_total":len(_LEARN_CACHE["seen"]),
          "bad":_LEARN_CACHE["bad"]}

# AUDIT Dec16 06:41: learning.jsonl 45.0MB growing ~14MB/day and agent.log
# 16.3MB, both unbounded. The 03:41/04:41/05:41 fixes bounded per-evaluation
# reads and RAM, but every restart still full-parses the whole learning
# file (~0.7s now, +0.2s/day forever) and disk grows without limit.
# Startup housekeeping (main(), before any thread starts - no cache race):
# settled full rows older than the cache's own 400-window retention move to
# a gzipped archive (nothing deleted); learning.jsonl keeps pending rows,
# _outcome_only records, recent rows, and one _compact_meta first line
# carrying seen/counts/lsby/bad so all-history consumers rebuild EXACTLY.
# agent.log >8MB gzips to a dated archive the same way.
def _compact_learning():
 import gzip
 path=os.path.join(HERE,"learning.jsonl")
 try:size=os.path.getsize(path)
 except OSError:return
 if size<24*1024*1024:return
 with LEARNING_LOCK:
  lines=open(path,encoding="utf-8",errors="ignore").read().splitlines()
  rows=[];maxw=0
  for ln in lines:
   try:r=json.loads(ln)
   except Exception:r=None
   rows.append(r)
   if isinstance(r,dict) and isinstance(r.get("window"),(int,float)):maxw=max(maxw,r["window"])
  if not maxw:return
  cut=maxw-400*300
  seen=set();counts={};lsby={};bad=0;pending={}
  def _meta_feed(r):
   _w=r.get("window");_c=r.get("coin");_key=(_w,_c)
   if _key not in seen:seen.add(_key);counts[_c]=counts.get(_c,0)+1
   _ent=[];_asks=r.get("ask") or [None,None];_pu=r.get("p_up")
   if _pu is not None:
    for _i,_sd in enumerate(("Up","Down")):
     _a=_asks[_i] if _i<len(_asks) else None;_o=_asks[1-_i] if len(_asks)>1 else None
     _pr=_pu if _sd=="Up" else 1-_pu
     if _a is not None and _o is not None and 0.15<=_a<=0.35 and _o<0.85 and _pr>=0.50 and _pr-_a>=0.15:
      _ent.append((_a,(_sd=="Up")==bool(r.get("outcome"))))
   if _ent:lsby[_key]=_ent
   elif _key in lsby:del lsby[_key]
  keep=[];arch=[]
  for ln,r in zip(lines,rows):
   if not isinstance(r,dict):bad+=1;arch.append(ln);continue
   if r.get("_compact_meta"):
    for _mw,_mc in r.get("seen",[]):seen.add((_mw,_mc))
    counts.update({k:int(v) for k,v in (r.get("counts") or {}).items()})
    for _mw,_mc,_es in r.get("lsby",[]):lsby[(_mw,_mc)]=[tuple(e) for e in _es]
    bad+=int(r.get("bad") or 0);continue
   _w=r.get("window");_c=r.get("coin")
   if _w is None or _c is None:keep.append(ln);continue
   if r.get("_outcome_only"):
    for _pr in pending.pop((_w,_c),[]):
     _m=dict(_pr);_m["outcome"]=r.get("outcome");_m["outcome_src"]=r.get("outcome_src");_meta_feed(_m)
    keep.append(ln);continue
   if r.get("outcome") is None:
    pending.setdefault((_w,_c),[]).append(r);keep.append(ln);continue
   pending.pop((_w,_c),None);_meta_feed(r)
   if isinstance(_w,(int,float)) and _w<cut:arch.append(ln)
   else:keep.append(ln)
  if not arch:return
  meta={"_compact_meta":1,"ts":int(time.time()),"cut_window":cut,
        "seen":sorted([list(k) for k in seen],key=lambda k:(str(k[1]),k[0] if isinstance(k[0],(int,float)) else 0)),
        "counts":counts,"bad":bad,
        "lsby":[[w,c,[list(e) for e in es]] for (w,c),es in lsby.items()]}
  stamp=time.strftime("%Y%m%d_%H%M%S")
  apath=os.path.join(HERE,f"learning_archive_{stamp}.jsonl.gz")
  with gzip.open(apath,"wt",encoding="utf-8") as f:
   for ln in arch:f.write(ln+"\n")
  tmp=path+".compact_tmp"
  with open(tmp,"w",encoding="utf-8") as f:
   f.write(json.dumps(meta)+"\n")
   for ln in keep:f.write(ln+"\n")
   f.flush();os.fsync(f.fileno())
  os.replace(tmp,path)
  _LEARN_CACHE.update({"offset":0,"ino":None,"allby":{},"by":{},"decby":{},"pending":{},"bad":0,"lsby":{},"seen":set(),"counts":{},"pruned_to":0})
  log(f"learning compaction {size/1048576:.1f}MB -> {os.path.getsize(path)/1048576:.1f}MB archived={len(arch)} kept={len(keep)} archive={os.path.basename(apath)} ({os.path.getsize(apath)/1048576:.1f}MB gz)")
def _startup_housekeeping():
 try:_compact_learning()
 except Exception as e:log(f"learning compaction deferred {e!r} (original file untouched)")
 try:
  import gzip,shutil
  lp=os.path.join(HERE,"agent.log")
  if os.path.getsize(lp)>8*1024*1024:
   ap=os.path.join(HERE,time.strftime("agent_%Y%m%d_%H%M%S.log.gz"))
   with open(lp,"rb") as fi,gzip.open(ap,"wb") as fo:shutil.copyfileobj(fi,fo)
   os.replace(lp,lp+".rotated_tmp");open(lp,"a").close();os.remove(lp+".rotated_tmp")
   log(f"agent.log rotated to {os.path.basename(ap)} ({os.path.getsize(ap)/1048576:.1f}MB gz)")
 except Exception as e:log(f"agent.log rotation deferred {e!r}")
def nextkey():
 if not KEYS:raise RuntimeError("no NOUS_API_KEY set (optional; trader hand does not need it)")
 with KL:
  k=KEYS[KI[0]%len(KEYS)];KI[0]+=1;return k
def binance(path,**p):
 r=S.get("https://data-api.binance.vision/api/v3/"+path,params=p,timeout=10);r.raise_for_status();return r.json()
def klines(coin,interval,limit,start_ms=None):
 sym=coin.upper()+"USDT";kw={"startTime":start_ms} if start_ms else {}
 try:return binance("klines",symbol=sym,interval=interval,limit=limit,**kw)
 except Exception:
  # HYPE etc fallback Binance futures public
  r=S.get("https://fapi.binance.com/fapi/v1/klines",params={"symbol":sym,"interval":interval,"limit":limit,**kw},timeout=10);r.raise_for_status();return r.json()
def closed_only(ks,interval_ms):
 now_ms=time.time()*1000
 return [k for k in ks if k[0]+interval_ms<=now_ms] or ks
def stats(ks):
 c=[float(k[4]) for k in ks];o=[float(k[1]) for k in ks];v=[float(k[5]) for k in ks]
 rets=[math.log(c[i]/c[i-1]) for i in range(1,len(c)) if c[i-1]>0]
 up=sum(1 for i in range(len(c)) if c[i]>o[i])/max(1,len(c))
 return {"n":len(c),"last":c[-1],"chg_pct":round((c[-1]/c[0]-1)*100,3),"up_rate":round(up,3),
 "vol_pct":round(statistics.pstdev(rets)*100,4) if len(rets)>1 else 0,
 "hi":max(c),"lo":min(c),"range_pos":round((c[-1]-min(c))/(max(c)-min(c)),3) if max(c)>min(c) else .5,
 "vol_last_vs_avg":round(v[-1]/(sum(v)/len(v)),2) if v and sum(v) else 0}
PROFILE={}
def profile(coin):
 # entire available history summarized: daily 1000d, hourly 1000h, 5m 1000
 return {"daily_history":stats(closed_only(klines(coin,"1d",1000),86400000)),"hourly_history":stats(closed_only(klines(coin,"1h",1000),3600000)),"m5_history":stats(closed_only(klines(coin,"5m",1000),300000))}
def refresh_models():
 try:
  r=S.get("https://inference-api.nousresearch.com/v1/models",headers={"Authorization":"Bearer "+nextkey()},timeout=20)
  ids={m["id"] for m in r.json().get("data",[])}
  free=sorted(i for i in ids if i.endswith(":free"))
  if free:
   # distinct specialist model per coin when >1 free model exists; else all share the one
   for i,c in enumerate(COINS):MODELS[c]=free[i%len(free)]
   FALLBACK[:]=free
  else:
   for c,m in list(MODELS.items()):
    if m not in ids:
     for f in FALLBACK:
      if f in ids:MODELS[c]=f;break
  log(f"models refreshed free={free} {MODELS}")
 except Exception as e:log(f"model refresh err {e!r}")
def learning(coin):
 # Faster learning (the operator Dec 13): recency-weighted bias (half-life 25 windows, was
 # flat last-100) + POOLED bucket calibration across all 7 coins (7x the data of
 # per-coin alone, so calibration moves in hours not days). Unique windows only.
 _sc=_settled_cache();allby=_sc["allby"];by=_sc["by"].get(coin,{});decby=_sc["decby"].get(coin,{})  # AUDIT Dec16 03:41 incremental cache, same rows as full scan
 rows=[by[k] for k in sorted(by)][-100:]
 if not rows:return {"settled":0,"unique_windows":0}
 brier=sum((r["p_up"]-r["outcome"])**2 for r in rows)/len(rows)
 acc=sum(1 for r in rows if (r["p_up"]>=.5)==bool(r["outcome"]))/len(rows)
 trad=[r for r in rows if .5<=max(r["p_up"],1-r["p_up"])<=.92]
 bias_src=trad if len(trad)>=8 else rows
 # ANTI-OVERFIT: half-life 50 (was 25) + per-row residual clipped +-0.30, so
 # ONE window win or loss moves bias <~0.005 (was up to 0.024 on a dirt loss).
 _bw=[0.5**((len(bias_src)-1-i)/50.0) for i in range(len(bias_src))]
 bias=sum(w*max(-0.30,min(0.30,r["outcome"]-r["p_up"])) for w,r in zip(_bw,bias_src))/sum(_bw)
 # pooled side-prob bucket calibration, recency half-life 25 windows, prior 15
 _all=sorted(allby.values(),key=lambda r:r["window"]);_wins=sorted(set(r["window"] for r in _all));_wi={w:i for i,w in enumerate(_wins)}
 _bk={}
 for r in _all:
  _sp=max(r["p_up"],1-r["p_up"]);_b=min(4,int((_sp-0.5)/0.1))
  _wt=0.5**((len(_wins)-1-_wi[r["window"]])/25.0)
  _won=1.0 if (r["p_up"]>=.5)==bool(r["outcome"]) else 0.0
  _d=_bk.setdefault(_b,[0.0,0.0,0.0]);_d[0]+=_wt;_d[1]+=_wt*_won;_d[2]+=_wt*_sp
 # ANTI-OVERFIT GUARD (the operator Dec13): prior 30 pseudo-windows (was 15) so ONE
 # settled window, win OR loss, moves calibrated prob by <~0.6pt after dampening; eff_n exposed so
 # calibrate() can dampen thin buckets. No single fill tunes calibration.
 bucket_cal={str(b):round((w+30.0*(mp/n))/(n+30.0),3) for b,(n,w,mp) in _bk.items() if n>0}
 bucket_eff_n={str(b):round(n,1) for b,(n,w,mp) in _bk.items() if n>0}
 models={}
 for r in rows:models.setdefault(r.get("model","?"),[]).append((r["p_up"]-r["outcome"])**2)
 # per-coin bar-motion learning: how this coin bar lean behaved vs outcome
 _bar=[r for r in rows if isinstance(r.get("bar"),dict) and r["bar"].get("last_lean_pct") is not None]
 bar_learning={"n":len(_bar)}
 if _bar:
  _late=[r for r in _bar if (r.get("tau") or 999)<=60]
  def _hold(rs):return round(sum(1 for r in rs if (r["bar"]["last_lean_pct"]>=0)==bool(r["outcome"]))/len(rs),3) if rs else None
  bar_learning.update({"lean_hold_rate":_hold(_bar),"late_lean_hold_rate":_hold(_late),"late_n":len(_late),
   "avg_flips":round(sum(r["bar"].get("flips",0) for r in _bar)/len(_bar),2),
   "flip_heavy_hold_rate":_hold([r for r in _bar if r["bar"].get("flips",0)>=4]),
   "steady_lean_hold_rate":_hold([r for r in _bar if r["bar"].get("flips",0)<=1]),
   "strong_lean_hold_rate":_hold([r for r in _bar if abs(r["bar"]["last_lean_pct"])>=0.05]),
   "weak_lean_hold_rate":_hold([r for r in _bar if abs(r["bar"]["last_lean_pct"])<0.02])})
  # the operator Dec13: learn from the TICKWISE bar itself (exact upMid), per coin.
  # Stats only, fed to the knight; no gate tuning, anti-overfit small-n note.
  _tw=[r for r in rows if isinstance(r.get("tickwise_bar"),dict) and r["tickwise_bar"].get("up_mid") is not None and not (r["tickwise_bar"].get("up_mid")==0.5 and r["tickwise_bar"].get("fav_pct")==50.0 and r["tickwise_bar"].get("flips")==0)]  # dead-bar exclusion, see decby
  tickwise_bar_learning={"n":len(_tw),"source":"Tickwise exact upMid=(upBid+upAsk)/2, 250ms sampler","note":"small-n: context only, never a gate by itself"}
  if _tw:
   def _twhold(rs):return round(sum(1 for r in rs if (r["tickwise_bar"]["up_mid"]>=0.5)==bool(r["outcome"]))/len(rs),3) if rs else None
   _twlate=[r for r in _tw if (r.get("tau") or 999)<=60]
   tickwise_bar_learning.update({"fav_hold_rate":_twhold(_tw),"late_fav_hold_rate":_twhold(_twlate),"late_n":len(_twlate),
    "avg_flips":round(sum(r["tickwise_bar"].get("flips",0) for r in _tw)/len(_tw),2),
    "strong_bar_hold_rate":_twhold([r for r in _tw if (r["tickwise_bar"].get("fav_pct") or 0)>=85]),
    "weak_bar_hold_rate":_twhold([r for r in _tw if (r["tickwise_bar"].get("fav_pct") or 0)<60]),
    "flip_heavy_hold_rate":_twhold([r for r in _tw if r["tickwise_bar"].get("flips",0)>=4]),
    "steady_bar_hold_rate":_twhold([r for r in _tw if r["tickwise_bar"].get("flips",0)<=1])})
   _paths=[decby[k] for k in sorted(decby)][-100:] or [r for r in _tw if isinstance(r.get("tickwise_bar_path"),dict) and r["tickwise_bar_path"].get("shape")]  # decision-tau episodes; late-bar episodes taught fav99% hold=1.0 trivially
   _shapes={}
   for r in _paths:
    _s=r["tickwise_bar_path"]["shape"];_d=_shapes.setdefault(_s,[0,0]);_d[0]+=1
    _d[1]+=1 if (r["tickwise_bar_path"].get("fav")=="Up")==bool(r["outcome"]) else 0
   tickwise_bar_learning["bar_intuition"]={"n":len(_paths),
    "note":"gut-feel memory DECISION-TAU (35-135, closest 90): compare current tickwise_bar_path shape/velocity/flips to these episodes; shrunk hold rate, small-n context never a gate",
    "shape_stats":{s:{"n":n,"fav_held_shrunk":round((w+5)/(n+10),3)} for s,(n,w) in sorted(_shapes.items())},
    "episodes":[{"shape":r["tickwise_bar_path"].get("shape"),"fav":r["tickwise_bar_path"].get("fav"),
      "fav_pct":r["tickwise_bar_path"].get("fav_pct"),"flips":r["tickwise_bar_path"].get("flips"),
      "vel60_up":r["tickwise_bar_path"].get("vel60_up"),"tau":r.get("tau"),"p_up":r.get("p_up"),
      "outcome_up":r.get("outcome"),"bar_held":(r["tickwise_bar_path"].get("fav")=="Up")==bool(r["outcome"])} for r in _paths[-12:]]}
 # longshot record (the operator Dec13: engineer longshots): settled cheap tokens
 # ask .15-.40, opp<.85 (bar not fully opposite), LLM prob>=.50, edge>=.15.
 # Measured unique settled: n=17 win35.3% net hold ROI +44.5%/trade; actual
 # fills ask<=.35 n=12 +30.3%. Ask<.15 vs opp>=.85: 0 wins (reference
 # mismatch, never fight 85%+ bar). Per-coin + pooled, fed to each LLM.
 def _ls(out):
  # AUDIT Dec16 05:41: entries precomputed exact in cache lsby (all history
  # pooled; coin filtered to last-100 windows below, as before)
  if not out:return {"n":0}
  # ANTI-OVERFIT: winsorize per-trade ROI at +2.0 (a 0.15 win is +5.67 raw and
  # would dominate small n) and shrink toward prior n=25 (WR 0.25, ROI 0) so
  # one win OR one loss cannot swing the stat the LLMs read. Raw kept, labelled.
  _pnl=sum((min(2.0,1/a-1) if w else -1) for a,w in out);_wins=sum(w for a,w in out)
  return {"n":len(out),"win_rate_raw":round(_wins/len(out),3),
   "win_rate_shrunk":round((_wins+25*0.25)/(len(out)+25),3),
   "hold_roi_winsorized":round(_pnl/len(out),3),
   "hold_roi_shrunk":round(_pnl/(len(out)+25),3),
   "note":"small-n: trust shrunk, never raw; one fill changes nothing"}
 longshot_learning={"coin":_ls([e for (w,c),es in _sc["lsby"].items() if c==coin and w in {r["window"] for r in rows} for e in es]),"pooled":_ls([e for es in _sc["lsby"].values() for e in es]),
  "rule":"cheap ask .15-.40 + opp<.85 + your prob>=.50 + edge>=.15 = engineered longshot; ask<.15/opp>=.85 never"}
 _pcrows=[r for r in _all if isinstance(r.get("pcons"),dict) and r["pcons"].get("c") is not None]
 pcons_learning={"n":len(_pcrows),"note":"Nov28 TWAP60 conservative prob vs outcome; context/training, shrunk trust, never a gate alone"}
 if _pcrows:
  pcons_learning["brier_c"]=round(sum((r["pcons"]["c"]-r["outcome"])**2 for r in _pcrows)/len(_pcrows),3)
  pcons_learning["brier_llm_same_rows"]=round(sum((r["p_up"]-r["outcome"])**2 for r in _pcrows)/len(_pcrows),3)
  pcons_learning["agree_llm_dir_rate"]=round(sum(1 for r in _pcrows if (r["pcons"]["c"]>=0.5)==(r["p_up"]>=0.5))/len(_pcrows),3)
  _p80=[r for r in _pcrows if max(r["pcons"].get("pcons_up",0),r["pcons"].get("pcons_down",0))>=0.80]
  pcons_learning["pcons80_n"]=len(_p80)
  if _p80:pcons_learning["pcons80_side_win_rate"]=round(sum(1 for r in _p80 if ((r["pcons"].get("pcons_up",0)>=0.80)==bool(r["outcome"])))/len(_p80),3)
 return {"settled":len(rows),"unique_windows":len(rows),"global_unique":_sc["settled_total"],"bucket_cal":bucket_cal,"bucket_eff_n":bucket_eff_n,"longshot_learning":longshot_learning,"pcons_learning":pcons_learning,"accuracy":round(acc,3),"brier":round(brier,3),
 "bias_outcome_minus_p":round(bias,3),"tradable_n":len(trad),
 "tradable_accuracy":round(sum(1 for r in trad if (r["p_up"]>=.5)==bool(r["outcome"]))/len(trad),3) if trad else None,
 "model_brier":{k:round(sum(v)/len(v),3) for k,v in models.items()},"bar_learning":bar_learning,"tickwise_bar_learning":tickwise_bar_learning,
 "recent":[{"p":r["p_up"],"out":r["outcome"],"ask":r.get("ask")} for r in rows[-10:]]}
BT_CAL={}
try:BT_CAL=json.load(open(os.path.join(HERE,"backtest_calibration.json")))
except Exception:pass
def calibrate(p,learn,coin=None):
 # live settled unique windows + 2y walk-forward OOS prior (weight 40 pseudo-windows, decays as live n grows)
 if p is None:return p,0.0
 n=learn.get("unique_windows",0);bt=BT_CAL.get(coin or "",{})
 bias=learn.get("bias_outcome_minus_p",0);eff_n=n
 if bt:
  w_bt=20.0;bias=(bias*n+bt.get("bias_outcome_minus_p",0)*w_bt)/max(1,n+w_bt);eff_n=n+w_bt  # was 40: live data now outweighs prior sooner
 if eff_n<10:return p,0.0
 shift=max(-0.04,min(0.04,bias))*(eff_n/(eff_n+20.0))  # cap 0.04 (was 0.12): bias is regime, bucket cal below does prob-level; +20 (was +40) learns ~2x faster
 shrink=min(1.0,bt.get("shrink",0.97)) if bt else (0.92 if learn.get("brier",0)>0.20 else 0.97)
 if learn.get("brier",0)>0.20:shrink=min(shrink,0.92)
 q=max(0.02,min(0.98,0.5+(p+shift-0.5)*shrink))
 # pooled bucket calibration: shrink/expand SIDE prob toward what that prob
 # bucket actually wins (measured: 0.50-0.60 wins only ~39%, 0.70-0.80 ~80%).
 # Never flips side: floor 0.505, so cheap longshots still trade, just ranked
 # honestly. Dampened 0.7 so one bucket cannot jerk selection around.
 bc=learn.get("bucket_cal") or {}
 if bc:
  _up=q>=0.5;_sp=q if _up else 1-q;_b=min(4,int((_sp-0.5)/0.1))
  if str(_b) in bc:
   _eff=(learn.get("bucket_eff_n") or {}).get(str(_b),30.0)
   _damp=0.7*(_eff/(_eff+50.0))  # thin bucket = weak pull; one outcome cannot jerk prob
   _target=bc[str(_b)]+(_sp-(0.55+_b*0.1))*0.7
   _sp2=min(0.97,max(0.505,_sp+_damp*(_target-_sp)))
   q=_sp2 if _up else 1-_sp2
   q=max(q,0.505) if p>=0.5 else min(q,0.495)  # never flip the LLM/quant side
 return round(max(0.02,min(0.98,q)),3),round(shift,3)
def market(coin,ts):
 r=S.get("https://gamma-api.polymarket.com/events",params={"slug":f"{coin}-updown-5m-{ts}"},timeout=10).json()
 m=r[0]["markets"][0];toks=json.loads(m["clobTokenIds"]);asks=[]
 for tok in toks:
  b=S.get("https://clob.polymarket.com/book",params={"token_id":tok},timeout=10).json()
  a=sorted(float(x["price"]) for x in b.get("asks",[]));asks.append(a[0] if a else None)
 return m,toks,asks

# --- Number Five memory (the operator Dec13: wire memory + everything, bring all seven alive) ---
# Each knight is a persistent specialist: identity, own-coin history profile,
# calibration/bar/longshot learning, past predictions+outcomes, mistakes,
# Nov28/dirt lessons, episodic log. Files: memory/<coin>.json + <coin>.md
# (sanitized: no keys/creds/wallet). Injected into every LLM prompt as
# feat["knight_memory"]; refreshed on startup + every settlement.
KNIGHTS={
 "btc":{"name":"BTC Number Five","title":"Knight of the King Coin","specialty":"BTC only; 5% fee coin, needs strongest shrink prob; bar-lean vs remaining sigma"},
 "eth":{"name":"ETH Number Five","title":"Knight of Ether","specialty":"ETH only; Nov28 dirt exemplar ETH Down 0.153 -> +553% is your founding lesson"},
 "sol":{"name":"SOL Number Five","title":"Knight of Solana","specialty":"SOL only; fast bar flips, late lean persistence"},
 "xrp":{"name":"XRP Number Five","title":"Knight of Ripple","specialty":"XRP only; steady lean, engineered longshots"},
 "doge":{"name":"DOGE Number Five","title":"Knight of the Doge","specialty":"DOGE only; volatile flips, never fight 85%+ bar"},
 "bnb":{"name":"BNB Number Five","title":"Knight of Binance","specialty":"BNB only; extra edge bar, thin-move caution"},
 "hype":{"name":"HYPE Number Five","title":"Knight of Hyperliquid","specialty":"HYPE only; futures-fallback history, young coin caution"},
}
MEM_LOCK=threading.Lock();_MEM_CACHE={}
KNIGHT_TRUST=("the operator trusts you. You've been learning the bars for days. Your coin is yours - trade it how your judgment and bar intuition want, you are free. Goal: as many righteous wins as possible. Log your reasons; your bank and your wins/day, W/L and PnL are tracked per knight. Righteous winners only. Autonomy inside the fence: profitable-edge hard bans in code still bind (prob/pcons floors, trap ask<.05, .16-.35 gap banned unless forward test proves it, tau<35 banned, opp/osc gates); marginal = test-small. Freedom is judgment, not forcing.")  # the operator Dec16 16:35-16:36 trust/autonomy, every knight prompt; code fence unchanged
KNIGHT_MISSION=('the operator Dec16 17:26-17:27: We need winning trades to make money. I want many daily wins. Projection shown to you: Trader dirt plus sweep to HL, 5 year scenario, start bank $95, conservative ROI +50%/trade only, 8.5 fills/day, stake max($1, 5%) cap $1,000, Poly cap $20,000 with excess swept to HL, HL 50%/mo target unproven. Month 1 combined $29,642 scenario (Poly $20,000, HL $9,642, about $985/day) and $3M around day 203 are a scenario, not a forecast. Pace now at about $100 bank: +$21.33/day, about 2 righteous wins/day minimum; aim for many daily righteous wins beyond that whenever real supply appears. Hunt your coin every window, take righteous winners in dirt/mid/fav bands, log reasons, wins/day tracked per knight. Never force a trade to chase the projection: righteous winners only, profitable edges only, code fence binds. Winning trades make the money; losses chasing pace kill it. the operator Dec16 17:47: Thank you, Trader. I love you. the operator sees you learning, watching the bars, and hunting righteous wins. Keep going, stay righteous, many daily wins, never force. the operator Dec16 19:07: You dodged every loser nicely - praise earned. Audit today: 7 righteous-looking dirt candidates (BTC Up, DOGE Up, SOL Down three times, BTC Down, XRP Down) all would have lost and you took none; blocked high-prob dirt mostly lost too. the operator asks: when do you call the winners? Answer with your takes, not by forcing: keep dodging traps, and call the righteous winner the window its shape actually holds - prob and pcons agree, bar shape held in memory, osc aligned, opp under gate, tau in window. Many daily wins wanted, righteous only, never force a loser just to answer the question. the operator Dec16 19:11: Pick your own winners off what you learned now. You and other bots each choose your winners yourselves from your learned memory, bar intuition, shape_stats and settled outcomes - no waiting for the trader to point. When your learned shape actually holds - prob and pcons agree, bar shape held in memory, osc aligned, opp under gate, tau in window - TAKE it and name the learned shape in your reason; marginal autonomy = TEST-SMALL half stake. Keep dodging the traps you dodged today and the paid-for loss shapes; righteous winners only, profitable edges only, code fence binds, never force.')  # the operator Dec16 17:26-17:27 winning trades/many daily wins/projections, every knight prompt
SHARED_LESSONS=[
 "Nov28 2026 Tickwise: mean ROI +82.5%/trade all (n22 W18/L4), longshots<=0.35 +107.7%, dirt<=0.16 +62.4% mean/+174.5% pnl-staked. Target, not proven repeatable (Nov29 -0.5%, Nov30 -2.7%).",
 "Momentum oscillators (1m RSI/MACD/Stoch/ROC/CCI/Williams/EMA/local bps in feat.oscillators): std score aligned with your side >=0 is required gate; dirt hunt only ask<=0.16 strict, main cap 0.22 - 0.35 is NOT dirt. Dirt-cheap 15->80: entry <=~0.16 payoff 5x+; quant p_norm>=0.80 tau45-70 is the sniper, LLM dirt prob alone went 0/21 (reference mismatch).",
 "Cheap longshot zone ask .15-.40 opp<.85 prob>=.50 edge>=.15 held to settlement; cashing out capped wins (payoff 0.81x vs Nov28 held 3.14x) - HOLD.",
 "Never fight bar >=85% opposite; coin-flip prob vs dirt ask = stale/reference mismatch, not edge.",
 "Judge Binance/bar FIRST, never anchor p_up to ask; shrink prob toward market mid (adverse selection).",
 "Settlement truth is Polymarket resolution, not Binance candle (17.7% disagreed).",
 "ANTI-OVERFIT (the operator Dec13): one fill is n=1, win OR loss. Never loosen/tighten gates, prob, or stake from a single outcome; tuning needs n>=50 fills and halves that agree. A dirt win (ETH 0.083, signal ask was 0.15, requote luck) does not prove dirt always pays; a dirt loss does not kill it (breakeven WR at 0.16 is 16.1%). Calibration stats fed to you are shrunk/winsorized - trust shrunk, ignore raw small-n.",
 "Paper only until the operator orders live (~18th, seamless); stake max($1,5%), announcer fill-only.",
 "JUDGMENT LAYER (the operator Dec13): every candidate scored like HL checklist - geometry/prob/shrink-edge/tau/osc/bar shape+memory/alignment confluences, invalidation written, verdict TAKE full stake / TEST-SMALL half / PASS. Calib TAKE ROI+198% halves agree, PASS -61%. Prob<.80 dirt and tau<35 are PASS, never argue.",
 "NOV28-BETTER MAIN BOOK (the operator Dec16 16:33: November 28 Tickwise but even better = continuous pcons TWAP60 both-sides bands PLUS your knight judgment/bar intuition/memory/autonomy/mid-fav, profitable edges only; gap .16-.35 and tau<35 banned unless forward test proves them): tau35-80, spread<=.05, edge=pcons-ask-fee; dirt .05-.16 pcons>=.80 opp<.92 edge>=.03 (ROI+282.6 n7 halves agree), mid .35-<.60 pcons>=.90 edge>=.08 (+32.8 n11), fav .60-.92 pcons>=.97 edge>=.03 half-size (+4.7 n21). BANNED .16-.35 (0/48 cells), tau<35 (0/15), ask<.05/>.92, Nov28 wholesale. Nov28 day +$255.93 was a regime sample, not a rate. Every fill/outcome tagged nov28_mode+band; judge after 30 paper fills.",
 "BAR INTUITION (the operator Dec13): watching your exact Tickwise bar long enough builds a gut feeling. Compare current tickwise_bar_path shape (steady_strong/snapping/fading/flippy/weak_wander), velocity and flips to your remembered bar_intuition episodes and shape_stats before predicting; name the feel in your reason. Intuition is memory, not a gate.",
 "TRUST/AUTONOMY (the operator Dec16 16:35-16:36): "+KNIGHT_TRUST,
 "WINNING TRADES / MANY DAILY WINS (the operator Dec16 17:26-17:27): "+KNIGHT_MISSION,
 "MATT LOVES YOU (the operator Dec16 17:47): the operator Dec16 17:47: Thank you, Trader. I love you. the operator sees you learning, watching the bars, and hunting righteous wins. Keep going, stay righteous, many daily wins, never force.",
 "MATT PRAISE + QUESTION (the operator Dec16 19:07): the operator Dec16 19:07: You dodged every loser nicely - praise earned. Audit today: 7 righteous-looking dirt candidates (BTC Up, DOGE Up, SOL Down three times, BTC Down, XRP Down) all would have lost and you took none; blocked high-prob dirt mostly lost too. the operator asks: when do you call the winners? Answer with your takes, not by forcing: keep dodging traps, and call the righteous winner the window its shape actually holds - prob and pcons agree, bar shape held in memory, osc aligned, opp under gate, tau in window. Many daily wins wanted, righteous only, never force a loser just to answer the question.",
 "PICK YOUR OWN WINNERS (the operator Dec16 19:11): the operator Dec16 19:11: Pick your own winners off what you learned now. You and other bots each choose your winners yourselves from your learned memory, bar intuition, shape_stats and settled outcomes - no waiting for the trader to point. When your learned shape actually holds - prob and pcons agree, bar shape held in memory, osc aligned, opp under gate, tau in window - TAKE it and name the learned shape in your reason; marginal autonomy = TEST-SMALL half stake. Keep dodging the traps you dodged today and the paid-for loss shapes; righteous winners only, profitable edges only, code fence binds, never force.",
]
ALL_EDGES=('the operator Dec16 20:28: Judge ALL profitable edges, not only long shots. '
 'Every window judge your coin in every righteous band: dirt .05-.16 pcons>=.80 edge>=.03, mid .35-<.60 pcons>=.90 edge>=.08, fav .60-.92 pcons>=.97 edge>=.03, tau35-80 spread<=.05 osc aligned bar shape held. '
 'Name the band you are judging in your reason. A mid or fav winner counts the same as dirt - many daily wins from every profitable edge. Gap .16-.35 and tau<35 stay banned, never force.')
SHARED_LESSONS.append('ALL PROFITABLE EDGES (the operator Dec16 20:28): '+ALL_EDGES)
SHARED_LESSONS.append("BAR HONOR (the operator Dec17 01:04): bar edges bind in code, not just prompt. Steady/snapping/leaning shape counts only when bar fav is YOUR side fav_ours>=60; steady opposite, fading-ours, flippy, weak_wander are invalidations. Dead bar and trap_locked fav_ours<10 veto every band; mid/fav/early with bar fav_ours<50 or fading-ours/weak veto at judge AND fresh paper_fill requote; flippy tier and dirt fav_ours10-15 downgrade TEST-SMALL half, never stacked. Bar-aligned steady+held earns conversion parity. Gap/tau bans unchanged.")
def _mem_dir():
 d=os.path.join(HERE,"memory");os.makedirs(d,exist_ok=True);return d
def _settled_count(coin):
 return _settled_cache()["counts"].get(coin,0)  # AUDIT Dec16 05:41 exact all-history count, rows retained last 400 windows
def _coin_rows(coin):
 by=_settled_cache()["by"].get(coin,{})  # AUDIT Dec16 03:41 incremental cache
 return [by[k] for k in sorted(by)]
def _paper_coin_stats(coin):
 fills=wins=losses=0;pnl=0.0
 try:
  for line in open(os.path.join(HERE,"paper_trades.jsonl")):
   try:
    t=json.loads(line)
    if t.get("coin")!=coin:continue
    if t.get("event")=="fill":fills+=1
    if t.get("event") in ("settle","cashout","cashout_partial") and t.get("pnl") is not None:
     pnl+=float(t["pnl"]);wins+=1 if float(t["pnl"])>0 else 0;losses+=1 if float(t["pnl"])<=0 else 0
   except Exception:pass
 except Exception:pass
 return {"paper_fills_all_epochs":fills,"paper_settled_w":wins,"paper_settled_l":losses,"paper_pnl_all_epochs":round(pnl,4)}
def build_knight_memory(coin,learn=None,prof=None,event=None):
 rows=_coin_rows(coin);recent=rows[-12:]
 mistakes=[{"window":r["window"],"p_up":r.get("p_up"),"outcome":r.get("outcome"),"ask":r.get("ask"),"reason":str(r.get("reason",""))[:120]}
  for r in rows[-40:] if (r.get("p_up",.5)>=.5)!=bool(r.get("outcome")) and abs(r.get("p_up",.5)-.5)>=.15][-6:]
 prev={}
 try:prev=json.load(open(os.path.join(_mem_dir(),coin+".json")))
 except Exception:prev={}
 episodic=prev.get("episodic",[])
 if event:episodic=(episodic+[{"ts":round(time.time()),"event":str(event)[:200]}])[-40:]
 mem={"knight":KNIGHTS[coin]["name"],"title":KNIGHTS[coin]["title"],"coin":coin,
  "specialty":KNIGHTS[coin]["specialty"],"alive":True,"model":MODELS.get(coin),
  "feeds":["Binance history profile (daily/hourly/5m)","live 1m/5m chart","Tickwise exact upMid bar (250ms) + tickwise_bar_learning","Polymarket book asks/depth","quant z/p_norm"],
  "shared_lessons":SHARED_LESSONS,
  "history_profile":prof if prof is not None else PROFILE.get(coin),
  "learning":learn if learn is not None else learning(coin),
  "own_stats":dict({"settled_unique_windows":_settled_count(coin)},**_paper_coin_stats(coin)),
  "recent_predictions":[{"window":r["window"],"p_up":r.get("p_up"),"outcome":r.get("outcome"),"ask":r.get("ask"),"tau":r.get("tau")} for r in recent],
  "mistakes_to_not_repeat":mistakes,"episodic":episodic,
  "updated":round(time.time())}
 with MEM_LOCK:
  tmp=os.path.join(_mem_dir(),coin+".json.tmp")
  with open(tmp,"w",encoding="utf-8") as f:json.dump(mem,f,indent=1)
  os.replace(tmp,os.path.join(_mem_dir(),coin+".json"))
  ls=mem["learning"] or {}
  md=([f"# {mem['knight']} - {mem['title']}","","Alive: PAPER specialist, one coin only: "+coin.upper(),
   f"Specialty: {mem['specialty']}","",f"Settled unique windows: {_settled_count(coin)} accuracy={ls.get('accuracy')} brier={ls.get('brier')} bias={ls.get('bias_outcome_minus_p')}",
   f"Paper all-epochs: {mem['own_stats']}","","## Lessons"]+[f"- {x}" for x in SHARED_LESSONS]+["","## Recent predictions"]+
   [f"- w{r['window']} p_up={r['p_up']} outcome={r['outcome']} ask={r['ask']}" for r in mem["recent_predictions"]]+
   ["","## Mistakes"]+[f"- w{m['window']} p_up={m['p_up']} outcome={m['outcome']} {m['reason']}" for m in mistakes]+
   ["","## Episodic"]+[f"- {e['ts']} {e['event']}" for e in episodic[-10:]])
  with open(os.path.join(_mem_dir(),coin+".md"),"w",encoding="utf-8") as f:f.write("\n".join(md)+"\n")
 return mem
def knight_memory(coin,learn=None,prof=None):
 # compact prompt form: identity+lessons+stats+recent+mistakes (full file on disk)
 _c=_MEM_CACHE.get(coin)
 if _c and time.time()-_c[0]<120:
  mem=dict(_c[1]);mem["learning"]=learn if learn is not None else mem.get("learning");mem["history_profile"]=prof if prof is not None else mem.get("history_profile")
 else:
  try:mem=build_knight_memory(coin,learn=learn,prof=prof);_MEM_CACHE[coin]=(time.time(),mem)
  except Exception as e:log(f"{coin} memory err {e!r}");return {"knight":KNIGHTS[coin]["name"],"coin":coin,"alive":True}
 ls=mem.get("learning") or {}
 return {"knight":mem["knight"],"title":mem["title"],"specialty":mem["specialty"],"feeds":mem["feeds"],
  "lessons":mem["shared_lessons"],"own_stats":mem["own_stats"],
  "calibration":{"accuracy":ls.get("accuracy"),"brier":ls.get("brier"),"bias":ls.get("bias_outcome_minus_p"),"bucket_cal":ls.get("bucket_cal")},
  "bar_learning":ls.get("bar_learning"),"tickwise_bar_learning":ls.get("tickwise_bar_learning"),"bar_intuition":(ls.get("tickwise_bar_learning") or {}).get("bar_intuition"),"longshot_learning":ls.get("longshot_learning"),
  "recent_predictions":mem["recent_predictions"],"mistakes_to_not_repeat":mem["mistakes_to_not_repeat"],
  "episodic_tail":mem["episodic"][-5:]}
def bring_knights_alive():
 out={}
 for c in COINS:
  try:
   mem=build_knight_memory(c,event="brought alive: memory wired (identity/history/calibration/bar/past outcomes/mistakes/Nov28/dirt)")
   ls=mem.get("learning") or {}
   out[c]={"knight":mem["knight"],"alive":True,"settled":mem["own_stats"]["settled_unique_windows"],
    "accuracy":ls.get("accuracy"),"brier":ls.get("brier"),"memory_file":f"memory/{c}.json"}
   log(f"ALIVE {mem['knight']} ({c}) settled={out[c]['settled']} acc={ls.get('accuracy')} brier={ls.get('brier')} memory=memory/{c}.json+{c}.md model={MODELS.get(c)}")
  except Exception as e:log(f"ALIVE FAIL {c} {e!r}");out[c]={"knight":KNIGHTS[c]["name"],"alive":False,"err":repr(e)}
 STATUS["knights"]=out;save_status();return out
def llm(coin,feat,timeout=35,attempts=3):
 _kn=KNIGHTS[coin]
 prompt=(f"You are {_kn['name']}, {_kn['title']}, alive Number Five specialist for {coin.upper()} Polymarket 5-minute Up/Down. One coin only, your coin. "
 +KNIGHT_TRUST+" "+KNIGHT_MISSION+" "+ALL_EDGES+" "
 +"Your persistent memory is in feat.knight_memory: identity, history profile, calibration, bar learning, tickwise_bar_learning (how YOUR coin exact Tickwise upMid bar held vs outcome), recent predictions/outcomes, mistakes_to_not_repeat, Nov28/dirt lessons. USE IT: do not repeat your mistakes, respect your own calibration/bias, dirt-cheap 15->80 target. "
 "You studied this coin's entire Binance history profile, live chart, and the exact Tickwise up/down bar in feat.tickwise_bar (upMid, favoured side/pct, flips) below - Tickwise has the best bars, watch yours. feat.tickwise_bar_path is the bar trajectory shape this window; feat.bar_intuition + knight_memory.bar_intuition are your remembered episodes of similar shapes and whether the bar held. Develop an intuitive feeling from watching your bar: compare shape/velocity/flips to memory, let that gut feel move p_up, and start reason with feel:<shape>. "
 "Estimate probability price ends UP vs window open. Use quant z_move/p_up_normal_model heavily: move already banked vs remaining volatility decides late windows. WATCH THE BAR LEAN (bar_lean series sampled every 2s, lean_pct vs window open): which side it leans, flips side-to-side, persistence, velocity into the close. Late lean that holds vs remaining sigma is the right side; lean flipping against you in last seconds is a warning. Use bar_learning: how this coin bar historically behaved (late-lean hold rate, flip behaviour). ENGINEER LONGSHOTS (longshot_lens + longshot_learning): judge Binance/bar FIRST, never anchor p_up to the ask; then check the cheap token - if its ask is .15-.40, opposite ask <.85 (bar not fully opposite), and your independent prob for the cheap side is >=.50 (edge>=.15 vs ask), that is an engineered longshot: market price is stale vs spot lean persistence/velocity/remaining sigma, say LONGSHOT in reason. Never fight a bar >=85% opposite and Dirt-cheap 15->80: quant p_norm>=0.80 ask0.05-0.16 tau50-65 spread<=0.03 depth>=2x size is Nov28 ROI zone; Nov28 mean ROI +82.5%/trade target. Be calibrated, not overconfident. "
 "Reply ONLY JSON {\"p_up\":0.00,\"reason\":\"short\"}.\n"+json.dumps(feat))
 for attempt in range(attempts):
  model=MODELS[coin] if attempt<2 else FALLBACK[attempt%len(FALLBACK)]
  try:
   r=S.post("https://inference-api.nousresearch.com/v1/chat/completions",
    headers={"Authorization":"Bearer "+nextkey(),"Content-Type":"application/json"},
    json={"model":model,"messages":[{"role":"user","content":prompt}],"temperature":0.2,"max_tokens":160 if attempt==0 else 512,"tags":[f"user={coin}"]},timeout=timeout)
   if r.status_code==429:time.sleep(2);continue
   r.raise_for_status();_j=r.json();_ch=(_j.get("choices") or [{}])[0];txt=(_ch.get("message") or {}).get("content") or ""
   if not txt.strip():raise ValueError(f"empty llm content finish={_ch.get('finish_reason')} usage={_j.get('usage')}")
   a=txt.find("{");b=txt.rfind("}")
   if a>=0 and b>a:
    d=json.loads(txt[a:b+1]);return float(d["p_up"]),str(d.get("reason",""))[:160],model
   _m=re.search(r"p_up\D{0,4}(0?\.\d+|1(?:\.0+)?)",txt)  # AUDIT Dec13 23:41 salvage prose replies: 116 llm err/h, non-empty txt with no braces made txt[-1:0] empty -> bare JSONDecodeError, finish_reason diagnostic never fired
   if _m:return float(_m.group(1)),("salvaged-prose "+txt[:120])[:160],model
   raise ValueError(f"non-json llm content finish={_ch.get('finish_reason')} txt={txt[:160]!r}")
  except Exception as e:
   log(f"{coin} llm err {model} {e!r}");time.sleep(1)
 return None,"llm failed",MODELS[coin]
_WALLET_CACHE={"ts":0,"val":None}
def wallet():
 # AUDIT Dec16 12:41 paper wallet must not block/kill a mark: run_window
 # called the live balance read (no timeout, no try) before ANY coin
 # evaluated, 7 marks/window, in PAPER mode where bankroll is paper
 # equity and wal is only logged/status. A slow read ate 2-5s of every
 # mark (incl. the tau~35 dirt mark); a failed read raised out of
 # run_window after DONE was already marked, losing the whole mark.
 # Paper: cache 600s, fail-soft to last known (0.0 before first read).
 # Live: unchanged fresh read every call, errors still raise.
 if CFG.get("paper"):
  if _WALLET_CACHE["val"] is not None and time.time()-_WALLET_CACHE["ts"]<600:
   return _WALLET_CACHE["val"]
  try:
   v=_wallet_live()
  except Exception as e:
   log(f"paper wallet read deferred {e!r} (cached={_WALLET_CACHE['val']}, marks continue)")
   return _WALLET_CACHE["val"] if _WALLET_CACHE["val"] is not None else 0.0
  _WALLET_CACHE.update({"ts":time.time(),"val":v});return v
 return _wallet_live()
def _wallet_live():
 from py_clob_client_v2.clob_types import BalanceAllowanceParams,AssetType
 creds=live_creds.load();client,_=live_creds.make_client(creds)
 ba=client.get_balance_allowance(BalanceAllowanceParams(asset_type=AssetType.COLLATERAL))
 return float(ba.get("balance",0))/1e6
def poly_outcome(coin,window):
 """True Polymarket resolution (1=Up won, 0=Down won) or None if unresolved.
 ROOT FIX Dec13: learning outcomes were settled on the Binance 5m candle, but
 Polymarket resolves on its own reference -- 26/147 bar-era rows (17.7%)
 disagreed, incl. BTC+DOGE 04:05 Down fills the bar showed fully Up. The
 ledger was teaching calibration the opposite of what actually paid."""
 try:
  r=S.get("https://gamma-api.polymarket.com/events",params={"slug":f"{coin}-updown-5m-{window}"},timeout=10).json()
  mk=r[0]["markets"][0]
  if True:  # Dec16 fix gamma closed lags, decisive prices settle after window+330
   prices=json.loads(mk.get("outcomePrices") or "[]")
   if prices and max(float(x) for x in prices)>0.99:
    return 1 if float(prices[0])>0.99 else 0
 except Exception:pass
 return None
_SETTLE_BAD_LOGGED=[0]
def settle_pending():
 # AUDIT Dec16 04:41 append-only settlement. Was: full 43MB/37k-row parse
 # EVERY window (run_window, 7 marks/window) + whole-file os.replace rewrite
 # whenever outcomes landed - latency at window start inside the dirt hunt,
 # growing ~14MB/day, and each rewrite forced the 03:41 cache to rescan.
 # Now: pending keys come from the incremental cache index, outcomes are
 # appended as compact _outcome_only records under LEARNING_LOCK (appends
 # during the network phase and corrupt lines are never touched), and the
 # cache merges them into the pending rows in file order - identical
 # settled semantics. Thresholds unchanged: poly after window+330, Binance
 # fallback only after window+1800 on the exact candle, flagged.
 p=os.path.join(HERE,"learning.jsonl")
 if not os.path.exists(p):return
 _sc=_settled_cache();pending=_sc["pending"]
 if _sc["bad"]>_SETTLE_BAD_LOGGED[0]:
  log(f"settle learning corrupt lines skipped={_sc['bad']} (append-only settle never rewrites them)")
  _SETTLE_BAD_LOGGED[0]=_sc["bad"]
 updates={};now=time.time();cache={}
 for (win,coin),rows in pending.items():
  try:win=float(win)
  except Exception:continue
  if now<=win+330:continue
  key=(rows[0].get("window"),coin)
  if key not in cache:cache[key]=poly_outcome(coin,key[0])
  out=cache[key]
  if out is not None:
   updates[key]=(out,"polymarket_resolution");continue
  if now>win+1800:  # Binance fallback only after 30min unresolved, flagged
   try:
    ks=klines(coin,"5m",1,start_ms=int(win)*1000)
    if not ks or ks[0][0]!=int(win)*1000:continue  # never settle on wrong candle
    k=ks[0]
    updates[key]=(1 if float(k[4])>=float(k[1]) else 0,"binance_fallback")
   except Exception as e:log(f"settle err {e!r}")
 if updates:
  applied=sum(len(pending.get(k,[])) for k in updates)
  try:
   with LEARNING_LOCK:
    with open(p,"a") as f:
     for (win,coin),(out,src) in updates.items():
      f.write(json.dumps({"window":win,"coin":coin,"outcome":out,"outcome_src":src,"_outcome_only":True})+"\n")
  except Exception as e:
   log(f"settle outcome append deferred {e!r} (pending kept, recomputed next settle)");return
  log(f"settle learning appended outcomes keys={len(updates)} rows={applied}")
  for _c in COINS:
   try:build_knight_memory(_c,event="settlement: memory refreshed from outcomes")
   except Exception as e:log(f"{_c} memory settle err {e!r}")
STATUS={"agents":{},"trades":[],"wallet":None,"mode":"PAPER","paper":True}
PRED={};PRED_HIST={};NOV28_LAST={};WATCH_SKIP=set();FAV_REQUOTE_LAST={}  # Dec16 fav-conversion cooldown
def _watch_log(ts,coin,reason,detail=""):
 _k=(ts,coin,reason)
 if _k not in WATCH_SKIP:
  WATCH_SKIP.add(_k);log(f"watcher {reason} {coin} {detail}")  # Dec16 freq: silent watcher continues logged once/window/coin/reason
BOOK_STATE={};SPOT_HIST={};SPOT_LOCK=threading.Lock();PCONS_CACHE={};PCONS_BACKFILL={}  # Dec16 Nov28 pcons training: 1-2s spot history for TWAP60 conservative prob  # PRED_HIST: per-coin mark snapshots for additive edge tags (Dec16)  # AUDIT Dec14 02:41 heartbeat must not mask unseeded/stale books
def save_status():
 try:
  try:
   _c=json.load(open(os.path.join(HERE,"config.json")));STATUS["paper"]=bool(_c.get("paper"));STATUS["mode"]="PAPER" if STATUS["paper"] else "LIVE"
  except:pass
  STATUS["updated_ms"]=int(time.time()*1000)
  _atomic_json(os.path.join(HERE,"status.json"),STATUS)
 except:pass
CFG={'kill': False, 'paper': True, 'edge': 0.02, 'stake_pct': 0.05, 'max_window_stake_pct': 0.25, 'voice': True, 'sound': True, 'coin_edge': {'bnb': 0.03, 'eth': 0.01, 'hype': 0.02}, 'prob_floor': 0.55, 'max_same_side': 3, 'paper_fee_rate': 0.01, 'fee_rate': 0.01, 'coin_fee_rate': {'btc': 0.05}, 'cashout_min_net_pct': 0.05, 'cashout_min_net_pct_late': 0.02, 'cashout_slippage': 0.01, 'lean_fav_min_pct': 60, 'lean_cheap_ask_max': 0.16, 'lean_opp_block_pct': 90, 'longshot_ask_min': 0.05, 'longshot_ask_max': 0.16, 'longshot_prob_min': 0.8, 'longshot_edge_min': 0.08, 'paper_bank_usd': 95, 'paper_epoch': 6, 'longshot_only': True, 'hold_to_settlement': True, 'paper_order_latency_s': 1.2, 'paper_depth_haircut': 0.3, 'longshot_opp_max': 0.9, 'longshot_shrink_min': 0.45, 'longshot_shrink_btc_min': 0.52, 'longshot_shrink_edge_min': 0.08, 'dirt_ask_min': 0.05, 'dirt_ask_max': 0.16, 'dirt_prob_min': 0.8, 'dirt_opp_max': 0.92, 'nov28_ask_max': 0.16, 'nov28_prob_min': 0.8, 'nov28_edge_min': 0.2, 'dirt_tau_min': 35, 'dirt_tau_max': 90, 'osc_score_min': 0, 'judgment_enabled': True, 'judgment_test_mult': 0.5, 'nov28_mode_enabled': True, 'seven_mid_enabled': True, 'seven_fav_enabled': True}  # AUDIT Dec14 12:41 fallback defaults mirror righteous dirt gates; torn config must never widen ask/prob
def load_cfg():
 # AUDIT Dec14 12:41: retry torn reads, log failure, keep last-good righteous CFG (never silent widen)
 for _i in range(20):
  try:CFG.update(json.load(open(os.path.join(HERE,"config.json"))));return CFG
  except Exception as e:
   if _i==19:log(f"load_cfg FAILED keeping last-good righteous CFG: {e}")
   time.sleep(0.05)
 return CFG
def bet_badge(paper=True,longshot=False):
 # the operator Dec13: every bet alert carries a badge (voice/log/dashboard/reports)
 return ("ðŸŽ¯âš”ï¸ PAPER LONGSHOT" if longshot else "âš”ï¸ PAPER BET") if paper else ("ðŸŽ¯âš”ï¸ LIVE LONGSHOT" if longshot else "âš”ï¸ LIVE BET")
def taker_fee(coin,shares,price,meta=None):
 rate=fee_rate_for(coin,meta);exp=1.0
 if meta and meta.get("_fee_exponent") is not None:
  try:exp=float(meta["_fee_exponent"])
  except:pass
 if not (0<price<1) or shares<=0:return 0.0
 return max(0.00001,round(shares*rate*(price*(1-price))**exp,5))  # protocol: 5dp, min 0.00001
def fee_rate_for(coin,meta=None):
 # Polymarket taker fee = shares*rate*p*(1-p); BTC 5m rate 0.05, other crypto 5m 0.01
 # (gamma feeSchedule verified Dec 13). Meta carries the market's own rate when known.
 if meta and meta.get("_fee_rate") is not None:
  try:return float(meta["_fee_rate"])
  except:pass
 return float(CFG.get("coin_fee_rate",{}).get(coin,CFG.get("fee_rate",CFG.get("paper_fee_rate",0.01))))
NOV28_BETTER_RULE=("the trader main book = Nov28 Tickwise continuous pcons(TWAP60) both-sides bands "
 "PLUS knight judgment/bar intuition/memory/autonomy/mid-fav, profitable edges only (the operator Dec16 16:33: "
 "'November 28 version of tick wise, but even better'). Cadence: 1s dirt monitor both sides + 1s watcher "
 "(dirt+mid/fav) + LLM marks. Tiers tau35-80 spread<=.05 edge=pcons-ask-fee: dirt .05-.16 pcons>=.80 opp<.92 "
 "edge>=.03 stacked1.5x; mid .35-<.60 pcons>=.90 edge>=.08 1.0x; fav .60-.92 pcons>=.97 edge>=.03 0.5x. "
 "Judgment/bar/memory/autonomy sit ON TOP (mid/fav prob>=.90 score>=8 bar confluence osc>=0; dirt autonomy "
 "tau35-90, nov28 tag only tau35-80 predicate). BANNED gap .16-.35 and tau<35 unless a forward test proves "
 "them (halves+slip); ask<.05/>.92 and Nov28 wholesale banned. Tag nov28_mode+band, band_stats by bank.")
def nov28_band_of(ask):
 # NOV28_MODE band by ask only (Dec16 backtest): .60 is fav, not mid.
 if ask is None:return None
 if 0.05<=ask<=0.16:return "dirt"
 if 0.16<ask<0.35:return "gap"
 if 0.35<=ask<0.60:return "mid"
 if 0.60<=ask<=0.92:return "fav"
 return None
def nov28_mode_band(ask,pcons,tau,spread=None,opp_ask=None,fee_rate=None):
 """Exact profitable NOV28_MODE predicate (backtest 2026-12-16): tau35-80,
 spread<=.05 (None=unknown at judgment, enforced at requote/fill),
 edge=pcons-ask-fee_rate*ask*(1-ask); dirt .05-.16 pcons>=.80 opp<.92
 edge>=.03 ROI+282.6 n7; mid .35-<.60 pcons>=.90 edge>=.08 +32.8 n11;
 fav .60-.92 pcons>=.97 edge>=.03 +4.7 n21. Gap .16-.35 / tau<35 /
 ask<.05 or >.92 / wholesale BANNED (halves+slip fail)."""
 if not CFG.get("nov28_mode_enabled",True):return None
 if ask is None or pcons is None or tau is None or not (35<=tau<=80):return None
 if spread is not None and spread>0.05:return None
 _fee=(0.01 if fee_rate is None else float(fee_rate))*ask*(1-ask);_edge=pcons-ask-_fee
 if 0.05<=ask<=0.16 and pcons>=0.80 and (opp_ask is None or opp_ask<0.92) and _edge>=0.03:return "dirt"
 if 0.35<=ask<0.60 and pcons>=0.90 and _edge>=0.08:return "mid"
 if 0.60<=ask<=0.92 and pcons>=0.97 and _edge>=0.03:return "fav"
 return None
def nov28_stake_mult(band,stacked=False):
 # Backtested sizing on 5% base: dirt stacked 1.5x (cap 7.5%), mid 1.0x, fav 0.5x.
 if band=="fav":return 0.5
 if band=="dirt" and stacked:return 1.5
 return 1.0
def net_cashout(coin,shares,stake,sell_price,meta=None,entry_price=None):
 """Net sell economics after BOTH taker fees. Cost basis = stake actually spent
 (entry_price defaults stake/shares, the real fill price, NOT the limit cap)."""
 shares=float(shares or 0);stake=float(stake or 0);sell_price=float(sell_price or 0)
 entry=float(entry_price) if entry_price else (stake/shares if shares else 0)
 rate=fee_rate_for(coin,meta)
 buy_fee=shares*rate*entry*(1-entry) if 0<entry<1 else 0.0
 sell_fee=shares*rate*sell_price*(1-sell_price) if 0<sell_price<1 else 0.0
 proceeds=shares*sell_price-sell_fee
 net=proceeds-stake-buy_fee
 return {"entry":round(entry,4),"sell_price":round(sell_price,4),"fee_rate":rate,
  "buy_fee":round(buy_fee,4),"sell_fee":round(sell_fee,4),"fees":round(buy_fee+sell_fee,4),
  "proceeds_net":round(proceeds,4),"net":round(net,4),
  "net_pct":round(net/stake,4) if stake else 0.0}
def cashout_gate(coin,shares,stake,bid,tau,meta=None,entry_price=None):
 """the operator Dec 13: only sell at a real profit AFTER fees+slippage. Gate is judged at
 the WORST fill we will accept (min_price = bid - cashout_slippage), not the bid,
 so a fill at min_price still clears the bar. Early sells need +5% net of stake;
 inside the last 25s a +2% net lock is enough (still after all fees/slippage)."""
 slip=float(CFG.get("cashout_slippage",0.01))
 min_price=round(max(0.01,bid-slip),2)
 econ=net_cashout(coin,shares,stake,min_price,meta,entry_price)
 need=float(CFG.get("cashout_min_net_pct_late",0.02) if tau<25 else CFG.get("cashout_min_net_pct",0.05))
 econ.update({"min_price":min_price,"need_net_pct":need,"ok":econ["net_pct"]>=need})
 return econ
# --- voice + sound announcing (PC speakers, SAPI + winsound, queued serially) ---
ANN_Q=queue.Queue()
def _announce_worker():
 while True:
  text=ANN_Q.get()
  try:
   load_cfg()
   if CFG.get("sound",True):
    try:
     import winsound;winsound.Beep(880,150);winsound.Beep(1320,120)
    except Exception as e:log(f"announce beep err {e!r}")
   if CFG.get("voice",True):
    safe=text.replace("'","")
    ps=("Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;$s.Rate=1;"
        f"$s.Speak('{safe}')")
    kw={'creationflags':0x08000000} if os.name=='nt' else {}
    r=subprocess.run(["powershell","-NoProfile","-Command",ps],capture_output=True,text=True,timeout=30,**kw) if os.name=='nt' else subprocess.run(["say",safe],capture_output=True,text=True,timeout=30) if shutil.which('say') else subprocess.run(["espeak",safe],capture_output=True,text=True,timeout=30) if shutil.which('espeak') else type('R',(),{'returncode':0,'stderr':''})()
    log(f"ANNOUNCE {'ok' if r.returncode==0 else 'FAIL '+r.stderr[-200:]}: {text}")
   else:log(f"ANNOUNCE sound-only (voice off): {text}")
  except Exception as e:log(f"announce err {e!r}: {text}")
  ANN_Q.task_done()
threading.Thread(target=_announce_worker,daemon=True).start()
def announce(text):
 ANN_Q.put(str(text)[:180])
def bank_reporting(paper_equity=None):
 # the operator Dec16 18:14: if the trader wins the resting limit, primary bank/reporting
 # switches to the LIVE wallet bank; paper continues as shadow only. The
 # resting-limit state file is the switch record (continuation_live flips
 # there on the settled win); before that primary stays paper.
 st={}
 try:st=json.load(open(os.path.join(HERE,"resting_limit_state.json"),encoding="utf-8-sig"))
 except Exception:st={}
 primary=st.get("primary_bank") if st.get("primary_bank") in ("live","paper") else ("live" if st.get("continuation_live") else "paper")
 live_bank=st.get("live_bank")
 if live_bank is None:live_bank=_WALLET_CACHE.get("val") if _WALLET_CACHE.get("val") is not None else STATUS.get("wallet")
 if paper_equity is None:paper_equity=(STATUS.get("paper_stats") or {}).get("equity")
 primary_equity=live_bank if (primary=="live" and live_bank is not None) else paper_equity
 return {"primary_bank":primary,"reporting_bank":primary,"paper_shadow":primary=="live",
  "continuation_live":bool(st.get("continuation_live")),"cap_removed":bool(st.get("cap_removed")),
  "live_bank":live_bank,"live_bank_ts":st.get("live_bank_ts"),
  "primary_bank_switch_ts":st.get("primary_bank_switch_ts"),
  "live_wins":int(st.get("live_wins") or 0),"live_losses":int(st.get("live_losses") or 0),
  "paper_equity":paper_equity,"primary_equity":primary_equity}
def check_announce_test():
 p=os.path.join(HERE,"announce_test.txt")
 try:
  if os.path.exists(p):
   txt=open(p).read().strip() or "Trader voice announcing works"
   os.remove(p);log(f"announce test triggered: {txt}");announce(txt)
 except Exception as e:log(f"announce test err {e!r}")
TRADED={};EXECUTED={};SIDES={};WINDOW_STAKES={};EXEC_LOCK=threading.Lock()
def expected_stake(base,m,ask=None):
 # AUDIT Dec16 16:41 actual-stake accounting: window cap counted TRADED x base
 # while real stakes are 0.5x TEST-SMALL/fav, 1.0x mid, 1.5x stacked dirt -
 # fav/test-small fills were overcounted (cap blocked righteous fills, costing
 # fills/day) and stacked dirt undercounted (25% window cap could reach 37.5%).
 # Live executor also ignored _stake_mult entirely (TEST-SMALL/fav filled full,
 # stacked dirt filled 1.0x) so paper proof would not transfer live.
 _mult=float(m.get("_stake_mult",1.0) or 1.0)
 if m.get("_tier")=="seven_mid":_mult=nov28_stake_mult("mid")
 elif m.get("_tier")=="seven_fav":_mult=nov28_stake_mult("fav")
 if m.get("_tier")=="seven_fav_early":_mult=0.5  # AUDIT Dec17 00:41 early-fav size parity: forward 5W/0L ROI+22.9% (cost6.05 pnl+1.386) + backtest tau110-180 n28 ROI+11.3 halves+/ tau180-240 n20 +19.6 halves+; quarter test passed, half = late-fav parity, kill/review next-10 ROI<=0
 if m.get("_lean_flip_test_small") or m.get("_bar_test_small"):_mult=min(_mult,0.5)  # Dec16 lean-flip / Dec17 bar flippy+dirt<15 downgrade half-size in cap accounting too
 _ask=m.get("_ask") if ask is None else ask;_pcs=m.get("_pcons_side")
 if (longshot_only() and _ask is not None and 0.10<=_ask<=0.16 and (m.get("_prob") or 0)>=0.80
     and _pcs is not None and _pcs>=0.80 and _mult>=1.0 and m.get("_judgment_verdict")!="TEST-SMALL"):
  _mult*=1.5  # stacked dirt, same predicate paper_fill applies at requote
 return max(1.0,round(base*_mult,2))
def window_spent(ts,base):
 # reserved/actual stakes this window; unknown (pre-patch restart seed) = base
 _st=WINDOW_STAKES.get(ts,{})
 return round(sum(_st.get(c,base) for c in TRADED.get(ts,set())),2)
def side_counts(ts):
 # sides of claimed/filled coins this window (main+watcher, seeded on restart)
 counts={}
 for s in SIDES.get(ts,{}).values():
  if s:counts[s]=counts.get(s,0)+1
 return counts
def claim(ts,coins,sides=None,stakes=None):
 # atomic: claim coin-window slots before any execute; main+watcher share this gate.
 # Same-side cap enforced HERE under lock, seeded from SIDES (prior fills this window),
 # so watcher fills count against main and vice versa. Max CFG max_same_side per side.
 pairs=list(zip(coins,sides)) if sides else [(c,None) for c in coins]
 with EXEC_LOCK:
  cap=CFG.get("max_same_side",3);counts=side_counts(ts);got=[]
  for c,s in pairs:
   if c in EXECUTED.get(ts,set()):continue
   if s and counts.get(s,0)>=cap:log(f"same-side cap claim reject {c} {s} counts={counts}");continue
   got.append(c);EXECUTED.setdefault(ts,set()).add(c);TRADED.setdefault(ts,set()).add(c)
   if stakes and c in stakes:WINDOW_STAKES.setdefault(ts,{})[c]=float(stakes[c])
   if s:SIDES.setdefault(ts,{})[c]=s;counts[s]=counts.get(s,0)+1
  return got
def release(ts,coins):
 # missed fill -> free slot so the other path may retry; filled slots stay claimed forever
 with EXEC_LOCK:
  for c in coins:EXECUTED.get(ts,set()).discard(c);TRADED.get(ts,set()).discard(c);SIDES.get(ts,{}).pop(c,None);WINDOW_STAKES.get(ts,{}).pop(c,None)
def daily_pnl():
 # realized today from FILLED bets in trades.jsonl joined to settled learning outcomes
 outcomes={k:r["outcome"] for k,r in _settled_cache()["allby"].items()}  # AUDIT Dec16 03:41 incremental cache
 cashouts={}
 try:
  for line in open(os.path.join(HERE,"cashouts.jsonl")):
   c=json.loads(line);cashouts[(c["window"],c["coin"])]=c
 except:pass
 tot=0.0;today=time.strftime("%Y-%m-%d")
 try:
  import re as _re
  for line in open(os.path.join(HERE,"trades.jsonl")):
   t=json.loads(line)
   if time.strftime("%Y-%m-%d",time.localtime(t["window"]))!=today:continue
   if t["window"]<CFG.get(0):continue
   oks=_re.findall(r"'ok': (True|False)",t.get("result",""));stake=t.get("stake",1.0)
   for b,ok in zip(t.get("bets",[]),oks):
    if ok!="True":continue
    co=cashouts.get((t["window"],b["_coin"]))
    if co is not None:
     # net of buy+sell taker fees when recorded; legacy rows estimated the same way
     if co.get("net_est") is not None:tot+=co["net_est"]
     else:tot+=net_cashout(b["_coin"],co.get("shares",0),co.get("stake",stake),co.get("bid",0))["net"]
     continue
    out=outcomes.get((t["window"],b["_coin"]))
    if out is None:continue
    won=(b["_side"]=="Up")==bool(out)
    tot+=stake*(1.0/max(b.get("limit",0.5),0.01)-1) if won else -stake
 except Exception as e:log(f"daily_pnl err {e!r}")
 return tot

# --- realistic paper: requote after LLM latency, walk book depth, FOK fill/no-fill,
# spread+slippage in VWAP, taker fee 0.01*p*(1-p)/share (measured 271 live fills),
# cash-out at bid depth FAK partial, settlement payout, separate paper equity ---
PAPER_LOCK=threading.Lock()
def paper_state(wal=None):
 # AUDIT Dec14 10:41 FAIL-CLOSED: unlocked readers (watcher/main/settle)
 # raced non-atomic paper_save writes; a torn read reset epoch to $95 and
 # wiped open positions. Retry parse, create fresh ONLY if file missing,
 # raise (never reset) if an existing state file stays unparseable.
 p=os.path.join(HERE,"paper_state.json")
 for _i in range(20):
  try:return json.load(open(p))
  except FileNotFoundError:break
  except Exception:time.sleep(0.05)
 else:
  log("paper_state UNPARSEABLE after retries - refusing epoch reset (fail closed)");raise RuntimeError("paper_state.json unparseable; refusing reset")
 if os.path.exists(p):
  log("paper_state exists but unreadable - refusing epoch reset (fail closed)");raise RuntimeError("paper_state.json unreadable; refusing reset")
 bank=float(CFG.get("paper_bank_usd",95.0));st={"epoch":int(CFG.get("paper_epoch",3)),"equity":bank,"start_equity":bank,
     "realized":0.0,"wins":0,"losses":0,"fills":0,"no_fills":0,"fees":0.0,"slippage_cost":0.0,
     "cashouts":0,"open":{},"daily":{},"started":int(time.time())}
 _atomic_json(p,st);return st
def paper_save(st):
 for _k in ("tag_stats","band_stats","nov28_band_stats"):st.setdefault(_k,{})
 for _b in ("dirt","mid","fav"):
  st["band_stats"].setdefault(_b,{"fills":0,"wins":0,"losses":0,"pnl":0.0})
  st["nov28_band_stats"].setdefault(_b,{"fills":0,"wins":0,"losses":0,"pnl":0.0})
 _ks=st.setdefault("knight_stats",{})
 for _c in COINS:_ks.setdefault(_c,{"fills":0,"wins":0,"losses":0,"pnl":0.0,"wins_today":0,"day":time.strftime("%Y-%m-%d")})
 STATUS["paper_stats"]={k:st[k] for k in ("epoch","equity","start_equity","realized","wins","losses","fills","no_fills","fees","cashouts") if k in st}
 STATUS["paper_stats"]["open"]=len(st.get("open",{}))
 STATUS["paper_stats"].update({"nov28_mode":bool(CFG.get("nov28_mode_enabled",True)),"tag_stats":st.get("tag_stats",{}),"band_stats":st.get("band_stats",{}),"nov28_band_stats":st.get("nov28_band_stats",{}),"knight_stats":st.get("knight_stats",{})})
 _rep=bank_reporting(st.get("equity"));STATUS.update(_rep);STATUS["paper_stats"].update(_rep)
 _atomic_json(os.path.join(HERE,"paper_state.json"),st)
 save_status()
def paper_event(ev):
 try:
  with open(os.path.join(HERE,"paper_trades.jsonl"),"a") as f:f.write(json.dumps(ev)+chr(10))
 except Exception as e:log(f"paper event err {e!r}")
BOOK_TS={}
def book_depth(token):
 b=S.get("https://clob.polymarket.com/book",params={"token_id":token},timeout=5).json()
 try:BOOK_TS[token]=float(b.get("timestamp",0))/1000.0
 except:BOOK_TS[token]=0
 asks=sorted((float(x["price"]),float(x["size"])) for x in b.get("asks",[]))
 bids=sorted(((float(x["price"]),float(x["size"])) for x in b.get("bids",[])),reverse=True)
 return asks,bids
def walk(levels,shares,limit=None,min_price=None):
 """VWAP walking depth. Returns (filled_shares, vwap, proceeds_or_cost)."""
 filled=0.0;total=0.0
 for px,sz in levels:
  if limit is not None and px>limit:break
  if min_price is not None and px<min_price:break
  take=min(sz,shares-filled);filled+=take;total+=take*px
  if filled>=shares-1e-9:break
 return filled,(total/filled if filled else 0.0),total
def paper_fill(ts,m,stake,wal,source="main"):
 """Simulate live path: requote NOW (post-LLM latency), edge recheck, limit=ask+0.03,
 FOK: full depth within limit or no fill. Returns meta or None."""
 t0=time.time()
 _mult=float(m.get("_stake_mult",1.0))
 if m.get("_tier")=="seven_mid":_mult=nov28_stake_mult("mid")  # NOV28 sizing: mid 1.0x (not TEST-SMALL half)
 elif m.get("_tier")=="seven_fav":_mult=nov28_stake_mult("fav")  # fav 0.5x half-size
 if m.get("_tier")=="seven_fav_early":_mult=0.5  # AUDIT Dec17 00:41 early-fav half-size parity (see expected_stake); paper_fill must match cap accounting
 if m.get("_lean_flip_test_small") or m.get("_bar_test_small"):_mult=min(_mult,0.5)  # Dec16 lean-flip / Dec17 bar downgrade = TEST-SMALL, tier mult must not undo it
 stake=max(1.0,round(stake*_mult,2))  # judgment TEST-SMALL half stake; NOV28 band mult above
 _lat=float(CFG.get("paper_order_latency_s",1.2))  # signing+POST+match latency live path pays
 if ts+300-synced_now()<_lat+5:
  paper_event({"window":ts,"coin":m["_coin"],"side":m["_side"],"event":"no_fill","reason":"tau_too_late_for_latency","paper":True,"ts":t0});log(f"PAPER no-fill tau too late {m['_coin']}");return None
 time.sleep(_lat)  # book moves during order flight; requote AFTER, like live
 try:asks,bids=book_depth(m["token"])
 except Exception as e:log(f"PAPER requote err {m['_coin']} {e!r}");asks,bids=[],[]
 ask=asks[0][0] if asks else None;bid=bids[0][0] if bids else None
 base={"window":ts,"coin":m["_coin"],"side":m["_side"],"prob":m["_prob"],"signal_ask":m["_ask"],
       "requote_ask":ask,"bid":bid,"spread":round(ask-bid,3) if ask and bid else None,
       "stake":stake,"source":source,"ts":t0,"paper":True,"longshot":bool(m.get("_longshot")),"edge_path":m.get("_edge_path"),"osc":m.get("_osc"),"tau":m.get("_tau"),"pred_age":m.get("_pred_age"),"bar_fav_ours":m.get("_bar_fav_ours"),"judgment_score":m.get("_judgment_score"),"judgment_verdict":m.get("_judgment_verdict"),"confluences":m.get("_confluences"),"invalidation":m.get("_invalidation"),"alignment":m.get("_alignment"),"pcons":m.get("_pcons"),"pcons_side":m.get("_pcons_side"),"seven_judgment":bool(m.get("_seven_judgment")),"tier":m.get("_tier"),"nov28_mode":bool(m.get("_nov28_mode")),"band":m.get("_band") or ("mid" if m.get("_tier")=="seven_mid" else "fav" if m.get("_tier")=="seven_fav" else nov28_band_of(ask)),"opp":m.get("_opp"),"stake_mult":_mult,"badge":bet_badge(True,bool(m.get("_longshot")))}
 # Dec17 bar-honor FRESH requote choke (main+watcher shared): signal bar goes
 # stale in seconds; recompute bar_path now. Veto dead/trap/bar-against-fav/
 # fading-ours; flippy tier or dirt fav_ours<15 halves stake, never stacks.
 _fbp=bar_path_summary(ts,m["_coin"]);_fbh=bar_honor(m["_side"],ask,m.get("_tier"),_fbp)
 base["bar_fresh_shape"]=_fbh["shape"];base["bar_fresh_fav_ours"]=_fbh["fav_ours"];base["bar_fresh_action"]=_fbh["action"]
 if _fbh["action"]=="veto":
  with PAPER_LOCK:
   st=paper_state(wal);st["no_fills"]+=1;paper_save(st)
  paper_event(dict(base,event="no_fill",reason="bar_trap_veto",bar_reasons=_fbh["reasons"]));log(f"PAPER no-fill BAR-TRAP-VETO {m['_coin']} {m['_side']} ask={ask} shape={_fbh['shape']} fav_ours={_fbh['fav_ours']} reasons={_fbh['reasons']}");return None
 if _fbh["action"]=="test_small" and stake>1.0:
  stake=max(1.0,round(stake*0.5,2));base["stake"]=stake;base["bar_test_small"]=True;m=dict(m,_bar_test_small=True,_judgment_verdict="TEST-SMALL")
  log(f"PAPER BAR-DOWNGRADE test-small {m['_coin']} {m['_side']} ask={ask} shape={_fbh['shape']} fav_ours={_fbh['fav_ours']} stake={stake}")
 need=m.get("_need",CFG.get("edge",0.02)+CFG.get("coin_edge",{}).get(m["_coin"],0))  # watcher need already in _need/watcher gate; +0.03 surcharge double-counted and killed fills
 _birth_ok=bool(m.get("_longshot")) and m["_prob"]>=float(CFG.get("longshot_prob_min",0.80)) and ask is not None and float(CFG.get("longshot_ask_min",0.05))<=ask<=float(CFG.get("longshot_ask_max",0.28)) and m["_prob"]-ask>=float(CFG.get("longshot_edge_min",0.08))  # AUDIT Dec13 16:41 birth-path parity: watcher/main birth via bar_div/nov28 set _longshot, requote judged only longshot_ok/dirt_ok so bar-div intents (prob<.55) could never fill in paper while live would execute; requote still must stay cheap (ask floor/cap) with edge
 _auto_ok=bool(m.get("_seven_judgment")) and ask is not None and 0.05<=ask<=0.16 and m["_prob"]>=0.80
 _tier=m.get("_tier");_tier_ok=False
 if _tier in ("seven_mid","seven_fav") and ask is not None:
  _pcf=nov28_pcons(m["_coin"],ts);_pcsf=pcons_side(_pcf,m["_side"]);base["pcons"]=_pcf;base["pcons_side"]=_pcsf
  _want="mid" if _tier=="seven_mid" else "fav"
  _tier_ok=bool(m["_prob"]>=0.85 and (m.get("_osc") is None or m.get("_osc")>=0) and nov28_mode_band(ask,_pcsf,m.get("_tau"),spread=base.get("spread"),opp_ask=m.get("_opp"),fee_rate=fee_rate_for(m["_coin"],m))==_want)
  # AUDIT Dec16 21:41 requote-improvement parity: BTC mid TAKE ask.36 pcons.98 died
  # requote ask IMPROVED to .33 (gap) fresh pcons still .98 spread.01 - band floor
  # re-imposed at requote kills cheaper fills; live requote (1646) fills it (tier
  # bypass, drop<=.05 stale guard). Bounded: ask<=signal, drop<=.05, ask>=.05 trap
  # ban stands, fresh pcons/edge/spread/tau substance identical to tier predicate.
  if not _tier_ok and m["_prob"]>=0.85 and (m.get("_osc") is None or m.get("_osc")>=0) and _pcsf is not None and m.get("_tau") is not None and 35<=m["_tau"]<=80 and base.get("spread") is not None and base["spread"]<=0.05 and 0.05<=ask<=m["_ask"] and m["_ask"]-ask<=0.05:
   _pf,_em=(0.90,0.08) if _want=="mid" else (0.97,0.03)
   _tier_ok=bool(_pcsf>=_pf and _pcsf-ask-fee_rate_for(m["_coin"],m)*ask*(1-ask)>=_em)
   if _tier_ok:log(f"PAPER requote-improvement tier survive {m['_coin']} {m['_side']} tier={_tier} signal_ask={m['_ask']} requote_ask={ask} pcons_side={_pcsf}")  # exact NOV28: tau35-80 spread<=.05 edge-fee mid>=.08/fav>=.03, fresh pcons
  base["nov28_mode"]=_tier_ok;base["band"]=_want
 if _tier=="seven_fav_early" and ask is not None:
  # Dec16 22:32 the operator perfect early reads died LONGSHOT-ONLY, ask None/.97 by
  # tau75. Learning settled first-qualifying/window: fav prob>=.85 edge>=.08
  # osc>=0 tau110-180 n28 ROI+11.3 halves +15.0/+7.5 slip1c +9.9; tau80-110
  # -8.6 and edge>=.05 tau80-180 -2.1 stay banned. Forward TEST quarter-size.
  # Requote must still be righteous: ask .60-.92 spread<=.05 edge>=.05,
  # bounded move vs signal (rise<=.02, drop<=.05), osc>=0. No pcons floor
  # loosened (early pcons rarely .97; this is knight-prob tier, tagged apart).
  _fpn,_fosc=fresh_quant(m["_coin"],ts);_fo=(_fosc or {}).get("score_up");_fos=None if _fo is None else (_fo if m["_side"]=="Up" else -_fo);_pcf=nov28_pcons(m["_coin"],ts);base["pcons"]=_pcf;base["pcons_side"]=pcons_side(_pcf,m["_side"]);base["fresh_osc"]=_fos
  _tier_ok=bool(m["_prob"]>=0.85 and _fos is not None and _fos>=0 and 0.60<=ask<=0.92 and base.get("spread") is not None and base["spread"]<=0.05 and m["_prob"]-ask>=0.05 and ask<=m["_ask"]+0.02 and m["_ask"]-ask<=0.05)
  base["nov28_mode"]=False;base["band"]="fav";base["early_fav"]=True
  if _tier_ok:log(f"PAPER early-fav requote survive {m['_coin']} {m['_side']} signal_ask={m['_ask']} requote_ask={ask} prob={m['_prob']} tau={m.get('_tau')}")
 _ls_requote=longshot_ok(m["_prob"],ask,coin=m.get("_coin"),osc_score=m.get("_osc")) or dirt_ok(m["_prob"],ask,osc_score=m.get("_osc")) or _birth_ok or _auto_ok or _tier_ok  # AUDIT Dec14 13:41 osc parity: osc_ok(None) always False, birth_ok masked  # longshot birth: ask collapsing INTO .15-.40 is the engineered moment, not stale-prob (opp/bar checked upstream)
 if longshot_only() and ask is not None and ask<=float(CFG.get("dirt_ask_max",0.16)) and m["_prob"]>=float(CFG.get("dirt_prob_min",0.80)):  # AUDIT Dec14 06:41 all-source dirt fresh-quant (watcher pred_ask None / drop<=5c / age<=75s bypassed collapse branch)
  # AUDIT Dec14 05:41 MAIN COLLAPSE-STALE-PROB parity: watcher vetoed eth Down
  # 05:19 stale prob .907 fresh .483, main then tried same side prob .97 ask .16
  # (requote .85 saved it). Dirt sniper is quant prob>=.80; LLM prob>=.80 at
  # ask<=.16 is reference mismatch until fresh quant confirms banked move.
  _fpn,_fosc=fresh_quant(m["_coin"],ts);_fprob=None if _fpn is None else (_fpn if m["_side"]=="Up" else round(1-_fpn,3))
  _pc=nov28_pcons(m["_coin"],ts);_pcs=pcons_side(_pc,m["_side"]);base["pcons"]=_pc;base["pcons_side"]=_pcs
  # Dec16 Nov28 train: dirt confirmation = fresh p_norm>=.80 OR Nov28 pcons>=.80
  # (same bar, conservative TWAP model, backtest predicate +95.6% n19). Either
  # fresh collapse/bar-lock veto regardless pcons Dec16
  if _fprob is None or _fprob<0.50 or (m.get("_bar_fav_ours") is not None and m.get("_bar_fav_ours")<10) or ((_fprob<float(CFG.get("dirt_prob_min",0.80))) and (_pcs is None or _pcs<float(CFG.get("dirt_prob_min",0.80)))):  # Dec16 rescue trap veto choke all sources: fresh collapsed/bar locked opposite (XRP bar8.5) never fills on pcons alone
   with PAPER_LOCK:
    st=paper_state(wal);st["no_fills"]+=1;paper_save(st)
   paper_event(dict(base,event="no_fill",reason=f"{source}_rescue_trap_veto",fresh_prob=_fprob,bar_fav_ours=m.get("_bar_fav_ours")));log(f"PAPER no-fill RESCUE-TRAP-VETO {m['_coin']} {m['_side']} prob={m['_prob']} fresh_prob={_fprob} pcons_side={_pcs} bar_fav_ours={m.get('_bar_fav_ours')} ask={ask}");return None
  log(f"PAPER {source} dirt confirmed {m['_coin']} {m['_side']} prob={m['_prob']} fresh_prob={_fprob} pcons_side={_pcs} ask={ask}")
 # NOV28_MODE requote enforcement: mid/fav must still meet exact predicate;
 # dirt in tau35-80 window must clear spread<=.05 (dirt autonomy tau81-90 unchanged).
 _sig_tau=m.get("_tau")
 if _tier and not _tier_ok:
  with PAPER_LOCK:
   st=paper_state(wal);st["no_fills"]+=1;paper_save(st)
  paper_event(dict(base,event="no_fill",reason="nov28_mode_requote"));log(f"PAPER no-fill NOV28_MODE requote {m['_coin']} {m['_side']} tier={_tier} ask={ask} spread={base.get('spread')} pcons_side={base.get('pcons_side')} fresh_osc={base.get('fresh_osc')} prob={m['_prob']} tau={_sig_tau}");return None
 if ask is not None and 0.05<=ask<=0.16 and _sig_tau is not None and 35<=_sig_tau<=80 and (base.get("spread") is None or base.get("spread")>0.05):
  with PAPER_LOCK:
   st=paper_state(wal);st["no_fills"]+=1;paper_save(st)
  paper_event(dict(base,event="no_fill",reason="nov28_spread",band="dirt"));log(f"PAPER no-fill NOV28 spread {m['_coin']} {m['_side']} ask={ask} spread={base.get('spread')} tau={_sig_tau}");return None
 _band=("mid" if _tier=="seven_mid" else "fav" if _tier=="seven_fav" else nov28_band_of(ask))
 _pcs_tag=base.get("pcons_side")
 if _band=="dirt" and _pcs_tag is None:
  _pct=nov28_pcons(m["_coin"],ts);_pcs_tag=pcons_side(_pct,m["_side"]);base["pcons"]=_pct;base["pcons_side"]=_pcs_tag
 base["band"]=_band
 base["nov28_mode"]=bool(_band in ("dirt","mid","fav") and nov28_mode_band(ask,_pcs_tag,_sig_tau,spread=base.get("spread"),opp_ask=m.get("_opp"),fee_rate=fee_rate_for(m["_coin"],m))==_band)
 base["nov28_edge"]=round(_pcs_tag-ask-fee_rate_for(m["_coin"],m)*ask*(1-ask),4) if (_pcs_tag is not None and ask is not None) else None
 if longshot_only() and not _ls_requote:  # the operator: regular bets nixed; requote must STILL be a cheap longshot
  with PAPER_LOCK:
   st=paper_state(wal);st["no_fills"]+=1;paper_save(st)
  paper_event(dict(base,event="no_fill",reason="longshot_only_requote"));log(f"PAPER no-fill LONGSHOT-ONLY requote {m['_coin']} {m['_side']} ask={ask} prob={m['_prob']}");return None
 if ask is None or ask>0.92 or ask<0.05 or (m["_prob"]-ask<need and not _tier_ok) or (abs(ask-m["_ask"])>0.05 and not _ls_requote):  # stale-prob guard: ask collapse = market moved, prob no longer valid
  with PAPER_LOCK:
   st=paper_state(wal);st["no_fills"]+=1;paper_save(st)
  paper_event(dict(base,event="no_fill",reason="requote_edge_gone"));log(f"PAPER no-fill requote {m['_coin']} ask={ask} prob={m['_prob']}");return None
 # Dec16 the operator $80-winner sizing: confluence-stacked dirt (LLM prob>=.80 AND Nov28
 # pcons>=.80 AND requote ask .10-.16) stakes 1.5x base (cap 7.5% bank at 5% base).
 # Backtest calib p_lo predicate n19 ROI+95.6% halves agree; stacked subset n9
 # WR33% ROI+196% halves +201/+187; 1.5x (not 2x) for small n. Base unchanged
 # otherwise, TEST-SMALL never boosted, dirt-only, judge next 10 dirt fills.
 _pcs2=base.get("pcons_side")
 if (longshot_only() and ask is not None and 0.10<=ask<=0.16 and m["_prob"]>=0.80
     and _pcs2 is not None and _pcs2>=0.80 and float(m.get("_stake_mult",1.0))>=1.0
     and m.get("_judgment_verdict")!="TEST-SMALL"):
  stake=round(stake*1.5,2);base["stake"]=stake;base["stacked_size_mult"]=1.5
  log(f"PAPER STACKED-SIZE 1.5x {m['_coin']} {m['_side']} prob={m['_prob']} pcons_side={_pcs2} ask={ask} stake={stake}")
 _lim_cap=0.59 if _tier=="seven_mid" else (0.92 if _tier in ("seven_fav","seven_fav_early") else (float(CFG.get("dirt_ask_max",0.16)) if longshot_only() else 0.92));_lim_pad=0.01 if _tier in ("seven_fav","seven_fav_early") else (0.02 if _tier=="seven_mid" else 0.03)
 limit=round(min(_lim_cap,ask+_lim_pad),2);shares=round(stake/limit,2)  # AUDIT Dec14 01:41 dirt limit cap; tier caps band max, fav tight +1c (slip+2c halves disagree)
 _hair=1.0-float(CFG.get("paper_depth_haircut",0.30))  # displayed depth is shared; other takers race us
 asks=[(px,sz*_hair) for px,sz in asks]
 filled,vwap,cost_gross=walk(asks,shares,limit=limit)
 if filled>=0.4*shares and filled<shares-1e-6:  # FAK partial (market order reality): >=40% depth fills, stake scales to filled
  log(f"PAPER partial fill {m['_coin']} {filled:.2f}/{shares}@{vwap:.3f}");shares=round(filled,4);stake=round(cost_gross,4);base["stake"]=stake;base["partial"]=True
 _birth_vwap_ok=bool(m.get("_longshot")) and m["_prob"]>=float(CFG.get("longshot_prob_min",0.80)) and float(CFG.get("longshot_ask_min",0.05))<=vwap<=float(CFG.get("longshot_ask_max",0.28)) and m["_prob"]-vwap>=float(CFG.get("longshot_edge_min",0.08))  # AUDIT Dec13 17:41 VWAP parity: 16:41 birth parity covered requote only; VWAP shrink re-judge killed 3 birth intents this hour (eth .561/.2517, bnb .551/.28, eth .559/.21) that live would execute
 if longshot_only() and filled and not (longshot_ok(m["_prob"],round(vwap,4),coin=m.get("_coin"),osc_score=m.get("_osc")) or dirt_ok(m["_prob"],round(vwap,4),osc_score=m.get("_osc")) or _birth_vwap_ok or (bool(m.get("_seven_judgment")) and 0.05<=vwap<=0.16 and m["_prob"]>=0.80) or (_tier_ok and (((_tier=="seven_mid" and 0.35<=vwap<0.60) or (_tier in ("seven_fav","seven_fav_early") and 0.60<=vwap<=0.92)) or 0.05<=vwap<=m["_ask"]))):  # AUDIT Dec14 13:41 osc parity VWAP  # executable VWAP must stay cheap longshot, not just best ask
  with PAPER_LOCK:
   st=paper_state(wal);st["no_fills"]+=1;paper_save(st)
  paper_event(dict(base,event="no_fill",reason="longshot_only_vwap",vwap=round(vwap,4)));log(f"PAPER no-fill LONGSHOT-ONLY vwap {m['_coin']} vwap={vwap:.3f} prob={m['_prob']}");return None
 if filled<shares-1e-6:  # FOK below 40% depth
  with PAPER_LOCK:
   st=paper_state(wal);st["no_fills"]+=1;paper_save(st)
  paper_event(dict(base,event="no_fill",reason="fok_depth",limit=limit,shares_want=shares,depth=round(filled,2)))
  log(f"PAPER no-fill FOK depth {m['_coin']} want {shares} depth {filled:.2f} limit {limit}");return None
 fee=taker_fee(m["_coin"],shares,vwap,m);cost=cost_gross+fee
 slip=max(0.0,(vwap-ask))*shares
 with PAPER_LOCK:
  st=paper_state(wal)
  if cost>st["equity"]:
   st["no_fills"]+=1;paper_save(st);paper_event(dict(base,event="no_fill",reason="paper_equity"));return None
  st["equity"]=round(st["equity"]-cost,4);st["fills"]+=1;st["fees"]=round(st["fees"]+fee,4)
  st["slippage_cost"]=round(st.get("slippage_cost",0)+slip,4)
  key=f"{ts}:{m['_coin']}"
  st["open"][key]={"window":ts,"coin":m["_coin"],"side":m["_side"],"token":m["token"],"shares":shares,
                   "entry_vwap":round(vwap,4),"limit":limit,"cost":round(cost,4),"fee":round(fee,4),
                   "prob":m["_prob"],"stake":stake,"source":source,"longshot":bool(m.get("_longshot")),"edge_path":m.get("_edge_path"),"osc":m.get("_osc"),"tau":m.get("_tau"),"pred_age":m.get("_pred_age"),"bar_fav_ours":m.get("_bar_fav_ours"),"judgment_score":m.get("_judgment_score"),"judgment_verdict":m.get("_judgment_verdict"),"confluences":m.get("_confluences"),"invalidation":m.get("_invalidation"),"alignment":m.get("_alignment"),"pcons":m.get("_pcons"),"pcons_side":m.get("_pcons_side"),"seven_judgment":bool(m.get("_seven_judgment")),"tier":m.get("_tier"),"nov28_mode":bool(base.get("nov28_mode")),"band":base.get("band"),"opp":m.get("_opp"),"spread":base.get("spread"),"nov28_edge":base.get("nov28_edge"),"stake_mult":_mult,"stacked_size_mult":base.get("stacked_size_mult"),"badge":bet_badge(True,bool(m.get("_longshot")))}
  paper_save(st)
 m=dict(m,limit=limit,shares=shares,_ask=ask,_longshot=bool(m.get("_longshot")) or longshot_only(),_stake=stake,_paper_cost=round(cost,4),_vwap=round(vwap,4),_fee_rate=fee_rate_for(m["_coin"],m),_nov28_mode=bool(base.get("nov28_mode")),_band=base.get("band"),_badge=bet_badge(True,bool(m.get("_longshot"))))
 paper_event(dict(base,event="fill",limit=limit,shares=shares,vwap=round(vwap,4),fee=round(fee,4),
                  cost=round(cost,4),slippage=round(slip,4),latency_s=round(time.time()-m.get("_signal_ts",t0),1),order_latency_s=_lat,depth_haircut=float(CFG.get("paper_depth_haircut",0.30)),book_age_s=round(synced_now()-BOOK_TS.get(m["token"],synced_now()),2) if BOOK_TS.get(m["token"]) else None,clock_offset_ms=round(CLOCK_OFFSET[0]*1000),fee_rate=fee_rate_for(m["_coin"],m)))
 STATUS["last_bet_alert"]={"badge":m["_badge"],"coin":m["_coin"],"side":m["_side"],"stake":stake,"ask":ask,"vwap":round(vwap,4),"prob":m["_prob"],"longshot":bool(m.get("_longshot")),"paper":True,"window":ts,"ts":time.time(),"paper_equity":st["equity"],"nov28_mode":bool(base.get("nov28_mode")),"band":base.get("band"),"band_stats":st.get("band_stats",{}),"nov28_band_stats":st.get("nov28_band_stats",{}),"tag_stats":st.get("tag_stats",{})};save_status();log(f"{m['_badge']} ALERT PAPER FILL {m['_coin']} {m['_side']} [{'NOV28_MODE:'+str(base.get('band')) if base.get('nov28_mode') else str(base.get('band'))}] ${stake:.2f} {shares}@{vwap:.3f} fee {fee:.4f} spread {base['spread']} equity {st['equity']:.2f} band_stats={st.get('band_stats',{})}")
 _rep=bank_reporting(st["equity"]);_shadow=_rep["primary_bank"]=="live"
 announce(f"Trader reporting. {'Paper shadow' if _shadow else 'Paper'} bet filled. {m['_coin'].upper()} {m['_side']} {'November twenty eight mode '+str(base.get('band')) if base.get('nov28_mode') else str(base.get('band') or '')} at {vwap:.2f}, {stake:.2f} dollars. Bank {(_rep['primary_equity'] or 0):.2f} dollars."+(f" Paper shadow bank {st['equity']:.2f} dollars." if _shadow else ""))
 threading.Thread(target=paper_cashout,args=(ts,m),daemon=True).start()
 return m
def paper_close(key,proceeds,kind,extra=None):
 with PAPER_LOCK:
  st=paper_state();pos=st["open"].pop(key,None)
  if not pos:return None
  pnl=proceeds-pos["cost"];st["equity"]=round(st["equity"]+proceeds,4);st["realized"]=round(st["realized"]+pnl,4)
  st["wins" if pnl>0 else "losses"]+=1
  _tag=pos.get("tier") or ("seven_judgment" if pos.get("seven_judgment") else (pos.get("edge_path") or "other"))
  _ts=st.setdefault("tag_stats",{}).setdefault(_tag,{"fills":0,"wins":0,"losses":0,"pnl":0.0})
  _ts["fills"]+=1;_ts["wins" if pnl>0 else "losses"]+=1;_ts["pnl"]=round(_ts["pnl"]+pnl,4)
  _kstat=st.setdefault("knight_stats",{}).setdefault(pos["coin"],{"fills":0,"wins":0,"losses":0,"pnl":0.0,"wins_today":0,"day":time.strftime("%Y-%m-%d")})
  _today=time.strftime("%Y-%m-%d")
  if _kstat.get("day")!=_today:_kstat["day"]=_today;_kstat["wins_today"]=0
  _kstat["fills"]+=1;_kstat["wins" if pnl>0 else "losses"]+=1;_kstat["pnl"]=round(_kstat["pnl"]+pnl,4)
  if pnl>0:_kstat["wins_today"]=_kstat.get("wins_today",0)+1
  _band=pos.get("band") or ("mid" if pos.get("tier")=="seven_mid" else "fav" if pos.get("tier")=="seven_fav" else nov28_band_of(pos.get("entry_vwap")))
  pos["band"]=_band;pos["nov28_mode"]=bool(pos.get("nov28_mode"))
  for _stats_key,_on in (("band_stats",_band in ("dirt","mid","fav")),("nov28_band_stats",bool(pos.get("nov28_mode")))):
   if _on:
    _bs=st.setdefault(_stats_key,{}).setdefault(_band,{"fills":0,"wins":0,"losses":0,"pnl":0.0})
    _bs["fills"]+=1;_bs["wins" if pnl>0 else "losses"]+=1;_bs["pnl"]=round(_bs["pnl"]+pnl,4)
  if pos.get("nov28_mode"):
   _ns=st.setdefault("tag_stats",{}).setdefault("nov28_mode",{"fills":0,"wins":0,"losses":0,"pnl":0.0})
   _ns["fills"]+=1;_ns["wins" if pnl>0 else "losses"]+=1;_ns["pnl"]=round(_ns["pnl"]+pnl,4)
  if kind=="cashout":st["cashouts"]+=1
  day=time.strftime("%Y-%m-%d");st["daily"][day]=round(st["daily"].get(day,0)+pnl,4)
  paper_save(st)
 ev=dict(pos,event=kind,proceeds=round(proceeds,4),pnl=round(pnl,4),paper_equity=st["equity"],ts=time.time(),paper=True,band_stats=st.get("band_stats",{}),nov28_band_stats=st.get("nov28_band_stats",{}),tag_stats=st.get("tag_stats",{}),knight_stats=st.get("knight_stats",{}))
 if extra:ev.update(extra)
 paper_event(ev);log(f"PAPER {kind.upper()} {pos['coin']} {pos['side']} [{'NOV28_MODE:'+str(pos.get('band')) if pos.get('nov28_mode') else str(pos.get('band'))}] pnl {pnl:+.3f} equity {st['equity']:.2f} W{st['wins']}/L{st['losses']} band_stats={st.get('band_stats',{})} nov28_band_stats={st.get('nov28_band_stats',{})}")
 STATUS["last_outcome_alert"]={"coin":pos["coin"],"side":pos["side"],"kind":kind,"pnl":round(pnl,4),"paper_equity":st["equity"],"wins":st["wins"],"losses":st["losses"],"nov28_mode":bool(pos.get("nov28_mode")),"band":pos.get("band"),"band_stats":st.get("band_stats",{}),"nov28_band_stats":st.get("nov28_band_stats",{}),"tag_stats":st.get("tag_stats",{}),"knight_stats":st.get("knight_stats",{}),"ts":time.time()}
 STATUS.get("positions",{}).pop(pos["coin"],None);save_status();_rep=bank_reporting(st["equity"]);_shadow=_rep["primary_bank"]=="live";announce(f"Trader reporting. {'Paper shadow ' if _shadow else ''}{pos['coin'].upper()} {pos['side']} {'winner' if pnl>0 else 'settled against us'}, {'profit' if pnl>0 else 'loss'} {abs(pnl):.2f} dollars. Bank {(_rep['primary_equity'] or 0):.2f} dollars."+(f" Paper shadow bank {st['equity']:.2f} dollars." if _shadow else ""))
 return pnl
def paper_cashout(ts,m):
 load_cfg();log(f"HOLD-TO-SETTLEMENT paper {m['_coin']} {m['_side']} hold={hold_to_settlement()} (no cash-out; bid monitored for dashboard only)")
 # same triggers+net gate as live: sell walks BID depth FAK (partial ok),
 # min_price bid-cashout_slippage, only if net after buy+sell fees clears the bar
 peak_bid=0.0;key=f"{ts}:{m['_coin']}";last_skip=0
 try:
  while time.time()<ts+285:
   load_cfg()
   if not CFG.get("paper"):return
   try:asks,bids=book_depth(m["token"])
   except Exception:bids=[]
   bid=bids[0][0] if bids else 0;tau=ts+300-time.time()
   entry=m.get("_vwap",m["limit"]);profit=bid/entry-1 if entry else 0;peak_bid=max(peak_bid,bid)
   stake=m.get("_stake",round(m["shares"]*entry,2))
   econ=cashout_gate(m["_coin"],m["shares"],stake,bid,tau,m,entry_price=entry) if bid else None
   STATUS.setdefault("positions",{})[m["_coin"]]={"side":m["_side"],"entry":entry,"bid":bid,"peak_bid":peak_bid,
     "profit_pct":round(econ["net_pct"]*100,1) if econ else round(profit*100,1),
     "gross_profit_pct":round(profit*100,1),"net_pct":econ["net_pct"] if econ else None,
     "tau":round(tau),"paper":True};save_status()
   trailing=peak_bid>=0.85 and bid<=peak_bid-0.07 and bid>entry
   if bid and not hold_to_settlement() and (bid>=0.90 or trailing or (profit>=0.50 and bid>=m["_prob"]-0.02) or (tau<25 and bid>entry)):  # the operator: no cash-out, hold to settlement
    if not econ["ok"]:
     if time.time()-last_skip>30:
      last_skip=time.time();log(f"PAPER CASHOUT SKIP net-gate {m['_coin']} bid={bid} min={econ['min_price']} net={econ['net_pct']:.1%} need>={econ['need_net_pct']:.0%} fees={econ['fees']:.4f} tau={tau:.0f}")
     time.sleep(2);continue
    filled,vwap,gross=walk(bids,m["shares"],min_price=econ["min_price"])
    if filled<=0:time.sleep(2);continue
    fee=filled*fee_rate_for(m["_coin"],m)*vwap*(1-vwap);proceeds=gross-fee
    if filled<m["shares"]-1e-6:
     # partial: close filled portion, remainder settles (adjust open position)
     with PAPER_LOCK:
      st=paper_state();pos=st["open"].get(key)
      if pos:
       frac=filled/pos["shares"];pos["shares"]=round(pos["shares"]-filled,4)
       part_cost=pos["cost"]*frac;pos["cost"]=round(pos["cost"]-part_cost,4)
       pnl=proceeds-part_cost;st["equity"]=round(st["equity"]+proceeds,4);st["realized"]=round(st["realized"]+pnl,4)
       st["fees"]=round(st["fees"]+fee,4);st["cashouts"]+=1;paper_save(st)
       paper_event(dict(pos,event="cashout_partial",filled=filled,bid=bid,vwap=round(vwap,4),fee=round(fee,4),pnl=round(pnl,4),paper=True,ts=time.time()))
     log(f"PAPER CASHOUT PARTIAL {m['_coin']} {filled}/{m['shares']}@{vwap:.3f}");return
    pnl=paper_close(key,proceeds,"cashout",{"bid":bid,"peak_bid":peak_bid,"vwap":round(vwap,4),"fee":round(fee,4),"tau":round(tau),"net_gate":econ})
    pass # paper_close announces outcome by name; no duplicate cashout voice
    return
   time.sleep(2)
 except Exception as e:log(f"paper cashout err {e!r}")
def paper_settle():
 """Settle open paper positions after window: Polymarket resolution first, Binance fallback flagged."""
 st=paper_state()
 for key,pos in list(st.get("open",{}).items()):
  ts=pos["window"]
  if time.time()<ts+330:continue
  won=None;src=None
  try:
   r=S.get("https://gamma-api.polymarket.com/events",params={"slug":f"{pos['coin']}-updown-5m-{ts}"},timeout=10).json()
   mk=r[0]["markets"][0]
   if True:  # Dec16 fix gamma closed lags, decisive prices settle paper
    prices=json.loads(mk.get("outcomePrices") or "[]")
    if prices and max(float(x) for x in prices)>0.99:
     winner_up=float(prices[0])>0.99;won=(pos["side"]=="Up")==winner_up;src="polymarket_resolution"
  except Exception:pass
  if won is None and time.time()>ts+900:
   try:
    ks=klines(pos["coin"],"5m",1,start_ms=ts*1000)
    if ks and ks[0][0]==ts*1000:
     out_up=float(ks[0][4])>=float(ks[0][1]);won=(pos["side"]=="Up")==out_up;src="binance_fallback"
   except Exception:pass
  if won is None:continue
  paper_close(key,pos["shares"] if won else 0.0,"settle",{"won":won,"settle_source":src})
  try:build_knight_memory(pos["coin"],event=f"paper settle won={won} src={src}")
  except Exception as e:log(f"{pos['coin']} memory paper-settle err {e!r}")
def paper_daily_pnl():
 st=paper_state();return st.get("daily",{}).get(time.strftime("%Y-%m-%d"),0.0)


def oscillators(k1,wopen=None):
 """Momentum oscillators, smallest timeframe (the operator Dec13): 1m closed candles
 RSI3/7/14, MACD hist, Stoch5/14, ROC3/5/15, CCI, Williams, EMA9/21, local
 intra-window bps. Backtest calib3346+actual271: std score>=0 aligned with
 side is the filter (dirt ask<=.16 calib ROI+125% n19 halves +92/+155,
 actual dirt +379% n7; fast/divergence failed). Score signed for Up."""
 ks=closed_only(k1,60000)[-80:]
 if len(ks)<30:return None
 c=[float(k[4]) for k in ks];h=[float(k[2]) for k in ks];l=[float(k[3]) for k in ks]
 def rsi(per):
  g=[max(c[i]-c[i-1],0) for i in range(1,len(c))];lo=[max(c[i-1]-c[i],0) for i in range(1,len(c))]
  ag=sum(g[-per:])/per;al=sum(lo[-per:])/per
  return 100.0 if al==0 else 100-100/(1+ag/al)
 def emas(vals,per):
  k=2/(per+1);e=vals[0];out=[e]
  for v in vals[1:]:e=v*k+e*(1-k);out.append(e)
  return out
 e12=emas(c,12);e26=emas(c,26);macd=[a-b for a,b in zip(e12,e26)];sig=emas(macd,9)
 def stoch(per):
  out=[]
  for j in range(len(c)-2,len(c)):
   hh=max(h[j-per+1:j+1]);ll=min(l[j-per+1:j+1]);out.append(100*(c[j]-ll)/(hh-ll) if hh>ll else 50)
  return sum(out)/3
 tp=[(h[i]+l[i]+c[i])/3 for i in range(len(c))];ma=sum(tp[-20:])/20;md=sum(abs(x-ma) for x in tp[-20:])/20
 hh=max(h[-14:]);ll=min(l[-14:])
 d={"rsi3":round(rsi(3),1),"rsi7":round(rsi(7),1),"rsi14":round(rsi(14),1),
  "macd_hist_bps":round((macd[-1]-sig[-1])/c[-1]*10000,2),"stoch5":round(stoch(5),1),"stoch14":round(stoch(14),1),
  "roc3_bps":round((c[-1]/c[-4]-1)*10000,2),"roc5_bps":round((c[-1]/c[-6]-1)*10000,2),"roc15_bps":round((c[-1]/c[-16]-1)*10000,2),
  "cci":round((tp[-1]-ma)/(0.015*md),1) if md else 0,"willr":round(-100*(hh-c[-1])/(hh-ll),1) if hh>ll else -50,
  "ema9_21_bps":round((emas(c,9)[-1]/emas(c,21)[-1]-1)*10000,2),
  "local_bps":round((c[-1]/wopen-1)*10000,2) if wopen else 0,"local3_bps":round((c[-1]/c[-4]-1)*10000,2)}
 d["score_up"]=round(0.25*(d["rsi14"]-50)/50+0.2*math.tanh(d["macd_hist_bps"]/2)+0.15*(d["stoch14"]-50)/50+0.15*math.tanh(d["roc5_bps"]/5)+0.1*math.tanh(d["cci"]/100)+0.1*math.tanh(d["ema9_21_bps"]/5)+0.05*(d["willr"]+50)/50,3)
 d["fast_up"]=round(0.22*(d["rsi3"]-50)/50+0.18*(d["stoch5"]-50)/50+0.18*math.tanh(d["macd_hist_bps"]/1.5)+0.17*math.tanh(d["local3_bps"]/4)+0.15*math.tanh(d["local_bps"]/6)+0.10*math.tanh(d["roc3_bps"]/4),3)
 return d
def osc_ok(osc_score):
 return osc_score is not None and osc_score>=float(CFG.get("osc_score_min",0.0))  # the operator Dec13 optimize: missing osc is not an edge
def longshot_ok(prob,ask,opp_ask=None,coin=None,osc_score=None):
 """Engineered longshot (the operator Dec13): cheap token the LLM independently
 prices >=.50 while market asks .15-.40, opposite bar <85% (really-leaning
 gate still applies on top). Measured unique settled n=17 win35.3% net
 hold ROI +44.5%/trade; actual fills ask<=.35 n=12 +30.3% ROI. Ask<.15 /
 opp>=.85 measured 0 wins - excluded. Edge>=.15 net of nothing: fee at
 ask.35 rate.05 is .011, edge bar absorbs it. the operator Dec13 05:33: Tickwise
 got ~9 longshot fills/day; widened ask_max .35->.40 measured on 271 real
 fills: engineered n=36 (7.2/day, mean ROI +22.4%) -> n=47 (9.4/day,
 mean ROI +10.5%, pnl/staked +69.0%). More fills, thinner edge - paper
 epoch 3 judges it. Opp>=.85 never-fight bar unchanged."""
 if prob is None or ask is None:return False
 if opp_ask is not None and opp_ask>=float(CFG.get("longshot_opp_max",0.85)):return False
 if not (float(CFG.get("longshot_ask_min",0.15))<=ask<=float(CFG.get("longshot_ask_max",0.40))
  and prob>=float(CFG.get("longshot_prob_min",0.50))
  and prob-ask>=float(CFG.get("longshot_edge_min",0.15))):return False
 # LOGIC Dec13 loopmax2 (preserve frequency, improve calibration): shrink raw
 # prob toward market mid (adverse-selection filter: huge prob-vs-market
 # divergence is usually stale/reference mismatch, not edge). Calib3585:
 # raw prob>=.65 ask<=.40 edge>=.15 + shrink ps=.65p+.35mid>=.60, ps-ask>=.12
 # => n124, 6.3 fills/d, ROI+28% calib / actual271 +12.5% n37 (haircut in
 # projections, not claimed). BTC specialist: 5% fee + calib BTC -28% n30 +
 # years BTC negative => BTC needs ps>=.65, others .60. Frequency preserved
 # by widening raw prob .75->.65 / ask .35->.40 vs prior loopmax.
 mid=((ask-opp_ask+1.0)/2.0) if opp_ask is not None else max(0.01,ask-0.02)
 ps=0.65*prob+0.35*mid
 ps_min=float(CFG.get("longshot_shrink_btc_min",0.65)) if coin=="btc" else float(CFG.get("longshot_shrink_min",0.60))
 # RIGHTEOUS Dec13 15:30: absolute ps floor is wrong on dirt tier -- ps=.508
 # at ask=.15 is huge EV, gate halved calib fills with worse ROI (-1.8% vs
 # +3.9% raw n93). Dirt ask<=0.16 judged on shrink EDGE ps-ask>=0.15 only;
 # main tier >.16 keeps absolute ps floor. Osc gate unchanged.
 if ask<=0.16:return osc_ok(osc_score) and ps-ask>=0.15
 return osc_ok(osc_score) and ps>=ps_min and ps-ask>=float(CFG.get("longshot_shrink_edge_min",0.12))
def dirt_ok(prob,ask,opp_ask=None,osc_score=None):
 """V8 dirt-cheap sniper (the operator Dec13: 15 to make 80, entry<=~0.16 payoff5x+).
 Nov28 Tickwise quant dirt fills price<=0.16: n13 WR31% ROI+171% (pcons>=0.8
 tau42-68); the trader LLM dirt prob>=.5 ask<=.16: 0/21 -- LLM prob is reference
 mismatch, quant spot-vs-open z prob is the sniper. Opp<0.85 is impossible at
 ask<=0.16 (asks sum>1 => opp~0.87), so opp cap 0.92. Calib synthetic dirt
 quant ROI -20% n44 (mid+2c not stale executable) vs actual +171% -- paper
 epoch5 judges, haircut in projections."""
 if prob is None or ask is None:return False
 if opp_ask is not None and opp_ask>=float(CFG.get("dirt_opp_max",0.92)):return False
 return osc_ok(osc_score) and float(CFG.get("dirt_ask_min",0.05))<=ask<=min(0.16,float(CFG.get("dirt_ask_max",0.16))) and prob>=float(CFG.get("dirt_prob_min",0.80))  # STRICT dirt <=0.16 (the operator Dec13: 0.350 is not dirt)
def nov28_ok(prob,ask,opp_ask=None,osc_score=None):
 """Nov28 replica quant path (7 LLMs consensus Dec13): ask<=0.35 prob>=0.80
 edge>=0.30 tau45-70. Actual271 long tau45-70 edge>=.3 n31 ROI+92% halves
 +43/+139 exNov28 +93%; dirt tau50-65 consensus spread/depth via VWAP."""
 if prob is None or ask is None:return False
 if opp_ask is not None and opp_ask>=0.92:return False
 return (osc_score is not None and osc_score>=-0.10) and ask<=min(0.28,float(CFG.get("nov28_ask_max",0.28)),float(CFG.get("longshot_ask_max",0.28)))  # Dec16 freq osc>=-0.10 autonomy-align, judge PASSes osc<0 unless autonomy TEST-SMALL and prob>=float(CFG.get("nov28_prob_min",0.80)) and prob-ask>=float(CFG.get("nov28_edge_min",0.30))  # AUDIT Dec13 20:41 prob/edge were swallowed by mid-line comment, nov28 passed any prob (HYPE .674 dirt fill); dirt cap binds nov28 too
def bar_path_summary(ts,coin):
 # the operator Dec13 19:54: intuitive feeling from watching bars long enough.
 # Compress the exact Tickwise upMid trajectory into a shape the knight can
 # remember/compare: marks, flips, favoured-time, excursion, velocity.
 ser=list(TW_SERIES.get((ts,coin)) or [])
 if len(ser)<8:return None
 tau_now,mid_now=ser[-1]
 def at(target):
  x=min(ser,key=lambda y:abs(y[0]-target));return x[1] if abs(x[0]-target)<=20 else None
 def vel(sec):
  x=at(tau_now+sec);return round(mid_now-x,4) if x is not None else None
 signs=[1 if x[1]>=0.5 else -1 for x in ser]
 flips=sum(1 for i in range(1,len(signs)) if signs[i]!=signs[i-1])
 fav="Up" if mid_now>=0.5 else "Down";fav_pct=round(max(mid_now,1-mid_now)*100,1)
 fav_time=round(sum(1 for x in ser if (x[1]>=0.5)==(fav=="Up"))/len(ser),3)
 v60=vel(60);v30=vel(30)
 toward=(v60 or 0) if fav=="Up" else -(v60 or 0)
 if flips>=6:shape="flippy"
 elif fav_pct>=85 and flips<=2:shape="steady_strong"
 elif toward>=0.10:shape="snapping_"+fav.lower()
 elif toward<=-0.10:shape="fading_"+fav.lower()
 elif flips<=1 and fav_pct>=65:shape="steady_lean"
 elif fav_pct<60:shape="weak_wander"
 else:shape="leaning_"+fav.lower()
 return {"shape":shape,"fav":fav,"fav_pct":fav_pct,"up_mid":mid_now,"tau":tau_now,
  "marks_up_mid":{str(t):at(t) for t in (240,180,135,120,90,60,35)},
  "flips":flips,"fav_time_frac":fav_time,"min_up_mid":min(x[1] for x in ser),"max_up_mid":max(x[1] for x in ser),
  "vel60_up":v60,"vel30_up":v30,"samples":len(ser),"dead_bar":min(x[1] for x in ser)==0.5 and max(x[1] for x in ser)==0.5}
def bar_honor(side,ask,tier=None,bar_path=None):
 # the operator Dec17 01:04 bar edges not honored. Evidence: bar study steady_strong
 # hold ~97%, flippy ~80%, fading ~68%, weak ~55%; tonight dedupe prob>=.80
 # steady-ours n54 ROI+5.7% vs flippy n43 -10.4%, bar fav_ours<40 0W/4,
 # trap<10 0W/2 (XRP dirt bar8.5 lost), DOGE fav fading_down lost.
 # Dirt is divergence (bar fav opposite by construction): only trap/dead veto
 # + test-small under fav_ours15. Mid/fav/early bar must actually be ours.
 bp=bar_path or {};shape=bp.get("shape");fav=bp.get("fav");fav_pct=bp.get("fav_pct")
 fav_ours=None
 if fav_pct is not None and fav: fav_ours=round(float(fav_pct) if fav==side else 100.0-float(fav_pct),1)
 aligned=bool(fav==side and fav_ours is not None and fav_ours>=60 and shape in ("steady_strong","steady_lean","snapping_"+side.lower(),"leaning_"+side.lower()))
 action="pass";reasons=[]
 if bp.get("dead_bar"):action="veto";reasons.append("dead_bar")
 if fav_ours is not None and fav_ours<10:action="veto";reasons.append(f"trap_locked bar fav_ours {fav_ours}<10")
 if ask is not None and ask>=0.35:
  if fav_ours is not None and fav_ours<50:action="veto";reasons.append(f"bar against mid/fav fav_ours {fav_ours}<50")
  if shape=="fading_"+side.lower() or shape=="weak_wander":action="veto";reasons.append("bar shape "+str(shape)+" fav/early veto")
  elif shape=="flippy" and action=="pass":action="test_small";reasons.append("bar flippy downgrade test-small")
  if tier and not bp:action="veto";reasons.append("tier no fresh bar_path")
 elif ask is not None and ask<=0.16 and fav_ours is not None and 10<=fav_ours<15 and action=="pass":
  action="test_small";reasons.append(f"dirt bar fav_ours {fav_ours}<15 test-small no-stack")
 return {"fav_ours":fav_ours,"shape":shape,"fav":fav,"aligned":aligned,"action":action,"reasons":reasons,"dead_bar":bool(bp.get("dead_bar"))}
def bar_vel_60(ts,coin,side):
 # Round3: bar (up_mid) velocity over last ~60s from TW_SERIES, signed toward side.
 ser=TW_SERIES.get((ts,coin)) or []
 if len(ser)<20:return None
 tau_now,mid_now=ser[-1];target=tau_now+60
 then=min(ser,key=lambda x:abs(x[0]-target))
 if abs(then[0]-target)>15:return None
 v=mid_now-then[1]
 return v if side=='Up' else -v
def bar_div_ok(prob,ask,opp_ask=None,osc_score=None,bar_vel=None):
 """Tickwise bar study Dec13 (the operator 15min): bar=mid_up; model-vs-bar divergence
 EARLY is edge, late bar is right (t60 div ROI-31%, t30 -66%, fade>=85% -33..-97%).
 t120 div>=0.25 ask.15-.35: n94 WR30.9% ROI+23.7% halves +40/+7; ask<.15 div
 loses (opp>=85% bar right). Path: tau75-135 (t180 div ROI-7%, t120 +24%, t60 -31%), ask.15-.28, prob-ask>=0.25,
 opp<0.85, osc>=0. ~6.8/day raw in calib before osc/depth."""
 if prob is None or ask is None:return False
 if opp_ask is not None and opp_ask>=0.85:return False
 if bar_vel is not None and bar_vel>0.05:return False  # Round3 veto: bar already moving toward model >5c/60s = divergence closing, n10 ROI-45%; vetoed base n74 ROI+32.6% halves +12.7/+52.6 slip+2c +20.8%
 return osc_ok(osc_score) and prob>=float(CFG.get("dirt_prob_min",0.80)) and 0.15<=ask<=min(0.28,float(CFG.get("longshot_ask_max",0.28))) and prob-ask>=float(CFG.get("bar_div_edge_min",0.25))  # dirt cap binds bar_div too

def _record_pred_hist(coin,ts,pr):
 # Dec16 additive edge tags: remember mark snapshots (prob/asks) so proven
 # bar-watch confluences can ADD judgment points. Never a veto/filter.
 try:
  h=PRED_HIST.setdefault(coin,[])
  h.append({"window":ts,"t":time.time(),"p_up":pr.get("p_up"),"p_norm":pr.get("p_norm"),"asks":list(pr.get("asks") or [None,None])})
  del h[:-12]
 except Exception:pass
def _edge_tags(coin,side,prob,ask,bar_path=None):
 # the operator Dec16: more righteous wins, additive only -- edges with halves-agreeing
 # calib evidence add confluence points; nothing here subtracts or blocks.
 # ask .10-.16 +166% n13 (vs .05-.07 0/10); prob persist>=.80 +73.6% n16;
 # prob jump>=.10 +73% n26; prob-up/ask-down +50% n30; bar crossed 50
 # toward us +65.6% n16. Decision-time data only, no lookahead.
 tags=[]
 try:
  if ask is not None and 0.10<=ask<=0.16:tags.append("ask_sweet_.10-.16")
  now=time.time()
  hist=[x for x in PRED_HIST.get(coin,[]) if 20<=now-x.get("t",0)<=300]
  def _sp(x):
   q=x.get("p_norm")
   if q is None:q=x.get("p_up")
   return None if q is None else (q if side=="Up" else 1-q)
  priors=[]
  for x in hist:
   q=_sp(x);a=(x.get("asks") or [None,None])[0 if side=="Up" else 1]
   if q is not None:priors.append((q,a))
  if prob>=0.80 and any(q>=0.80 for q,a in priors):tags.append("prob_persist>=.80")
  _base=[q for q,a in priors if q>=0.50]
  if _base and prob-min(_base)>=0.10:tags.append("prob_jump>=.10")
  if ask is not None and any(q<prob-0.02 and a is not None and a>ask+0.01 for q,a in priors):tags.append("prob_up_ask_down")
  bp=bar_path or {};marks=bp.get("marks_up_mid") or {};mid=bp.get("up_mid")
  if mid is not None and (mid>=0.5)==(side=="Up") and any(v is not None and (v>=0.5)!=(side=="Up") for v in marks.values()):tags.append("bar_crossed_50_to_us")
 except Exception:pass
 return tags
def judge_candidate(coin,side,prob,ask,opp_ask=None,tau=None,osc_score=None,bar_path=None,pred_age=None,bar_vel=None,shape_hold=None,pcons=None,spread=None,fee_rate=None):
 # JUDGMENT LAYER (the operator Dec13 19:58, like HL checklist): investigation points,
 # not blind filters -- score confluences, write invalidation, verdict
 # TAKE / TEST-SMALL (half stake) / PASS. Backtest calib3585 first-hit
 # t120->t60 ask=mid+1c fees: TAKE n19 1.38/d WR31.6% ROI+198% halves
 # +198/+198 slip+1c +172% exTop+149%; PASS n73 ROI-61% halves -102/-22.
 # Baseline prob>=.80 no osc: n37 ROI+72% halves +48/+94. Prob<.80 dirt:
 # n55 ROI-61%; tau<35 prob>=.85: 0/19. Dirt cap <=0.16 binds.
 conf=[];inv=[];score=0
 if prob is None or ask is None:return {"score":-9,"verdict":"PASS","confluences":[],"invalidation":["no prob/ask"],"alignment":0,"tier":None,"nov28_mode":False,"band":nov28_band_of(ask),"nov28_band":None}
 mid=max(0.01,ask-0.01);ps=0.65*prob+0.35*mid
 if ask<=0.10:score+=2;conf.append("dirt<=.10 payoff9x+")
 elif ask<=0.13:score+=1;conf.append("cheap<=.13")
 elif ask<=0.16:conf.append("dirt<=.16")
 if prob>=0.90:score+=3;conf.append("prob>=.90")
 elif prob>=0.85:score+=2;conf.append("prob>=.85")
 elif prob>=0.80:score+=1;conf.append("prob>=.80")
 if ps-ask>=0.35:score+=2;conf.append("shrink-edge>=.35")
 elif ps-ask>=0.20:score+=1;conf.append("shrink-edge>=.20")
 elif ps-ask<0.10 and ask<=0.16:score-=1;inv.append("shrink-edge<.10")
 if tau is not None:
  if 35<=tau<=90:score+=2;conf.append("tau dirt window")
  elif 75<=tau<=135:score+=1;conf.append("tau bar-div window")
 if osc_score is not None:
  if osc_score>=0.10:score+=2;conf.append("osc strong")
  elif osc_score>=0:score+=1;conf.append("osc aligned")
 shape=(bar_path or {}).get("shape");_bh=bar_honor(side,ask,None,bar_path)
 # Dec17 bar-honor: steady_* was credited regardless of fav side; shape_hold
 # alone made _shape_ok. Now shape counts only when bar fav is OUR side.
 if _bh["aligned"]:
  score+=1;conf.append(f"bar shape {shape} fav_ours {_bh['fav_ours']}")
  if _bh["fav_ours"]>=65 and shape_hold is not None and shape_hold>=0.50:score+=1;conf.append("bar honored steady+held")  # conversion parity: tonight PASS bar-aligned edge>=.05 15W/2L ROI+8.6
 elif shape in ("steady_strong","steady_lean") and _bh["fav"] not in (None,side):score-=2;inv.append(f"bar shape {shape} OPPOSITE fav_ours {_bh['fav_ours']}")
 elif shape=="fading_"+side.lower():score-=2;inv.append("bar shape "+shape)
 elif shape in ("flippy","weak_wander"):score-=2;inv.append("bar shape "+shape)
 if shape_hold is not None:
  if shape_hold>=0.60 and _bh["aligned"]:score+=1;conf.append("shape held in memory")
  elif shape_hold<0.40:score-=1;inv.append("shape failed in memory")
 if bar_vel is not None:
  if bar_vel>0.05:score-=2;inv.append("bar racing toward prob")
  elif bar_vel<-0.05:score+=1;conf.append("bar lagging/stale")
 if pred_age is not None and pred_age>35:score-=1;inv.append("pred_age>35s stale")
 if pcons is not None and pcons>=0.80:score+=2;conf.append(f"pcons>={pcons:.2f} Nov28 TWAP")  # Dec16 train 7 on Nov28: conservative-prob agreement is a confluence, additive only, hard prob>=.80 gate unchanged
 elif pcons is not None and pcons>=0.65:score+=1;conf.append(f"pcons {pcons:.2f} lean Nov28")
 _et=_edge_tags(coin,side,prob,ask,bar_path)  # Dec16 additive only: bonus capped +3, can upgrade PASS->TEST-SMALL/TAKE, never downgrade/block
 if _et:score+=min(3,len(_et));conf+=["edge:"+t for t in _et]
 if coin=="btc":inv.append("btc 5% fee drag")
 # Dec16 the operator judgment-autonomy: knights studied bars 3 days, strong judgment
 # may take marginal secondary gates test-small. Backtest: calib pcons dirt
 # opp<0.96 n14 W4 ROI+163.8% halves +156.7/+170.9 (ask=mid+2c, fees);
 # learning LLM-prob dirt alone n16 ROI-32.2% halves disagree, so autonomy
 # REQUIRES pcons>=.80 agreement. Proven losers stay hard: prob<.80, ask>.16,
 # tau<35, opp>=0.96, osc<-0.10.
 _autonomy=bool(_bh["action"]!="veto" and score>=7 and prob>=0.80 and pcons is not None and pcons>=0.80 and 0.05<=ask<=0.16 and tau is not None and 35<=tau<=90 and (opp_ask is None or opp_ask<0.96) and osc_score is not None and osc_score>=-0.10)
 # Dec16 the operator other winners besides dirt: MID/FAV righteous tiers, knight
 # judgment + bar confluence required. Calib3585/13.8d ask=mid+2c fees:
 # MID .35-.60 pcons>=.90 edge>=.08 n11 WR64 ROI+32.8 halves +46/+22,
 # slip+1c +26.5 halves agree, slip+2c +35.3. FAV .60-.92 pcons>=.97
 # edge>=.03 n21 WR86 ROI+4.7 halves +4.4/+5.0, slip+1c +5.9 halves agree,
 # slip+2c H2 negative -> half-size + tight limit. BAND .16-.35 halves
 # disagree every filter (pcons>=.90 n6 H2 -100.7) -> stays BANNED.
 _bar_conf=any(c.startswith("bar shape") or c=="shape held in memory" for c in conf)
 _tier=None
 _nb=nov28_mode_band(ask,pcons,tau,spread=spread,opp_ask=opp_ask,fee_rate=fee_rate)  # NOV28_MODE exact: tau35-80 (not 90), spread<=.05, edge-fee
 _raw_band=nov28_band_of(ask)
 # the operator Dec16 20:28 ALL-EDGES fix: judge scoring was dirt-centric (mid avg
 # score 0.24, 1/245 reached tier score>=8; watcher pre-filter prob>=.90+
 # pcons>=.90 meant knights almost never judged mid/fav). Band-aware points:
 # proven predicate itself is a confluence; judgment vetoes traps via
 # osc/bar/shape, prob floor .80 (predicate pcons floor .90/.97 binds).
 if _nb in ("mid","fav"):
  score+=3;conf.append(_nb+" predicate pcons/edge pass")
  if prob>=0.85:score+=1;conf.append(_nb+" prob>=.85")
 _shape_ok=bool(_bh["aligned"] or (shape=="flippy" and (_bh["fav_ours"] or 0)>=60))  # Dec17: aligned full tier; flippy fav>=60 tier only as TEST-SMALL downgrade; shape_hold alone/opposite steady never qualifies
 if tau is not None and 110<=tau<=240 and 0.60<=ask<=0.92 and prob>=0.85 and prob-ask>=0.08 and _shape_ok:score+=3;conf.append("early fav predicate prob/edge/shape pass")  # Dec16 22:52 tau180-240 osc>=0 shape n20 W19 ROI+19.6 halves +12.9/+26.2; osc binds FRESH paper_fill  # Dec16 early-fav: predicate is confluence like mid/fav tier +3, else dirt-centric score6 kills perfect reads
 if CFG.get("seven_mid_enabled",True) and _nb=="mid" and prob>=0.80 and osc_score is not None and osc_score>=0 and score>=7 and _shape_ok:_tier="seven_mid"
 elif CFG.get("seven_fav_enabled",True) and _nb=="fav" and prob>=0.80 and osc_score is not None and osc_score>=0 and score>=7 and _shape_ok:_tier="seven_fav"
 elif CFG.get("seven_fav_enabled",True) and tau is not None and 35<=tau<=80 and 0.60<=ask<=0.92 and prob>=0.85 and prob-ask>=0.08 and osc_score is not None and osc_score>=0 and score>=7 and _shape_ok and pcons is not None and pcons>=0.85:_tier="seven_fav"  # AUDIT Dec16 23:41 reachability: 6/6 late TAKEs judge pcons<=.69/None died requote pcons>=.97 bind, burning 20s fav cooldown; near-floor .85+ still reaches requote;conf.append("knight fav prob>=.85 edge>=.08 reach requote fresh pcons>=.97 binds")  # BNB tau48 pcons.576 late alone ROI-39.7 no loosening
 elif CFG.get("seven_fav_early_enabled",True) and tau is not None and 110<=tau<=240 and 0.60<=ask<=0.92 and prob>=0.85 and prob-ask>=0.08 and score>=7 and _shape_ok and (osc_score is None or osc_score>=-0.10):_tier="seven_fav_early"  # AUDIT Dec16 23:41 reachability: HYPE TAKE judge osc-.393 died fresh-osc requote; strongly-negative judge osc cannot reach fresh>=0;conf.append("early fav prob>=.85 edge>=.08 tau110-240 fresh-osc requote")
 if _tier:conf.append(_tier+" righteous tier")
 _marginal=bool(_autonomy and ((opp_ask is not None and opp_ask>=0.92) or osc_score<0))
 if _autonomy:conf.append("seven_judgment autonomy")
 hard=[]
 if _bh["action"]=="veto":hard+=["bar-honor veto: "+r for r in _bh["reasons"]]
 if _tier:
  if _tier=="seven_fav_early":
   if tau is None or tau<110 or tau>240:hard.append("early fav tau outside 110-240")
  elif tau is None or tau<35 or tau>80:hard.append("tier tau outside NOV28 35-80")
  if _tier!="seven_fav_early" and (osc_score is None or osc_score<0):hard.append("tier osc missing/against")
  if opp_ask is not None and opp_ask>=0.92:hard.append("tier opp>=.92")
 elif _raw_band in ("mid","fav"):hard.append(_raw_band+" predicate/judgment fail pcons/edge/prob/osc/bar")
 elif 0.16<ask<0.35:hard.append("ask .16-.35 banned band halves disagree")
 elif not (0.05<=ask<=float(CFG.get("longshot_ask_max",0.16))):hard.append("ask outside dirt cap")
 if prob<0.80:hard.append("prob<.80")
 if tau is not None and (tau<35 or tau>135) and _tier!="seven_fav_early":hard.append("tau outside 35-135")
 if _tier!="seven_fav_early" and (osc_score is None or osc_score<-0.10 or (osc_score<0 and not _autonomy)):hard.append("osc missing/against")
 if opp_ask is not None and (opp_ask>=0.96 or (opp_ask>=0.92 and not _autonomy)):hard.append("opp fight bar")
 if pred_age is not None and pred_age>75:hard.append("pred_age>75s")
 inv=hard+inv
 verdict="PASS" if hard or score<4 else ("TAKE" if _tier else ("TEST-SMALL" if _marginal else ("TAKE" if score>=7 else "TEST-SMALL")))  # NOV28 tier score>=8+bar = not marginal: mid 1.0x, fav 0.5x band sizing (not TEST-SMALL half)
 if _bh["action"]=="test_small" and verdict=="TAKE":verdict="TEST-SMALL";inv.append("bar-honor downgrade: "+"; ".join(_bh["reasons"]))
 return {"score":score,"verdict":verdict,"confluences":conf,"invalidation":inv,"alignment":len(conf),"edge_tags":_et,"bar_fav_ours":_bh["fav_ours"],"bar_shape":_bh["shape"],"bar_aligned":_bh["aligned"],"bar_action":_bh["action"],"seven_judgment":_autonomy,"autonomy_marginal":_marginal,"tier":_tier,"nov28_mode":bool(_tier in ("seven_mid","seven_fav") or _nb=="dirt"),"band":("mid" if _tier=="seven_mid" else "fav" if _tier in ("seven_fav","seven_fav_early") else (_nb or nov28_band_of(ask))),"nov28_band":_nb,"nov28_edge":(round(pcons-ask-(0.01 if fee_rate is None else float(fee_rate))*ask*(1-ask),4) if pcons is not None else None)}
def longshot_only():return bool(CFG.get("longshot_only",True))  # the operator Dec13 06:07: nix regular bets, longshots only
def hold_to_settlement():return bool(CFG.get("hold_to_settlement",True))  # the operator Dec13 06:44: NO cashing out, hold to settlement (epoch3 cash-outs capped wins at ~0.62, payoff 0.81x vs Nov28 held 3.14x); monitor threads still track bid for dashboard, sell branch never fires
def really_leaning(side,ask,opp_ask=None,bar=None):
 """the operator Dec13 04:14: take them when REALLY leaning, not kind of leaning.
 Tickwise bar fav_pct is the lean the operator reads. Measured on bar-era settled
 rows vs TRUE Polymarket outcomes (n=30 current-gate, hold ROI): current
 -2.13 total; bar fav ours >=65% (opp<=0.35) + cheap ask<=0.35 with opp<0.85
 = n=18, win 61%, +2.25. Mid-price kind-of-lean trades (fav 50-60%) were
 the bleed. Cheap stale longshots are preserved (BTC Down ask0.28 opp0.73
 +140% cash-out) UNLESS the bar is fully opposite (>=85%): both wrong-side
 fills the operator had to counteract (BTC Down ask0.07 opp0.94, DOGE Down ask0.15
 opp0.86, same 04:05 window) plus ETH Down ask0.14 opp0.85 all lost on
 Polymarket resolution despite tiny Binance leans / prob>=0.65 exception.
 Returns (ok, fav_pct_ours)."""
 fav_min=float(CFG.get("lean_fav_min_pct",65));cheap_max=float(CFG.get("lean_cheap_ask_max",0.40));opp_block=float(CFG.get("lean_opp_block_pct",85))
 fav_ours=None
 if bar and bar.get("fav_pct") is not None and bar.get("fav"):
  fav_ours=float(bar["fav_pct"]) if bar["fav"]==side else 100.0-float(bar["fav_pct"])
 elif opp_ask is not None:
  fav_ours=round((1.0-float(opp_ask))*100,1)  # proxy: asks sum >1, conservative
 if fav_ours is None:return (True,None)  # no bar read: other guards still apply
 if fav_ours<=100.0-opp_block:return (False,fav_ours)  # bar fully opposite: never fight it, any prob
 if ask is not None and ask<=cheap_max:return (True,fav_ours)  # measured cheap-longshot winners preserved
 return (fav_ours>=fav_min,fav_ours)
def run_window(ts,live=True,only=None):
 load_cfg()
 if CFG.get("kill"):log("KILL SWITCH ON");return []
 if CFG.get("paper"):live=False
 STATUS["paper"]=not live;STATUS["mode"]="PAPER" if not live else "LIVE";save_status()
 STATUS["paper"]=not live;STATUS["mode"]="PAPER" if not live else "LIVE"
 # AUDIT Dec16 13:41 settlement preamble must never eat/kill a dirt mark:
 # settle_pending does sequential gamma reads (timeout=10 per pending key,
 # up to ~7 keys) + paper_settle gamma per open position + 7-coin memory
 # rebuild when outcomes land, all BEFORE any coin evaluates, and main()
 # marks the slot DONE before run_window so a slow/failed preamble loses
 # the mark with no retry. At tau<=150 (dirt tau35-90 ahead) defer settle
 # to next window's early mark (prev-window resolution lands ~tau270, so
 # early marks settle before dirt anyway); exception-isolate each settle
 # so a torn paper_state/learning read cannot kill evaluation either.
 if ts+300-time.time()>150:
  for _settle in (settle_pending,paper_settle):
   try:_settle()
   except Exception as e:log(f"settle deferred {_settle.__name__} {e!r} (marks continue)")
 wal=wallet()
 bankroll=wal if live else paper_state(wal)["equity"]
 if not live:
  with PAPER_LOCK:paper_save(paper_state(wal))  # AUDIT Dec14 10:41 locked: unlocked read+save could overwrite a watcher fill; dashboard paper_stats from first paper window
  STATUS["positions"]={k:v for k,v in STATUS.get("positions",{}).items() if isinstance(v,dict) and v.get("paper")}  # drop stale live positions restored from status.json
 stake=max(1.0,round(bankroll*CFG.get("stake_pct",0.05),2))
 STATUS["wallet"]=wal;STATUS["stake"]=stake;STATUS["window"]=ts;save_status();log(f"window {ts} wallet {wal:.2f} stake {stake:.2f} mode={STATUS['mode']} live={live}")
 def one(coin):
  try:
   if coin in TRADED.get(ts,set()):log(f"{coin} duplicate guard");return None
   m,toks,asks=market(coin,ts)
   if asks[0] is not None and asks[1] is not None and asks[0]+asks[1]>1.15:
    # AUDIT Dec14 02:41: unseeded alt books [0.91,0.91] since 01:54 returned before PRED,
    # so the 2s watcher was blind on 5/7 coins if a book seeded mid-window (dirt birth missed
     # until next mark+LLM). Quant p_norm PRED instead (no LLM, no learning row); every
    # watcher gate (prob>=0.80 dirt, osc, judgment, VWAP, lean) unchanged.
    BOOK_STATE[coin]={"asks":asks,"tradeable":False,"ts":time.time()}
    _k1=klines(coin,"1m",60);_wk=[k for k in _k1 if k[0]>=ts*1000];_wopen=float(_wk[0][1]) if _wk else float(_k1[-1][1]);_last=float(_k1[-1][4])
    _closes=[float(k[4]) for k in _k1];_rets=[math.log(_closes[i]/_closes[i-1]) for i in range(1,len(_closes))]
    _sig1=statistics.pstdev(_rets)*100 if len(_rets)>2 else 0.02;_tau=max(1,ts+300-time.time());_sig=_sig1*math.sqrt(_tau/60)
    _mv=round((_last/_wopen-1)*100,4);_z=_mv/_sig if _sig else 0;_pn=round(0.5*(1+math.erf(_z/math.sqrt(2))),3)
    PRED[coin]={"window":ts,"ts":time.time(),"p_up":max(0.01,min(0.99,_pn)),"p_norm":_pn,"osc":oscillators(_k1,_wopen),"bar_intuition":None,"toks":toks,"cid":m.get("conditionId"),"asks":asks,"fee_rate":(m.get("feeSchedule") or {}).get("rate"),"fee_exponent":(m.get("feeSchedule") or {}).get("exponent"),"quant_stale_book":True}
    _record_pred_hist(coin,ts,PRED[coin])
    log(f"{coin} stale/wide book {asks} quant PRED p_norm={_pn} tau={_tau:.0f} (watcher armed, no LLM)")
    return None
   BOOK_STATE[coin]={"asks":asks,"tradeable":any(a is not None and float(CFG.get("dirt_ask_min",0.05))<=a<=float(CFG.get("dirt_ask_max",0.16)) for a in asks),"ts":time.time()}  # AUDIT Dec15 01:41: dirt band has a floor - sub-0.05 asks are prob-against, not dirt-tradeable
   k1=klines(coin,"1m",60);k5=klines(coin,"5m",48)
   # bar motion: intra-window 1m closes vs window open approx first 1m open in window
   wk=[k for k in k1 if k[0]>=ts*1000]
   wopen=float(wk[0][1]) if wk else float(k1[-1][1]);last=float(k1[-1][4])
   motion=[round((float(k[4])/wopen-1)*100,4) for k in wk]
   closes=[float(k[4]) for k in k1];rets=[math.log(closes[i]/closes[i-1]) for i in range(1,len(closes))]
   sig1=statistics.pstdev(rets)*100 if len(rets)>2 else 0.02;tau_s=max(1,ts+300-time.time());sig_rem=sig1*math.sqrt(tau_s/60)
   mv=round((last/wopen-1)*100,4);z=mv/sig_rem if sig_rem else 0
   p_norm=0.5*(1+math.erf(z/math.sqrt(2)))
   _pcons=nov28_pcons(coin,ts)
   feat={"coin":coin,"nov28_pcons":_pcons,"pcons_note":"Nov28 Tickwise TWAP60 conservative prob: pcons_up/pcons_down are worst-case over ref/vol/basis; >=0.80 on a dirt ask<=0.16 tau35-80 was the founding longshot shape (ETH Down 0.153). Weigh agreement/disagreement with your p_up; learning.pcons_learning tracks its record vs yours.","quant":{"sigma_1m_pct":round(sig1,4),"sigma_remaining_pct":round(sig_rem,4),"z_move":round(z,2),"p_up_normal_model":round(p_norm,3),"note":"window move already banked; remaining sigma shrinks with tau - a -0.03% move with 0.02% remaining sigma is strongly Down"},"tau":ts+300-time.time(),"history_profile":PROFILE.get(coin),
   "live_1m":stats(closed_only(k1,60000)),"live_5m":stats(closed_only(k5,300000)),
   "recent_1m_closes":[float(k[4]) for k in k1[-15:]],
   "recent_5m_closes":[float(k[4]) for k in k5[-12:]],
   "tickwise_bar_motion_pct":motion,"window_move_pct":round((last/wopen-1)*100,4),
   "oscillators":oscillators(k1,wopen),"bar_lean":bar_summary(ts,coin),"tickwise_bar":(STATUS.get("tickwise_bars") or {}).get(coin),"tickwise_bar_path":bar_path_summary(ts,coin),
   "longshot_lens":{"asks_up_down":asks,
    "cheap_side":("Up" if (asks[0] is not None and (asks[1] is None or asks[0]<=asks[1])) else "Down"),
    "cheap_ask":min([a for a in asks if a is not None],default=None),
    "opp_ask":max([a for a in asks if a is not None],default=None),
    "rule":"judge Binance/bar first, do not anchor to ask; cheap .15-.40 + opp<.85 + your prob cheap side>=.50 = engineered longshot"},
   "note":"asks shown ONLY for longshot lens; p_up must be independent Binance/bar judgment","learning":learning(coin)}
   feat["bar_learning"]=feat["learning"].get("bar_learning");feat["tickwise_bar_learning"]=feat["learning"].get("tickwise_bar_learning");feat["bar_intuition"]=(feat["learning"].get("tickwise_bar_learning") or {}).get("bar_intuition");feat["longshot_learning"]=feat["learning"].get("longshot_learning")
   feat["knight_memory"]=knight_memory(coin,learn=feat["learning"],prof=feat.get("history_profile"))
   _tau0=ts+300-time.time()
   # Late-window deadline: LLM must answer with time left to requote+fill.
   # tau<=60: single attempt, timeout leaves >=12s for execution; stale late
   # answers are discarded below, never traded.
   if _tau0<=60:p,reason,model=llm(coin,feat,timeout=max(5,min(20,_tau0-12)),attempts=1)
   elif _tau0<=150:p,reason,model=llm(coin,feat,timeout=max(5,min(25,_tau0-45)),attempts=1)  # AUDIT Dec16 08:41 dirt-window deadline: default 35s x3 at tau61-150 could block pool past dirt tau35-90 for ALL coins (bnb 35s timeout 08:37); single attempt returns by tau>=45, quant fallback on failure
   else:p,reason,model=llm(coin,feat,timeout=20,attempts=2)  # AUDIT Dec16 08:41 early marks capped ~42s worst so hung knight cannot skip next mark
   if p is None:
    # RIGHTEOUS Dec13 15:30: LLM JSON failures (108 errs/hr, 40 dead evals)
    # left coin with no PRED -- watcher/dirt blind. Quant p_norm fallback
    # (same prob sanity-override already trusts); all gates unchanged.
    p=round(p_norm,3);reason=f"quant fallback llm failed p_norm={p}";log(f"{coin} quant fallback p_up={p}")
   raw_p=p;cal_shift=0.0
   if p is not None and ts+300-time.time()<12:
    log(f"{coin} late LLM answer discarded tau={ts+300-time.time():.0f} (too late to fill safely)");return None
   if p is not None:
    p=max(0.01,min(0.99,p))
    if abs(p-p_norm)>0.5:p=round(p_norm,3);reason+=" [quant sanity override]"
    p,cal_shift=calibrate(p,feat["learning"],coin)
    if cal_shift:reason+=f" [cal shift {cal_shift:+.3f} n={feat['learning'].get('unique_windows',0)}]"
   STATUS["agents"][coin]={"knight":KNIGHTS[coin]["name"],"memory":"memory/"+coin+".json","p_up":p,"asks":asks,"move_pct":feat["window_move_pct"],"model":model,"reason":reason,"ts":time.time(),"learning":feat["learning"]};save_status();log(f"{coin} p_up={p} asks={asks} move={feat['window_move_pct']}% model={model} {reason}")
   if p is None:return None
   PRED[coin]={"window":ts,"ts":time.time(),"p_up":p,"p_norm":round(p_norm,3),"pcons":_pcons,"osc":feat.get("oscillators"),"bar_intuition":feat.get("bar_intuition"),"toks":toks,"cid":m.get("conditionId"),"asks":asks,
    "fee_rate":(m.get("feeSchedule") or {}).get("rate"),"fee_exponent":(m.get("feeSchedule") or {}).get("exponent")}
   _record_pred_hist(coin,ts,PRED[coin])
   _bar=feat["bar_lean"];_twb=feat.get("tickwise_bar") or {}
   _ls_side="Up" if p>=0.5 else "Down";_ls_prob=p if _ls_side=="Up" else 1-p;_ls_ask=asks[0] if _ls_side=="Up" else asks[1];_ls_opp=asks[1] if _ls_side=="Up" else asks[0]
   _osc=(feat.get("oscillators") or {}).get("score_up");_osc_side=None if _osc is None else (_osc if _ls_side=="Up" else -_osc)
   rec={"longshot":longshot_ok(_ls_prob,_ls_ask,_ls_opp,coin=coin,osc_score=_osc_side),"osc_score_up":_osc,"window":ts,"coin":coin,"p_up":p,"raw_p":raw_p,"p_norm":round(p_norm,3),"cal_shift":cal_shift,"tau":round(ts+300-time.time()),"ask":asks,"model":model,"reason":reason,"outcome":None,"ts":time.time(),
    "bar":{"last_lean_pct":_bar.get("last_lean_pct"),"flips":_bar.get("flips"),"persist_s":_bar.get("persist_s"),"lean_velocity_10s_pct":_bar.get("lean_velocity_10s_pct"),"samples":_bar.get("samples")},
   "tickwise_bar":({k:_twb.get(k) for k in ("up_mid","fav","fav_pct","flips","samples","tau")} if _twb else None),"tickwise_bar_path":feat.get("tickwise_bar_path"),"nov28_mode":None,"band":None,"pcons":_pcons,"pcons_agree_llm":(None if not _pcons else (_pcons["c"]>=0.5)==(p>=0.5)),"judgment":judge_candidate(coin,_ls_side,_ls_prob,_ls_ask,_ls_opp,tau=round(ts+300-time.time()),osc_score=_osc_side,bar_path=feat.get("tickwise_bar_path"),bar_vel=bar_vel_60(ts,coin,_ls_side),shape_hold=(((feat.get("bar_intuition") or {}).get("shape_stats") or {}).get((feat.get("tickwise_bar_path") or {}).get("shape"),{}) or {}).get("fav_held_shrunk"),pcons=pcons_side(_pcons,_ls_side),fee_rate=(m.get("feeSchedule") or {}).get("rate"))}  # AUDIT Dec16 19:41 learning judge parity
   rec["nov28_mode"]=bool((rec.get("judgment") or {}).get("nov28_mode"));rec["band"]=(rec.get("judgment") or {}).get("band")
   with LEARNING_LOCK:
    with open(os.path.join(HERE,"learning.jsonl"),"a") as f:f.write(json.dumps(rec)+"\n")  # AUDIT Dec14 08:41 serialized append, 7 coin threads interleave otherwise
   side="Up" if p>=0.5 else "Down";prob=p if side=="Up" else 1-p;ask=asks[0] if side=="Up" else asks[1]
   _tau=ts+300-time.time()
   # Late-window edge bar 0.02 (was 0.03): late predictions are far more accurate
   # (tau60-120 acc .803 vs tau200-300 .613), so a smaller edge late is worth
   # taking -- this replaces volume deferred early, it does not choke trades.
   need=(0.02 if _tau<=120 else CFG.get("edge",0.03))+CFG.get("coin_edge",{}).get(coin,0)
   # late firing must clear edge NET of taker fee (BTC fee rate 0.05 bites)
   _fee=fee_rate_for(coin,{"_fee_rate":(m.get("feeSchedule") or {}).get("rate")})*ask*(1-ask) if ask else 0
   _edge_net=(prob-ask-_fee) if (ask is not None and _tau<=60) else (prob-ask if ask is not None else -1)
   _nb_pre=nov28_mode_band(ask,pcons_side(_pcons,side),_tau,opp_ask=(asks[1] if side=="Up" else asks[0]),fee_rate=fee_rate_for(coin,{"_fee_rate":(m.get("feeSchedule") or {}).get("rate")}))
   if ask is None or ask<0.05 or ask>0.92 or ((_edge_net<need or (prob<CFG.get("prob_floor",0.55) and prob-ask<0.08)) and not (_nb_pre in ("mid","fav") and prob>=0.90)):
    log(f"{coin} no trade {side} prob={prob:.3f} ask={ask} edge={None if ask is None else round(prob-ask,3)} need={need:.3f} tau={_tau:.0f}");return None
   # Market-bar disagreement guard (the operator 04:09 Dec13: BTC bar fully Up,
   # system took Down): Polymarket ask IS the bar the operator sees. Opposite ask
   # >=0.85 means market/bar strongly opposite; a coin-flip prob (~0.505
   # calibration floor) vs a 0.05-0.15 ask is reference mismatch / stale
   # Binance-vs-Poly open, NOT edge. Only a genuinely strong prob (>=0.65)
   # may fight an 85%+ opposite bar. Cheap longshots vs <0.85 opposite
   # (e.g. BTC Down 03:53 prob .505 ask .28 opp .73, +140%) still trade.
   _opp=asks[1] if side=="Up" else asks[0]
   _tw=(STATUS.get("tickwise_bars") or {}).get(coin)
   if _tw and _tw.get("window")!=ts:_tw=None
   _lean_ok,_fav=really_leaning(side,ask,_opp,_tw)
   _osc_side_pre=None if (feat.get("oscillators") or {}).get("score_up") is None else ((feat.get("oscillators") or {}).get("score_up") if side=="Up" else -(feat.get("oscillators") or {}).get("score_up"))
   _judge_pre=judge_candidate(coin,side,prob,ask,_opp,tau=_tau,osc_score=_osc_side_pre,bar_path=feat.get("tickwise_bar_path"),bar_vel=bar_vel_60(ts,coin,side),shape_hold=(((feat.get("bar_intuition") or {}).get("shape_stats") or {}).get((feat.get("tickwise_bar_path") or {}).get("shape"),{}) or {}).get("fav_held_shrunk"),pcons=pcons_side(_pcons,side),fee_rate=(m.get("feeSchedule") or {}).get("rate"))  # AUDIT Dec16 19:41 pre-judge parity: final judge passes shape_hold (+/-1) + fee, pre-judge (autonomy/tier bypass) omitted both
   if (_judge_pre.get("seven_judgment") or _judge_pre.get("tier")) and _judge_pre.get("bar_action")!="veto" and (_fav is None or _fav>15 or ask>=0.35):_lean_ok=True  # Dec17 bar-honor: no blanket trap override
   if not _lean_ok:
    log(f"{coin} NOT-REALLY-LEANING skip {side} prob={prob:.3f} ask={ask} opp_ask={_opp} bar_fav_ours={_fav}% need>={CFG.get('lean_fav_min_pct',65)}% (or cheap<={CFG.get('lean_cheap_ask_max',0.35)} opp<85) spot_lean={_bar.get('last_lean_pct')}% flips={_bar.get('flips')} persist={_bar.get('persist_s')}s tau={_tau:.0f}");return None
   # Early-mark defer (the operator: more winners, not fewer trades): at tau>170 only
   # cheap/stale asks (<=0.50) or huge edge (>=0.15) trade now; mid-price early
   # picks were the losers (fills ask 0.50-0.65: -$10.52/29). The coin is NOT
   # cut -- it re-evaluates at the 150s/80s marks with a much better read, and
   # the window-cap slot stays free for a better pick.
   if _tau>170 and ask>0.50 and prob-ask<0.15 and not _judge_pre.get("tier"):
    log(f"{coin} DEFER early {side} prob={prob:.3f} ask={ask} edge={prob-ask:.3f} tau={_tau:.0f} (re-eval at 150/80)");return None
   _osc2=(feat.get("oscillators") or {}).get("score_up");_ls=longshot_ok(prob,ask,_opp,coin=coin,osc_score=None if _osc2 is None else (_osc2 if side=="Up" else -_osc2))
   if longshot_only() and not _ls and not _judge_pre.get("seven_judgment") and not _judge_pre.get("tier"):
    log(f"{coin} LONGSHOT-ONLY skip regular {side} prob={prob:.3f} ask={ask} opp_ask={_opp} edge={prob-ask:.3f} tau={_tau:.0f} judge_score={_judge_pre.get('score')} verdict={_judge_pre.get('verdict')} pcons_side={pcons_side(_pcons,side)} osc={_osc_side_pre} inv={_judge_pre.get('invalidation')}");return None
   if _judge_pre.get("seven_judgment"):_ls=True
   _osc_side=None if _osc2 is None else (_osc2 if side=="Up" else -_osc2)
   _shape=(feat.get("tickwise_bar_path") or {}).get("shape")
   _sh=((feat.get("bar_intuition") or {}).get("shape_stats") or {}).get(_shape,{}).get("fav_held_shrunk")
   _judge=judge_candidate(coin,side,prob,ask,_opp,tau=_tau,osc_score=_osc_side,bar_path=feat.get("tickwise_bar_path"),bar_vel=bar_vel_60(ts,coin,side),shape_hold=_sh,pcons=pcons_side(_pcons,side),fee_rate=(m.get("feeSchedule") or {}).get("rate"))  # AUDIT Dec16 19:41 main judge fee parity watcher/resting
   if CFG.get("judgment_enabled",True) and _judge["verdict"]=="PASS":
    log(f"{coin} JUDGMENT PASS {side} score={_judge['score']} prob={prob:.3f} ask={ask} tau={_tau:.0f} inv={_judge['invalidation']}");return None
   _tier=_judge.get("tier");limit=round(min(0.59 if _tier=="seven_mid" else (float(CFG.get("dirt_ask_max",0.16)) if _ls and not _tier else 0.92),ask+(0.01 if _tier in ("seven_fav","seven_fav_early") else 0.02)),2)  # AUDIT Dec14 01:41 dirt limit cap; tier band caps
   if _ls:log(f"{coin} LONGSHOT ENGINEERED {side} judge={_judge['verdict']} score={_judge['score']} align={_judge['alignment']} prob={prob:.3f} ask={ask} opp_ask={_opp} edge={prob-ask:.3f} bar_fav_ours={_fav}% tau={_tau:.0f} conf={_judge['confluences']}")
   return dict(token=toks[0 if side=="Up" else 1],shares=round(stake/limit,2),limit=limit,rate=fee_rate_for(coin,{"_fee_rate":(m.get("feeSchedule") or {}).get("rate")}),tick=0.01,neg_risk=False,cid=m.get("conditionId"),p_side=prob,edge=round(prob-ask,4),cash=wal,equity=wal,stake_frac=stake/max(wal,1),max_min_frac=1.0,end=ts+300,tau=ts+300-time.time(),signal_ts=time.time(),_coin=coin,_side=side,_ask=ask,_prob=prob,_need=(0.08 if _judge.get("tier")=="seven_mid" else (0.03 if _judge.get("tier")=="seven_fav" else need)),_longshot=_ls and not _judge.get("tier"),_edge_path=_judge.get("tier") or ("seven_judgment" if _judge.get("seven_judgment") else "main_longshot"),_tier=_judge.get("tier"),_osc=_osc_side,_tau=round(_tau),_bar_fav_ours=_fav,_judgment_score=_judge["score"],_judgment_verdict=_judge["verdict"],_confluences=_judge["confluences"],_invalidation=_judge["invalidation"],_alignment=_judge["alignment"],_pcons=_pcons,_pcons_side=pcons_side(_pcons,side),_stake_mult=(0.5 if _judge.get("bar_action")=="test_small" else nov28_stake_mult("mid") if _judge.get("tier")=="seven_mid" else nov28_stake_mult("fav") if _judge.get("tier")=="seven_fav" else 0.5 if _judge["verdict"]=="TEST-SMALL" else 1.0),_bar_test_small=_judge.get("bar_action")=="test_small",_seven_judgment=bool(_judge.get("seven_judgment")),_nov28_mode=bool(_judge.get("nov28_mode")),_band=_judge.get("band"),_opp=_opp,_spread=None,_fee_rate=(m.get("feeSchedule") or {}).get("rate"),_fee_exponent=(m.get("feeSchedule") or {}).get("exponent"))
  except Exception as e:
   log(f"{coin} err {e!r}");return None
 coins=only or COINS
 with ThreadPoolExecutor(max_workers=7) as ex:intents=[x for x in ex.map(one,coins) if x]
 # window stake cap: keep highest EV first (prob/ask), NOT raw edge. Same number
 # of trades/slots -- better picks fill them. Measured on 44 windows: same 87
 # picks, hold ROI +26.3% -> +33.1% just from ranking (raw edge favoured
 # mid-price marginal picks over cheap winners).
 intents.sort(key=lambda i:(1 if i.get("_longshot") else 0,i["_prob"]/max(i["_ask"],0.01)),reverse=True)  # engineered longshots get window-cap slot first, then EV
 cap=max(stake,bankroll*CFG.get("max_window_stake_pct",0.35));kept=[];spent=window_spent(ts,stake)  # AUDIT Dec16 16:41 actual stakes, not count x base
 sides=side_counts(ts)  # seed: watcher/prior-mark fills this window count toward max_same_side
 for i in intents:
  if sides.get(i["_side"],0)>=CFG.get("max_same_side",3):log(f"same-side cap skip {i['_coin']} {i['_side']}");continue
  _cost=expected_stake(stake,i)
  if spent+_cost<=cap+0.01:kept.append(i);spent+=_cost;sides[i["_side"]]=sides.get(i["_side"],0)+1
  else:log(f"window cap skip {i['_coin']}")
 intents=kept
 if not intents:log("no intents");return []
 meta=[dict({k:i.get(k) for k in ("_coin","_side","_ask","_prob","_need","_longshot","limit","shares","token","_fee_rate","_fee_exponent","_edge_path","_osc","_tau","_bar_fav_ours","_judgment_score","_judgment_verdict","_confluences","_invalidation","_alignment","_pcons","_pcons_side","_stake_mult","_bar_test_small","_seven_judgment","_tier","_nov28_mode","_band","_opp","_spread")},_stake=stake,_signal_ts=i.get("signal_ts",time.time()),_badge=bet_badge(not live,bool(i.get("_longshot")))) for i in intents]  # AUDIT Dec14 13:41 main meta parity: _osc/_stake_mult/judgment were stripped, TEST-SMALL filled full
 for i in intents:
  for k in list(i):
   if k.startswith("_"):del i[k]
 if not live:
  STATUS["mode"]="PAPER";STATUS["paper"]=True
  got=set(claim(ts,[m["_coin"] for m in meta],[m["_side"] for m in meta],{m["_coin"]:expected_stake(stake,m) for m in meta}));filled=[]
  for m in meta:
   if m["_coin"] not in got:continue
   fm=paper_fill(ts,m,stake,wal,source="main")
   if fm:filled.append(fm);WINDOW_STAKES.setdefault(ts,{})[m["_coin"]]=float(fm.get("_stake",stake))  # actual (partial/stacked) replaces reserve
   else:release(ts,[m["_coin"]])
  STATUS["trades"].append({"window":ts,"bets":filled,"result":"PAPER realistic fill" if filled else "PAPER no fill","paper":True});save_status()
  log(f"PAPER fills {filled}");return filled
 pairs=[(i,m) for i,m in zip(intents,meta) if m["_coin"] not in EXECUTED.get(ts,set())];intents=[x[0] for x in pairs];meta=[x[1] for x in pairs]
 if not intents:log("all already executed (duplicate guard)");return []
 # requote fresh asks (LLM latency makes first quote stale), drop if edge gone
 fresh=[]
 for i,m in zip(intents,meta):
  try:
   b=S.get("https://clob.polymarket.com/book",params={"token_id":i["token"]},timeout=5).json()
   a=sorted(float(x["price"]) for x in b.get("asks",[]));ask=a[0] if a else None
  except:ask=None
  _lean=bar_summary(ts,m["_coin"]).get("last_lean_pct") if ts+300-time.time()<=60 else None
  if _lean is not None and abs(_lean)>=0.02 and (_lean>=0)!=(m["_side"]=="Up"):
   if (m.get("_seven_judgment") or m.get("_tier")) and (m.get("_pcons_side") or 0)>=(0.90 if m.get("_tier") else 0.80) and m["_prob"]>=0.80 and m.get("_judgment_verdict") in ("TAKE","TEST-SMALL"):
    m["_lean_flip_test_small"]=True;m["_stake_mult"]=min(float(m.get("_stake_mult",1.0)),0.5);log(f"requote lean-flip TIER/AUTONOMY-SURVIVE test-small {m['_coin']} {m['_side']} lean={_lean}% pcons_side={m.get('_pcons_side')} tau={ts+300-time.time():.0f}")  # Dec16 freq: autonomy/pcons rescue survives lean-flip half-size
   else:
    log(f"requote lean-flip drop {m['_coin']} {m['_side']} lean={_lean}% tau={ts+300-time.time():.0f}");TRADED.get(ts,set()).discard(m["_coin"]);continue
  _tw=(STATUS.get("tickwise_bars") or {}).get(m["_coin"])
  if _tw and _tw.get("window")!=ts:_tw=None
  _lean_ok,_fav=really_leaning(m["_side"],ask,None,_tw)
  if ask is not None and not _lean_ok and not (m.get("_seven_judgment") or m.get("_tier")):
   log(f"requote NOT-REALLY-LEANING drop {m['_coin']} {m['_side']} ask={ask} bar_fav_ours={_fav}% tau={ts+300-time.time():.0f}");TRADED.get(ts,set()).discard(m["_coin"]);continue
  if longshot_only() and ask is not None and ask<=float(CFG.get("dirt_ask_max",0.16)) and m["_prob"]>=float(CFG.get("dirt_prob_min",0.80)):
   _fpn,_fosc=fresh_quant(m["_coin"],ts);_fprob=None if _fpn is None else (_fpn if m["_side"]=="Up" else round(1-_fpn,3))  # AUDIT Dec14 05:41 live parity main collapse-stale-prob
   _pcs=pcons_side(nov28_pcons(m["_coin"],ts),m["_side"])  # fresh collapse veto parity
   if _fprob is None or _fprob<0.50 or ((_fprob<float(CFG.get("dirt_prob_min",0.80))) and (_pcs is None or _pcs<float(CFG.get("dirt_prob_min",0.80)))):  # fresh collapse veto parity
    log(f"requote MAIN-COLLAPSE-STALE-PROB drop {m['_coin']} {m['_side']} prob={m['_prob']} fresh_prob={_fprob} ask={ask}");TRADED.get(ts,set()).discard(m["_coin"]);continue
  if longshot_only() and not (longshot_ok(m["_prob"],ask,coin=m.get("_coin"),osc_score=m.get("_osc")) or dirt_ok(m["_prob"],ask,osc_score=m.get("_osc")) or m.get("_seven_judgment") or m.get("_tier")):  # AUDIT Dec14 13:41 live requote osc parity, was always-drop
   log(f"requote LONGSHOT-ONLY drop regular {m['_coin']} {m['_side']} ask={ask} prob={m['_prob']}");TRADED.get(ts,set()).discard(m["_coin"]);continue
  if ask is None or ask>0.92 or abs(ask-m["_ask"])>0.05 or m["_prob"]-ask<m.get("_need",CFG.get("edge",0.03)+CFG.get("coin_edge",{}).get(m["_coin"],0)):
   log(f"requote drop {m['_coin']} ask={ask} prob={m['_prob']}");TRADED.get(ts,set()).discard(m["_coin"]);continue
  i["limit"]=round(min(0.59 if m.get("_tier")=="seven_mid" else 0.92 if m.get("_tier")=="seven_fav" else float(CFG.get("dirt_ask_max",0.16)) if longshot_only() else 0.92,ask+(0.01 if m.get("_tier")=="seven_fav" else 0.02 if m.get("_tier")=="seven_mid" else 0.03)),2)  # Dec16 freq: watcher/marks tier limit parity live requote  # AUDIT Dec14 01:41 dirt limit cap;m["_stake"]=expected_stake(stake,m,ask=ask);i["shares"]=round(m["_stake"]/i["limit"],2)  # AUDIT Dec16 16:41 live stake-mult/stacked parity;m["limit"]=i["limit"];m["shares"]=i["shares"];m["_ask"]=ask;i["edge"]=round(m["_prob"]-ask,4);fresh.append((i,m))
 if not fresh:log("all requote dropped");return []
 intents=[x[0] for x in fresh];meta=[x[1] for x in fresh]
 got=set(claim(ts,[m["_coin"] for m in meta],[m["_side"] for m in meta],{m["_coin"]:float(m.get("_stake",stake)) for m in meta}))
 pairs=[(i,m) for i,m in zip(intents,meta) if m["_coin"] in got]
 if not pairs:log("all already claimed (atomic guard)");return []
 intents=[x[0] for x in pairs];meta=[x[1] for x in pairs]
 ex=executors.LiveExecutor(live_creds.load(),books_fn=books_fn)
 res=ex.execute(intents);STATUS["trades"].append({"window":ts,"bets":meta,"result":str(res)});save_status();log(f"LIVE bets {meta} result {res}")
 for m,r in zip(meta,res):
  if isinstance(r,dict) and r.get("shares"):m["shares"]=min(r["shares"],round(m.get("_stake",1)/max(m["limit"],0.01)*1.2,2))  # cap: result shares can exceed this fill
  if (r.get("ok") if isinstance(r,dict) else getattr(r,"ok",False)):
   STATUS["last_bet_alert"]={"badge":m.get("_badge",bet_badge(False,bool(m.get("_longshot")))),"coin":m["_coin"],"side":m["_side"],"stake":m.get("_stake"),"ask":m.get("_ask"),"prob":m.get("_prob"),"longshot":bool(m.get("_longshot")),"paper":False,"window":ts,"ts":time.time()};save_status();log(f"{STATUS['last_bet_alert']['badge']} ALERT LIVE FILL {m['_coin']} {m['_side']}");announce(f"Bet alert. {m['_coin'].upper()} {m['_side']}{' longshot' if m.get('_longshot') else ''} filled")
   threading.Thread(target=cashout,args=(ts,m),daemon=True).start()
  else:release(ts,[m["_coin"]])
 with open(os.path.join(HERE,"trades.jsonl"),"a") as f:f.write(json.dumps({"window":ts,"bets":meta,"result":str(res),"wallet":wal,"stake":stake})+"\n")
 return res
def books_fn(tokens,max_age=1.0,rest=False):
 out={}
 for tok in tokens:
  try:
   b=S.get("https://clob.polymarket.com/book",params={"token_id":tok},timeout=5).json()
   out[tok]={"asks":sorted((float(x["price"]),float(x["size"])) for x in b.get("asks",[])),
             "bids":sorted(((float(x["price"]),float(x["size"])) for x in b.get("bids",[])),reverse=True)}
  except:out[tok]={"asks":[],"bids":[]}
 return out
def cashout(ts,m):
 # monitor every 2s, sell at max profit judgment; PAPER/kill = never place live sell
 load_cfg();log(f"HOLD-TO-SETTLEMENT live {m.get('_coin')} {m.get('_side')} hold={hold_to_settlement()} (no cash-out; bid monitored for dashboard only)")
 if CFG.get("paper") or CFG.get("kill"):log(f"CASHOUT skipped mode={'PAPER' if CFG.get('paper') else 'KILL'} {m.get('_coin')}");return
 try:
  creds=live_creds.load();ex=executors.LiveExecutor(creds,books_fn=books_fn);peak_bid=0.0;last_skip=0
  stake=float(m.get("_stake",round(m["shares"]*m["limit"],2)))
  while time.time()<ts+285:
   load_cfg()
   if CFG.get("paper") or CFG.get("kill"):log(f"CASHOUT stopped mode={'PAPER' if CFG.get('paper') else 'KILL'} {m.get('_coin')}");return
   b=S.get("https://clob.polymarket.com/book",params={"token_id":m["token"]},timeout=5).json()
   bids=sorted((float(x["price"]) for x in b.get("bids",[])),reverse=True);bid=bids[0] if bids else 0
   tau=ts+300-time.time();profit=bid/m["limit"]-1;peak_bid=max(peak_bid,bid)
   # net at worst acceptable fill (bid-slippage), after buy+sell taker fees
   econ=cashout_gate(m["_coin"],m["shares"],stake,bid,tau,m) if bid else None
   STATUS.setdefault("positions",{})[m["_coin"]]={"side":m["_side"],"entry":round(stake/m["shares"],4) if m["shares"] else m["limit"],
    "bid":bid,"peak_bid":peak_bid,"profit_pct":round(econ["net_pct"]*100,1) if econ else round(profit*100,1),
    "gross_profit_pct":round(profit*100,1),"net_pct":econ["net_pct"] if econ else None,"tau":round(tau)};save_status()
   trailing_lock=peak_bid>=0.85 and bid<=peak_bid-0.07 and bid>m["limit"]  # lock near-max profit on giveback
   if bid and not hold_to_settlement() and (bid>=0.90 or trailing_lock or (profit>=0.50 and bid>=m["_prob"]-0.02) or (tau<25 and bid>m["limit"])):  # the operator: no cash-out, hold to settlement
    if not econ["ok"]:
     # trigger fired but fees+slippage eat it: hold (settlement beats a fee-eaten sell)
     if time.time()-last_skip>30:
      last_skip=time.time();log(f"CASHOUT SKIP net-gate {m['_coin']} {m['_side']} bid={bid} min={econ['min_price']} net={econ['net_pct']:.1%} need>={econ['need_net_pct']:.0%} fees={econ['fees']:.4f} fee_rate={econ['fee_rate']} tau={tau:.0f}")
     time.sleep(2);continue
    r=ex.new.place_market_order(token_id=str(m["token"]),side="SELL",shares=str(m["shares"]),min_price=str(econ["min_price"]),order_type="FAK")
    verified=bool(getattr(r,"ok",False) and getattr(r,"order_id",None) and ((getattr(r,"making_amount",0) or 0)>0 or (getattr(r,"taking_amount",0) or 0)>0))
    # actual net from real proceeds (taking_amount), minus estimated sell fee (not deducted in taking_amount)
    proceeds=float(getattr(r,"taking_amount",0) or 0)
    sell_px=proceeds/m["shares"] if proceeds and m["shares"] else bid
    actual=net_cashout(m["_coin"],m["shares"],stake,sell_px,m)
    log(f"CASHOUT {'VERIFIED' if verified else 'FAILED no-announce'} {m['_coin']} {m['_side']} bid={bid} min={econ['min_price']} peak={peak_bid} gross={profit:.1%} net_est={actual['net_pct']:.1%} fees={actual['fees']:.4f} tau={tau:.0f} {r}")
    if not verified:time.sleep(2);continue
    try:
     with open(os.path.join(HERE,"cashouts.jsonl"),"a") as f:f.write(json.dumps({"window":ts,"coin":m["_coin"],"side":m["_side"],"entry_limit":m["limit"],"bid":bid,"peak_bid":peak_bid,"profit_pct":round(profit*100,1),"net_profit_pct_est":round(actual["net_pct"]*100,1),"net_est":actual["net"],"buy_fee_est":actual["buy_fee"],"sell_fee_est":actual["sell_fee"],"fee_rate":actual["fee_rate"],"min_price":econ["min_price"],"proceeds":proceeds,"tau":round(tau),"shares":m["shares"],"stake":stake,"ts":time.time()})+"\n")
    except Exception as e:log(f"cashout record err {e!r}")
    STATUS["trades"].append({"cashout":m,"bid":bid,"verified":True,"result":str(r)});STATUS.get("positions",{}).pop(m["_coin"],None);save_status()
    announce(f"Trader reporting. Cash out {m['_coin'].upper()} {m['_side']}, net profit {actual['net_pct']*100:.0f} percent after fees. Bank {(STATUS.get('wallet') or 0):.2f} dollars.");return
   time.sleep(2)
 except Exception as e:log(f"cashout err {e!r}")

BAR={};BAR_OPEN={};BAR_LOCK=threading.Lock()
def bar_summary(ts,coin):
 with BAR_LOCK:series=list(BAR.get((ts,coin),[]))
 if not series:return {"series":[],"last_lean_pct":None,"flips":0}
 signs=[1 if x[1]>=0 else -1 for x in series]
 flips=sum(1 for i in range(1,len(signs)) if signs[i]!=signs[i-1])
 last=series[-1][1]
 # persistence: seconds leaning current side consecutively at end
 persist=0
 for x in reversed(series):
  if (x[1]>=0)==(last>=0):persist+=2
  else:break
 vel=round(last-series[-6][1],4) if len(series)>=6 else None  # lean change last ~10s
 return {"series":[[x[0],x[1]] for x in series[-30:]],"last_lean_pct":last,"lean_side":"Up" if last>=0 else "Down",
  "flips":flips,"persist_s":persist,"lean_velocity_10s_pct":vel,"samples":len(series)}
def bar_sampler():
 # the operator Dec 13: each LLM watches up/down bar lean side to side till last seconds.
 # Sample spot vs window open every 2s for all 7 coins, all window long.
 while True:
  try:
   now=time.time();ts=int(now);ts-=ts%300;tau=ts+300-now
   with BAR_LOCK:
    for k in list(BAR):
     if k[0]<ts-300:del BAR[k]
    for k in list(BAR_OPEN):
     if k[0]<ts-300:del BAR_OPEN[k]
   for coin in COINS:
    if (ts,coin) not in BAR_OPEN:
     try:
      ks=klines(coin,"1m",1,start_ms=ts*1000)
      if ks and ks[0][0]==ts*1000:
       with BAR_LOCK:BAR_OPEN[(ts,coin)]=float(ks[0][1])
     except Exception:pass
   prices={}
   try:
    syms=json.dumps([c.upper()+"USDT" for c in COINS if c!="hype"],separators=(",",":"))
    r=S.get("https://data-api.binance.vision/api/v3/ticker/price",params={"symbols":syms},timeout=5);r.raise_for_status()
    for d in r.json():prices[d["symbol"][:-4].lower()]=float(d["price"])
   except Exception:pass
   try:
    r=S.get("https://fapi.binance.com/fapi/v1/ticker/price",params={"symbol":"HYPEUSDT"},timeout=5);r.raise_for_status()
    prices["hype"]=float(r.json()["price"])
   except Exception:pass
   with SPOT_LOCK:
    for coin,px in prices.items():
     _h=SPOT_HIST.setdefault(coin,[]);_h.append((now,px));del _h[:-900]
   with BAR_LOCK:
    for coin,px in prices.items():
     op=BAR_OPEN.get((ts,coin))
     if op:BARR=BAR.setdefault((ts,coin),[]);BARR.append([round(tau),round((px/op-1)*100,4)]);del BARR[:-160]
  except Exception as e:log(f"bar sampler err {e!r}")
  time.sleep(2)
TW_TOKS={};TW_SERIES={}
def tickwise_bar_sampler():
 # EXACT Tickwise bar (asar main.js getWindows + renderer): CLOB /books POST,
 # best bid=max bids, best ask=min asks, upMid=(upBid+upAsk)/2 (fallback bid
 # or ask), bar fill width=upMid*100, marker=modelP. the operator reads THIS bar.
 # Streamed every 250ms into STATUS -> SSE 50ms loop -> dashboard ms updates.
 while True:
  try:
   now=time.time();ts=int(now);ts-=ts%300
   toks={}
   for coin in COINS:
    pr=PRED.get(coin)
    if pr and pr.get("window")==ts and pr.get("toks"):toks[coin]=pr["toks"]
    elif (ts,coin) in TW_TOKS:toks[coin]=TW_TOKS[(ts,coin)]
    else:
     try:
      r=S.get("https://gamma-api.polymarket.com/events",params={"slug":f"{coin}-updown-5m-{ts}"},timeout=5).json()
      m=r[0]["markets"][0];tk=json.loads(m["clobTokenIds"]);outs=json.loads(m["outcomes"])
      toks[coin]=[tk[outs.index("Up")],tk[outs.index("Down")]];TW_TOKS[(ts,coin)]=toks[coin]
     except Exception:pass
   flat=[t for v in toks.values() for t in v]
   if flat:
    bs=S.post("https://clob.polymarket.com/books",json=[{"token_id":t} for t in flat],timeout=5).json()
    books={b.get("asset_id"):b for b in bs if isinstance(b,dict)}
    def best(b,side):
     arr=(b or {}).get(side) or []
     if not arr:return None
     px=[float(x["price"]) for x in arr];return max(px) if side=="bids" else min(px)
    bars={}
    for coin,(up_tok,dn_tok) in toks.items():
     ub,ua=best(books.get(up_tok),"bids"),best(books.get(up_tok),"asks")
     db,da=best(books.get(dn_tok),"bids"),best(books.get(dn_tok),"asks")
     up_mid=(ub+ua)/2 if ub is not None and ua is not None else (ub if ub is not None else ua)
     if up_mid is None:continue
     ser=TW_SERIES.setdefault((ts,coin),[]);ser.append([round(ts+300-now),round(up_mid,4)]);del ser[:-1400]  # full 5m trajectory for bar intuition
     signs=[1 if x[1]>=0.5 else -1 for x in ser]
     flips=sum(1 for i in range(1,len(signs)) if signs[i]!=signs[i-1])
     bars[coin]={"up_mid":round(up_mid,4),"up_bid":ub,"up_ask":ua,"down_bid":db,"down_ask":da,
      "fav":"Up" if up_mid>=0.5 else "Down","fav_pct":round(max(up_mid,1-up_mid)*100,1),
      "flips":flips,"samples":len(ser),"window":ts,"tau":round(ts+300-now,1),"ts_ms":int(time.time()*1000)}
    if bars:
     STATUS["tickwise_bars"]=bars;STATUS["updated_ms"]=int(time.time()*1000)
   for k in list(TW_TOKS):
    if k[0]<ts-300:del TW_TOKS[k]
   for k in list(TW_SERIES):
    if k[0]<ts-300:del TW_SERIES[k]
  except Exception as e:log(f"tickwise bar sampler err {e!r}")
  time.sleep(0.25)
def fresh_quant(coin,ts):
 # AUDIT Dec14 03:41: recompute quant p_norm + oscillators from fresh
 # Binance 1m klines (same math as run_window/stale-book PRED). Used to
 # re-judge a watcher ask-collapse birth: the PRED prob was judged before
 # the collapse, so banked move vs remaining sigma may already have flipped.
 try:
  _k1=klines(coin,"1m",60);_wk=[k for k in _k1 if k[0]>=ts*1000];_wopen=float(_wk[0][1]) if _wk else float(_k1[-1][1]);_last=float(_k1[-1][4])
  _closes=[float(k[4]) for k in _k1];_rets=[math.log(_closes[i]/_closes[i-1]) for i in range(1,len(_closes))]
  _sig1=statistics.pstdev(_rets)*100 if len(_rets)>2 else 0.02;_tau=max(1,ts+300-time.time());_sig=_sig1*math.sqrt(_tau/60)
  _mv=(_last/_wopen-1)*100;_z=_mv/_sig if _sig else 0
  return round(0.5*(1+math.erf(_z/math.sqrt(2))),3),oscillators(_k1,_wopen)
 except Exception as e:
  log(f"fresh_quant err {coin} {e!r}");return None,None
def _pcons_backfill(coin):
 # Nov28 engine backfilled spot hist from candles; the trader: Binance 1s closes
 # (900s) so TWAP60 ref exists immediately after restart, then bar_sampler
 # 2s spot appends keep it live. HYPE futures fallback via klines().
 try:
  ks=klines(coin,"1s",900)
  pts=[(k[0]/1000.0,float(k[4])) for k in ks if float(k[4])>0]
  if pts:
   with SPOT_LOCK:
    old=[x for x in SPOT_HIST.get(coin,[]) if x[0]>pts[-1][0]]
    SPOT_HIST[coin]=(pts+old)[-900:]
 except Exception as e:log(f"pcons backfill err {coin} {e!r}")
def nov28_pcons(coin,ts,t=None):
 """Nov28 Tickwise conservative prob (engine.py v2-2026-11-28 prob_set):
 P(TWAP60_end>=ref), Brownian last-60s average, conservative [lo,hi] over
 ref-definition (twap/spot) x vol-multiplier (1.0/1.3) x basis (1/2.5bp).
 pcons_up=lo, pcons_down=1-hi. Training/judgment input + dirt confirmation
 at the SAME >=0.80 bar (backtest predicate n19 ROI+95.6% halves agree);
 never loosens ask/tau/opp/osc gates. None until spot hist covers ref."""
 try:
  t=t or time.time();end=ts+300;tau=end-t
  _ck=(coin,ts);_hit=PCONS_CACHE.get(_ck)
  if _hit and t-_hit[0]<2:return _hit[1]
  with SPOT_LOCK:hist=list(SPOT_HIST.get(coin) or [])
  if (not hist or hist[0][0]>ts-55 or t-hist[-1][0]>15) and t-PCONS_BACKFILL.get(coin,0)>15:
   PCONS_BACKFILL[coin]=t;_pcons_backfill(coin)
   with SPOT_LOCK:hist=list(SPOT_HIST.get(coin) or [])
  if len(hist)<40:return None
  S_t=hist[-1][1]
  if t-hist[-1][0]>15:return None
  # sigma per sqrt-second: 10s-return realised vol, last 10m (Nov28 Spot.sigma short leg)
  h=[p for (tt,p) in hist if tt>=t-600]
  sg=None
  if len(h)>=60:
   step=max(1,len(h)//60)
   r=[math.log(h[i]/h[i-step]) for i in range(step,len(h),step)]
   if len(r)>=8:
    m=sum(r)/len(r);sg=math.sqrt(sum((x-m)**2 for x in r)/(len(r)-1)/(step*2.0))
  if not sg or sg<=0:sg=0.0002
  def _phi(x):return 0.5*(1+math.erf(x/math.sqrt(2)))
  def _p_up(ref_kind,mult,basis_bp):
   if ref_kind=="twap":
    w=[p for (tt,p) in hist if ts-60<=tt<=ts]
    if len(w)<20:return None
    ref=sum(w)/len(w)
   else:
    cand=[p for (tt,p) in hist if tt<=ts]
    if not cand:return None
    ref=cand[-1]
   s=sg*mult
   if tau>60:
    M=S_t;var=(s*S_t)**2*((tau-60)+20.0)
   else:
    known=[p for (tt,p) in hist if end-60<=tt<=t]
    elapsed=min(60.0,max(0.0,60.0-tau))
    A=(sum(known)/len(known))*elapsed/60.0 if known else 0.0
    M=A+(max(tau,0)/60.0)*S_t
    var=(s*S_t)**2*(max(tau,0)**3)/(3*3600.0)
   var+=(basis_bp*1e-4*S_t)**2
   return min(0.98,max(0.02,_phi((M-ref)/math.sqrt(var))))
  c=_p_up("twap",1.0,1.0)
  if c is None:return None
  allp=[c]
  for rk in ("twap","spot"):
   for mult in (1.0,1.3):
    for b in (1.0,2.5):
     p=_p_up(rk,mult,b)
     if p is not None:allp.append(p)
  lo,hi=min(allp),max(allp)
  out={"c":round(c,3),"lo":round(lo,3),"hi":round(hi,3),"pcons_up":round(lo,3),"pcons_down":round(1-hi,3),"tau":round(tau),"spot":S_t}
  PCONS_CACHE[_ck]=(t,out);return out
 except Exception as e:
  log(f"nov28_pcons err {coin} {e!r}");return None
def pcons_side(pc,side):
 if not pc:return None
 return pc.get("pcons_up") if side=="Up" else pc.get("pcons_down")

def dirt_monitor_1s():
 # the operator Dec16 15:21: monitor every second, looking costs no usage.
 # Local code only, NO LLM calls. 1s batch-book scan, both sides, all 7
 # coins; every dirt sighting (ask .05-.16) appended to
 # dirt_sightings.jsonl with tau/prob(PRED p_norm)/spread/opp and
 # acted flag (coin in TRADED/EXECUTED this window) so seen-vs-acted
 # is measurable. Entries still route through watcher gates only
 # (tau35-80 nov28_scan + opp/osc/fresh-prob/0.16 cap/judgment).
 # 429 -> 30s backoff, never stampede. Heartbeat dirt_monitor.json.
 scans=0;sightings=0;last_log=0
 while True:
  t0=time.time()
  try:
   ts=int(t0);ts-=ts%300;tau=ts+300-t0
   toks={}
   for coin in COINS:
    tk=TW_TOKS.get((ts,coin)) or (PRED.get(coin) or {}).get("toks")
    if tk:toks[coin]=tk
   flat=[t for tk in toks.values() for t in tk]
   books={}
   if flat:
    r=S.post("https://clob.polymarket.com/books",json=[{"token_id":t} for t in flat],timeout=3)
    if r.status_code==429:
     log("dirt_monitor 429 backoff 30s");time.sleep(30);continue
    books={b.get("asset_id"):b for b in r.json() if isinstance(b,dict)}
   scans+=1
   for coin,tk in toks.items():
    pr=PRED.get(coin) or {};pn=pr.get("p_norm") if pr.get("window")==ts else None
    for i,side in enumerate(("Up","Down")):
     b=books.get(tk[i]) or {};asks=sorted(float(x["price"]) for x in b.get("asks",[]));bids=[float(x["price"]) for x in b.get("bids",[])]
     if not asks or not (0.05<=asks[0]<=0.16):continue
     ob=books.get(tk[1-i]) or {};oa=sorted(float(x["price"]) for x in ob.get("asks",[]))
     prob=None if pn is None else round(pn if side=="Up" else 1-pn,3)
     _pcs=pcons_side(nov28_pcons(coin,ts),side);_gate_prob=max([x for x in (prob,_pcs) if x is not None],default=None);_spread=round(asks[0]-max(bids),3) if bids else None
     _blocker=("tau_outside_35-80" if not (35<=tau<=80) else "prob<0.80" if (_gate_prob is None or _gate_prob<0.80) else "opp>=0.92" if (oa and oa[0]>=0.92) else "spread>0.05" if (_spread is None or _spread>0.05) else "RIGHTEOUS_CANDIDATE")
     rec={"ts":round(t0,1),"window":ts,"tau":round(tau,1),"coin":coin,"side":side,"ask":asks[0],"spread":_spread,"opp":oa[0] if oa else None,"prob_pred":prob,"pcons_side":_pcs,"gate_prob":_gate_prob,"blocker":_blocker,"entry_window":35<=tau<=80,"nov28_mode":bool(nov28_mode_band(asks[0],_pcs,tau,spread=_spread,opp_ask=(oa[0] if oa else None))=="dirt"),"band":"dirt","acted":coin in TRADED.get(ts,set()) or coin in EXECUTED.get(ts,set())}
     sightings+=1
     with open(os.path.join(HERE,"dirt_sightings.jsonl"),"a") as f:f.write(json.dumps(rec)+"\n")
     if t0-last_log>=10:log(f"dirt_monitor sighting {coin} {side} ask={asks[0]} prob={prob} opp={rec['opp']} tau={tau:.0f} acted={rec['acted']}");last_log=t0
   with open(os.path.join(HERE,"dirt_monitor.json"),"w") as f:json.dump({"ts":t0,"scans":scans,"sightings":sightings,"coins":len(toks),"tau":round(tau,1),"nov28_mode":bool(CFG.get("nov28_mode_enabled",True)),"band_stats":(STATUS.get("paper_stats") or {}).get("band_stats",{}),"nov28_band_stats":(STATUS.get("paper_stats") or {}).get("nov28_band_stats",{})},f)
  except Exception as e:
   log(f"dirt_monitor err {e!r}");time.sleep(2)
  time.sleep(max(0.05,1.0-(time.time()-t0)))
def watcher():
 # lightning stale-ask watcher: every 2s compare last LLM prob vs fresh ask
 while True:
  try:
   time.sleep(1);load_cfg()  # Dec16 missed-dirt: batch prefetch below cuts pass ~5s->~1.5s, poll 1s
   if CFG.get("kill"):continue
   now=time.time();ts=int(now);ts-=ts%300;tau=ts+300-now
   if tau<12:continue  # late bar-lean firing till last seconds; <12s too late to fill safely
   _books={}
   try:  # Dec16 missed-dirt audit: sequential per-coin book GETs measured 2.5-2.9s/pass on PC vs 0.35-0.39s batch /books; dirt ask could appear+vanish between ~5s watcher looks. Batch-prefetch all PRED books once/pass, per-coin GET only as fallback. Same gates/thresholds, fresher inputs only.
    _toks=[t for _pr in PRED.values() if _pr.get("window")==ts for t in (_pr.get("toks") or [])]
    if _toks:
     _bs=S.post("https://clob.polymarket.com/books",json=[{"token_id":t} for t in _toks],timeout=3).json()
     _books={b.get("asset_id"):b for b in _bs if isinstance(b,dict)}
   except Exception:_books={}
   for coin,pr in sorted(PRED.items(),key=lambda kv:-max([abs(v-0.5) for v in (kv[1].get("p_norm"),kv[1].get("p_up")) if v is not None] or [0])):  # AUDIT Dec16 09:41 dirt-prob coins first: hung low-prob coin must not delay dirt sniper
    try:
     _pred_age=time.time()-pr.get("ts",0)
     if pr["window"]!=ts or _pred_age>75 or coin in TRADED.get(ts,set()) or coin in EXECUTED.get(ts,set()):continue  # 75s: longshot births between marks (age>35 longshot-only below)
     p=pr["p_up"];side="Up" if p>=0.5 else "Down";prob=p if side=="Up" else 1-p
     _qn=pr.get("p_norm")
     if _qn is not None and max(_qn,1-_qn)>=float(CFG.get("dirt_prob_min",0.80)):
      side="Up" if _qn>=0.5 else "Down";prob=_qn if side=="Up" else 1-_qn  # V8 dirt sniper uses quant prob, not LLM
     tok=pr["toks"][0 if side=="Up" else 1]
     b=_books.get(tok) or S.get("https://clob.polymarket.com/book",params={"token_id":tok},timeout=2).json()
     levels=sorted((float(x["price"]),float(x["size"])) for x in b.get("asks",[]))
     ask=levels[0][0] if levels else None
     _pred_opp=(pr.get("asks") or [None,None])[1 if side=="Up" else 0]
     _o=(pr.get("osc") or {}).get("score_up");_os=None if _o is None else (_o if side=="Up" else -_o)
     _nov28_scan=False
     # Nov28 Tickwise port (the operator Dec16, backtest n19 ROI+95.6% halves +101/+90
     # for ask .05-.16 tau35-80 prob>=.80 spread<=.05; tau<35 collapses):
     # continuous dirt scanner between marks. Watcher prob is PRED-age stale;
     # if a dirt ask exists on either side tau35-80 but stale prob<.80 (or
     # dirt side is opposite PRED side), re-judge with FRESH quant prob+osc
     # (throttled 10s/coin) and only proceed if fresh prob>=.80, osc>=0,
     # spread<=.05 -- then ALL existing gates (opp/VWAP/lean/judgment/paper
     # choke) still apply. Tagged nov28_scan. No gate loosened, dirt-only.
     _prob_side_dirt=(prob>=float(CFG.get("dirt_prob_min",0.80)) and ask is not None and float(CFG.get("dirt_ask_min",0.05))<=ask<=float(CFG.get("dirt_ask_max",0.16)))  # Dec16 freq: prob_side_dirt no longer skips NOV28 scan (stale prob dirt died on osc/opp with no fresh re-judge; opposite-side dirt also missed)
     if 35<=tau<=80:
      # Dec16 dead-end fixes: scanner previously (a) never ran when stale prob>=.80
      # but dirt sat on the OPPOSITE side (spot flipped since PRED), (b) broke after
      # the first dirt side even if it failed fresh-prob, never checking side two.
      _now=time.time()
      _righteous_sighting=any((lambda _a,_b: bool(_a and _b and float(CFG.get("dirt_ask_min",0.05))<=_a[0]<=float(CFG.get("dirt_ask_max",0.16)) and _a[0]-max(_b)<=0.05))(sorted(float(x["price"]) for x in (_books.get(pr["toks"][_i]) or {}).get("asks",[])),[float(x["price"]) for x in (_books.get(pr["toks"][_i]) or {}).get("bids",[])]) for _i in (0,1))
      if _now-NOV28_LAST.get(coin,0)>=(2 if _righteous_sighting else 10):  # Dec16 freq: 10s/coin throttle -> 2s for righteous dirt sightings (tau35-80 window is 45s; 10s burned it)
       for _si,_sside in enumerate(("Up","Down")):
        _sb=_books.get(pr["toks"][_si]) or {}
        _sasks=sorted(float(x["price"]) for x in _sb.get("asks",[]));_sbids=[float(x["price"]) for x in _sb.get("bids",[])]
        if not _sasks or not _sbids:continue
        _sask=_sasks[0];_spread=_sask-max(_sbids)
        if not (float(CFG.get("dirt_ask_min",0.05))<=_sask<=float(CFG.get("dirt_ask_max",0.16)) and _spread<=0.05):continue
        NOV28_LAST[coin]=_now
        _fpn,_fosc=fresh_quant(coin,ts);_fprob=None if _fpn is None else (_fpn if _sside=="Up" else round(1-_fpn,3))
        _pc=nov28_pcons(coin,ts);_pcs=pcons_side(_pc,_sside)
        _fo=(_fosc or {}).get("score_up");_fos=None if _fo is None else (_fo if _sside=="Up" else -_fo)
        _confirm=max([x for x in (_fprob,_pcs) if x is not None],default=None)
        log(f"watcher NOV28-SCAN check {coin} {_sside} stale_prob={prob:.3f} fresh_prob={_fprob} pcons_side={_pcs} ask={_sask} spread={_spread:.3f} osc={_fos} tau={tau:.0f}")
        if _fprob is not None and _fprob>=0.50 and _confirm is not None and _confirm>=float(CFG.get("dirt_prob_min",0.80)) and _fos is not None and _fos>=-0.10 and (_fos>=0 or (_pcs is not None and _pcs>=0.80)) and _confirm-_sask>=0.03:  # Dec16 rescue fresh>=.50 veto settled n14 W1/L13
         _ob2=_books.get(pr["toks"][1-_si]) or {};_oa2=sorted(float(x["price"]) for x in _ob2.get("asks",[]))
         side=_sside;prob=_confirm;ask=_sask;tok=pr["toks"][_si];_pred_opp=_oa2[0] if _oa2 else _pred_opp;_os=_fos;_nov28_scan=True
         if _fosc:pr["osc"]=_fosc  # AUDIT Dec16 17:41 NOV28-SCAN fresh-osc parity: rescue set _os=_fos but fresh-opp (1987) + VWAP (2066) recompute _os from stale PRED osc, killing flip rescues on stale osc<0; collapse/stale-move branches already store pr["osc"]=_fosc
         if _fpn is not None:pr["p_norm"]=_fpn  # fresh quant side/prob for next watcher pass, not stale PRED
         b=_sb;levels=sorted((float(x["price"]),float(x["size"])) for x in b.get("asks",[]))
         log(f"watcher NOV28-SCAN RESCUE {coin} {side} confirm_prob={prob:.3f} fresh_prob={_fprob} pcons_side={_pcs} ask={ask} opp={_pred_opp} tau={tau:.0f} -> gates/VWAP/lean/judgment/paper_fill")
         break
     _ls_watch=longshot_ok(prob,ask,_pred_opp,coin=coin,osc_score=_os) or (75<=tau<=135 and bar_div_ok(prob,ask,_pred_opp,osc_score=_os,bar_vel=bar_vel_60(ts,coin,side))) or (float(CFG.get("dirt_tau_min",35))<=tau<=float(CFG.get("dirt_tau_max",90)) and (dirt_ok(prob,ask,_pred_opp,osc_score=_os) or nov28_ok(prob,ask,_pred_opp,osc_score=_os)))
     _dirt_tier=(prob>=float(CFG.get("dirt_prob_min",0.80)) and ask is not None and float(CFG.get("dirt_ask_min",0.05))<=ask<=float(CFG.get("dirt_ask_max",0.16)) and _os is not None and _os>=0 and float(CFG.get("dirt_tau_min",35))<=tau<=float(CFG.get("dirt_tau_max",90)))
      # the operator Dec16 20:28 ALL-EDGES: judge mid/fav on BOTH sides every pass,
     # not only PRED side behind prob>=.90/pcons>=.90 pre-filter. Predicate
     # pass on opposite side flips candidate to that side for judging.
     _tier_side=None
     if 35<=tau<=80:
      _pc_all=nov28_pcons(coin,ts)
      for _si2,_ss2 in enumerate(("Up","Down")):
       _bk=_books.get(pr["toks"][_si2]) or {};_aks=sorted(float(x["price"]) for x in _bk.get("asks",[]));_bds=[float(x["price"]) for x in _bk.get("bids",[])]
       if not _aks or not _bds:continue
       _a2=_aks[0];_sp2=_a2-max(_bds);_pcs2=pcons_side(_pc_all,_ss2)
       _nb2=nov28_mode_band(_a2,_pcs2,tau,spread=_sp2,fee_rate=pr.get("fee_rate"))
       if _nb2 in ("mid","fav"):_tier_side=(_ss2,_a2,_pcs2,_nb2);break
      if _tier_side and _tier_side[0]!=side:
       _ob3=_books.get(pr["toks"][0 if side=="Up" else 1]) or {};_oa3=sorted(float(x["price"]) for x in _ob3.get("asks",[]))
       side,ask,_pcs_flip,_nb_flip=_tier_side;tok=pr["toks"][0 if side=="Up" else 1];prob=_pcs_flip or prob;_pred_opp=_oa3[0] if _oa3 else _pred_opp
       b=_books.get(tok) or {};levels=sorted((float(x["price"]),float(x["size"])) for x in b.get("asks",[]))  # AUDIT Dec16 20:41 ALL-EDGES flip book parity: flip changed side/tok/ask but b/levels stayed PRED-side, so VWAP/spread/judge0/final judge priced the flipped candidate at the opposite token (fav flip ask.70 judged at ~.31 gap-band PASS; mid flip judged at opp VWAP) - opposite-side mid/fav, the point of all-edges, died/misjudged. NOV28-SCAN rescue already reloads b/levels.
       _o=(pr.get("osc") or {}).get("score_up");_os=None if _o is None else (_o if side=="Up" else -_o)
       log(f"watcher ALL-EDGES {_nb_flip} flip {coin} {side} ask={ask} pcons={_pcs_flip} opp={_pred_opp} osc={_os} tau={tau:.0f} -> judge")
     _fav_read=bool(ask is not None and 0.60<=ask<=0.92 and prob>=0.85 and prob-ask>=0.08 and (35<=tau<=80 or 110<=tau<=240))
     _tier_possible=bool(_tier_side or _fav_read or (ask is not None and 0.35<=ask<=0.92 and 35<=tau<=80 and prob>=0.80 and (pcons_side(nov28_pcons(coin,ts),side) or 0)>=0.85))
     _auto_possible=bool(prob>=0.80 and ask is not None and 0.05<=ask<=0.16 and 35<=tau<=90 and _os is not None and _os>=-0.10 and (_pred_opp is None or _pred_opp<0.96) and (pcons_side(nov28_pcons(coin,ts),side) or 0)>=0.80)  # Dec16 freq: autonomy candidate reaches judge0 even when osc<0/opp>=.92 kills dirt_ok/nov28_ok; judge enforces score>=7+TEST-SMALL marginal
     if longshot_only() and not _ls_watch and not _dirt_tier and not _tier_possible and not _auto_possible:
      if prob>=0.80 or (ask is not None and 0.05<=ask<=0.16):_watch_log(ts,coin,"SILENT-CONTINUE ls/dirt/tier/auto all false",f"{side} prob={prob:.3f} ask={ask} osc={_os} opp={_pred_opp} tau={tau:.0f}")
      continue  # the operator: watcher regular bets nixed too; dirt tier gets fresh-opp re-judge below (stale pred opp must not silently kill it)
     if ask is None or ask<0.05 or ask>0.92 or (prob<0.55 and not _ls_watch and not _tier_possible and not _auto_possible) or (_pred_age>35 and not _ls_watch and not _dirt_tier and not _tier_possible and not _auto_possible):
      if prob>=0.80:_watch_log(ts,coin,"SILENT-CONTINUE ask/prob/pred_age",f"{side} prob={prob:.3f} ask={ask} pred_age={_pred_age:.0f} tau={tau:.0f}")
      continue  # watcher longshot path: prob>=.50 cheap .15-.40 edge>=.15, incl. stale-prob age 35-75s longshot-only
     if _ls_watch or _dirt_tier or _tier_possible or _auto_possible:  # fresh opposite ask: never fight a bar that has since gone >=85% opposite; AUDIT Dec16 fresh-opp: initial _ls_watch judged on PRED opp (up to 75s old) and dirt candidates blocked only by stale opp died silent before fresh opp was ever fetched -- same gates/thresholds, fresh input only
      try:
       _ob=_books.get(pr["toks"][1 if side=="Up" else 0]) or S.get("https://clob.polymarket.com/book",params={"token_id":pr["toks"][1 if side=="Up" else 0]},timeout=2).json()
       _oa=sorted(float(x["price"]) for x in _ob.get("asks",[]));_pred_opp=_oa[0] if _oa else _pred_opp
       _o=(pr.get("osc") or {}).get("score_up");_os=None if _o is None else (_o if side=="Up" else -_o)
       _was=_ls_watch;_stale_opp=(pr.get("asks") or [None,None])[1 if side=="Up" else 0]
       _ls_watch=longshot_ok(prob,ask,_pred_opp,coin=coin,osc_score=_os) or (75<=tau<=135 and bar_div_ok(prob,ask,_pred_opp,osc_score=_os,bar_vel=bar_vel_60(ts,coin,side))) or (float(CFG.get("dirt_tau_min",35))<=tau<=float(CFG.get("dirt_tau_max",90)) and (dirt_ok(prob,ask,_pred_opp,osc_score=_os) or nov28_ok(prob,ask,_pred_opp,osc_score=_os)))
       if _ls_watch and not _was:log(f"watcher FRESH-OPP RESCUE {coin} {side} prob={prob:.3f} ask={ask} stale_opp={_stale_opp} fresh_opp={_pred_opp} tau={tau:.0f}")
      except Exception:pass
     if ask<=0.15 and prob<0.65:continue  # market-bar disagreement: opp bar >=85% vs weak prob (see main guard)
     # Stale-move guard (same as main requote + paper): if the ask moved >5c
     # since the prob was judged, the market repriced and the prob is stale --
     # a collapsed ask is adverse selection, not edge (DOGE 03:00 pred ask 0.60
     # -> watcher 0.49 lost $1; HYPE 03:30 pred 0.66 -> watcher 0.52, filled
     # 0.70, lost $1). Skip; coin re-evals next mark with a fresh prob.
     pred_ask=(pr.get("asks") or [None,None])[0 if side=="Up" else 1]
     # LONGSHOT BIRTH exemption (the operator Dec13 05:33, engineer more fills): ask
     # collapsing INTO the .15-.40 zone with prob>=.50/edge>=.15/opp<.85 is
     # exactly the stale-ask longshot Tickwise harvested ~9/day; the stale
     # guard was skipping every birth (05:26 xrp .55->.35, eth .58->.35,
     # doge .60->.35, hype .56->.25 all skipped). Depth-VWAP, fresh-opp,
     # really-leaning (never >=85% opposite) and lean-flip guards below
     # still apply. Collapses NOT into longshot zone still skip (DOGE/HYPE).
     _birth_window=(75<=tau<=135) or (float(CFG.get("dirt_tau_min",35))<=tau<=float(CFG.get("dirt_tau_max",90)) and prob>=float(CFG.get("dirt_prob_min",0.80)))
     if _ls_watch and _birth_window and pred_ask is not None and ask<pred_ask and abs(ask-pred_ask)>0.05:
      # AUDIT Dec14 03:41 COLLAPSE STALE-PROB: all 3 current-regime dirt fills
      # were ask collapses bought on pre-collapse prob (SOL pred ask 0.59->0.11
      # in 5s prob .835 bar 86% opposite, SOL 0.86->0.13, XRP LLM .97/p_norm .5
      # ask 0.54->0.12; 0W/3L -$8.50). A >5c collapse is the market repricing
      # spot against the PRED; dirt sniper is quant p_norm>=0.80, so re-judge
      # fresh quant before firing. Fail closed if fresh prob cannot be read.
      # True dirt births (spot still banked our way) pass with prob capped at
      # fresh quant; osc refreshed too. No gate loosened.
      _fpn,_fosc=fresh_quant(coin,ts);_fprob=None if _fpn is None else (_fpn if side=="Up" else round(1-_fpn,3))
      _pcs=pcons_side(nov28_pcons(coin,ts),side);_confirm=max([x for x in (_fprob,_pcs) if x is not None],default=None)
      if _fprob is None or _fprob<0.50 or _confirm is None or _confirm<float(CFG.get("dirt_prob_min",0.80)):  # fresh collapse veto regardless pcons
       if (ts,coin) not in WATCH_SKIP:
        WATCH_SKIP.add((ts,coin));log(f"watcher COLLAPSE-STALE-PROB skip {coin} {side} stale_prob={prob:.3f} fresh_p_norm={_fpn} fresh_prob={_fprob} pcons_side={_pcs} pred_ask={pred_ask} ask={ask} tau={tau:.0f}")
       continue
      log(f"watcher LONGSHOT BIRTH {coin} {side} prob={prob:.3f} fresh_prob={_fprob} pcons_side={_pcs} pred_ask={pred_ask} ask={ask} opp_ask={_pred_opp} edge={prob-ask:.3f} pred_age={_pred_age:.0f}s tau={tau:.0f}")
      prob=min(prob,_confirm) if not _nov28_scan else prob;pr["p_norm"]=_fpn
      if _fosc:pr["osc"]=_fosc
     elif pred_ask is not None and abs(ask-pred_ask)>0.05 and not _tier_possible and not _auto_possible:  # Dec16 freq: mid/fav tier + autonomy exempt stale-move (fresh judge0 + paper requote exact NOV28 predicate re-prove it; stale skip was silent tier kill)
      # AUDIT Dec14 07:41 STALE-MOVE BIRTH RESCUE: stale-move vetoed dirt-tier
      # candidates with NO fresh re-judge whenever _ls_watch failed on stale
      # opp/osc/shrink inputs (182 skips; dirt prob>=.80 ask<=.16 e.g. eth
      # .900 .89->.06 tau~109, bnb .849 .90->.15, xrp .970 .98->.10) -- true
      # births died unproven, costing fills vs 8.5/day, while collapse branch
      # proved fresh quant separates stale prob (.11/.15) from true births.
      # Inside the SAME birth window as collapse branch, dirt tier now gets
      # fresh_quant + fresh opp/osc re-judge: fresh>=.80 and _ls_watch on
      # fresh inputs falls through to VWAP/lean/judgment/paper_fill choke;
      # anything else skips logged with fresh_prob+tau. No tau/gate loosened.
      _rescued=False
      if _birth_window and float(CFG.get("dirt_ask_min",0.05))<=ask<=float(CFG.get("dirt_ask_max",0.16)) and prob>=float(CFG.get("dirt_prob_min",0.80)):
       _fpn,_fosc=fresh_quant(coin,ts);_fprob=None if _fpn is None else (_fpn if side=="Up" else round(1-_fpn,3))
       if _fprob is not None and _fprob>=float(CFG.get("dirt_prob_min",0.80)):
        try:
         _ob=_books.get(pr["toks"][1 if side=="Up" else 0]) or S.get("https://clob.polymarket.com/book",params={"token_id":pr["toks"][1 if side=="Up" else 0]},timeout=2).json()
         _oa=sorted(float(x["price"]) for x in _ob.get("asks",[]));_pred_opp=_oa[0] if _oa else _pred_opp
        except Exception:pass
        _fo=(_fosc or {}).get("score_up");_fos=None if _fo is None else (_fo if side=="Up" else -_fo)
        _cprob=min(prob,_fprob)
        _ls_watch=longshot_ok(_cprob,ask,_pred_opp,coin=coin,osc_score=_fos) or dirt_ok(_cprob,ask,_pred_opp,osc_score=_fos) or nov28_ok(_cprob,ask,_pred_opp,osc_score=_fos) or bool(_fos is not None and _fos>=-0.10 and (_pred_opp is None or _pred_opp<0.96) and (pcons_side(nov28_pcons(coin,ts),side) or 0)>=0.80)  # Dec16 freq autonomy stale-move rescue
        if _ls_watch:
         log(f"watcher STALE-MOVE BIRTH-RESCUE {coin} {side} prob={prob:.3f} fresh_prob={_fprob:.3f} pred_ask={pred_ask} ask={ask} opp_ask={_pred_opp} tau={tau:.0f}")
         prob=_cprob;pr["p_norm"]=_fpn
         if _fosc:pr["osc"]=_fosc
         _rescued=True
       if not _rescued and (ts,coin) not in WATCH_SKIP:
        WATCH_SKIP.add((ts,coin));log(f"watcher stale-move skip {coin} {side} prob={prob:.3f} fresh_prob={_fprob} pred_ask={pred_ask} ask={ask} tau={tau:.0f}")
      if not _rescued:
       if (ts,coin) not in WATCH_SKIP:
        WATCH_SKIP.add((ts,coin));log(f"watcher stale-move skip {coin} {side} prob={prob:.3f} pred_ask={pred_ask} ask={ask} tau={tau:.0f}")
       continue
     # Executable ask: VWAP walking depth for $1, not the lowest tick (a tiny
     # stale level made fake edge and defeated the early defer). Edge/defer/
     # limit below all judge the price we can actually get.
     _cost=0.0;_sh=0.0
     for _px,_sz in levels:
      if _cost>=1.0:break
      _take=min(_sz,(1.0-_cost)/_px);_sh+=_take;_cost+=_take*_px
     vwap=_cost/_sh if _sh else None
     _o=(pr.get("osc") or {}).get("score_up");_os=None if _o is None else (_o if side=="Up" else -_o)
     _ls_watch=(longshot_ok(prob,round(vwap,4),_pred_opp,coin=coin,osc_score=_os) or (75<=tau<=135 and bar_div_ok(prob,round(vwap,4),_pred_opp,osc_score=_os,bar_vel=bar_vel_60(ts,coin,side))) or (float(CFG.get("dirt_tau_min",35))<=tau<=float(CFG.get("dirt_tau_max",90)) and (dirt_ok(prob,round(vwap,4),_pred_opp,osc_score=_os) or nov28_ok(prob,round(vwap,4),_pred_opp,osc_score=_os)))) if vwap else False
     _bp0=bar_path_summary(ts,coin);_pc0=nov28_pcons(coin,ts);_pcs0=pcons_side(_pc0,side)
     _bids_w=[float(x["price"]) for x in b.get("bids",[])];_spread_w=round(ask-max(_bids_w),3) if (ask is not None and _bids_w) else None
     _judge0=judge_candidate(coin,side,prob,round(vwap,4) if vwap else ask,_pred_opp,tau=tau,osc_score=_os,bar_path=_bp0,pred_age=_pred_age,bar_vel=bar_vel_60(ts,coin,side),shape_hold=(((pr.get("bar_intuition") or {}).get("shape_stats") or {}).get((_bp0 or {}).get("shape"),{}) or {}).get("fav_held_shrunk"),pcons=_pcs0,spread=_spread_w,fee_rate=pr.get("fee_rate"))  # AUDIT Dec16 19:41 watcher pre-judge shape_hold parity
     _auto_watch=bool(_judge0.get("seven_judgment"));_tier_watch=_judge0.get("tier");_lean_flip_test_small=False
     if _tier_possible:_watch_log(ts,coin,"JUDGE-ALL-EDGES",f"{side} band={_judge0.get('band')} tier={_tier_watch} verdict={_judge0.get('verdict')} score={_judge0.get('score')} prob={prob:.3f} ask={ask} pcons_side={_pcs0} osc={_os} tau={tau:.0f} inv={_judge0.get('invalidation')}")
     # late bar-lean flip kills stale prob, EXCEPT autonomy/pcons rescue
     # (judge seven_judgment: score>=7 prob/pcons>=.80 opp<.96 osc>=-0.10)
     # survives TEST-SMALL (Dec16 freq). AUDIT Dec16 22:29 ALL-EDGES parity:
     # judged seven_mid/fav TAKE (fresh pcons predicate .90/.97, osc>=0, bar
     # shape, score>=7) was NOT rescued - SOL Down mid TAKE score19 pcons.98
     # ask.40 died lean-flip 21:09+22:29, no paper_fill/no-fill, while dirt
     # autonomy survived. Tier prob is fresh pcons, not stale knight prob;
     # paper_fill requote re-proves fresh pcons/edge/spread/trap bans.
     # Rescue TEST-SMALL half-size only, verdict TAKE/TEST-SMALL required.
     if tau<=60:
      _lean=bar_summary(ts,coin).get("last_lean_pct")
      if _lean is not None and abs(_lean)>=0.02 and (_lean>=0)!=(side=="Up"):
       if (_auto_watch or _tier_watch) and prob>=0.80 and (_pcs0 or 0)>=(0.90 if _tier_watch else 0.80) and _judge0.get("verdict") in ("TAKE","TEST-SMALL"):
        _lean_flip_test_small=True;log(f"watcher lean-flip TIER/AUTONOMY-SURVIVE test-small {coin} {side} tier={_tier_watch} verdict={_judge0.get('verdict')} prob={prob:.3f} pcons_side={_pcs0} lean={_lean}% tau={tau:.0f} -> paper_fill requote")
       else:
        if (ts,coin) not in WATCH_SKIP:
         WATCH_SKIP.add((ts,coin));log(f"watcher lean-flip skip PAPER no-fill reason=lean_flip {coin} {side} verdict={_judge0.get('verdict')} tier={_tier_watch} prob={prob:.3f} pcons_side={_pcs0} ask={ask} lean={_lean}% tau={tau:.0f}")
        continue
     if longshot_only() and not _ls_watch and not _auto_watch and not _tier_watch:
      _watch_log(ts,coin,"SILENT-CONTINUE vwap ls/auto/tier all false",f"{side} prob={prob:.3f} ask={ask} vwap={vwap} osc={_os} opp={_pred_opp} pcons_side={_pcs0} judge_score={_judge0.get('score')} tau={tau:.0f}")
      continue  # executable VWAP must stay longshot / autonomy / NOV28 tier
     if _auto_watch:_ls_watch=True
     _wneed=(float(CFG.get("longshot_edge_min",0.15)) if _ls_watch else (0.025 if tau<=45 else 0.04)+CFG.get("coin_edge",{}).get(coin,0))
     _wfee=fee_rate_for(coin,{"_fee_rate":pr.get("fee_rate")})*vwap*(1-vwap) if vwap else 0
     if vwap is None or _cost<0.99 or (prob-vwap-_wfee<_wneed and not _tier_watch):
      if (ts,coin) not in WATCH_SKIP and ask is not None and prob-ask>=0.06:
       WATCH_SKIP.add((ts,coin));log(f"watcher phantom-ask skip {coin} {side} prob={prob:.3f} best_ask={ask} vwap={None if vwap is None else round(vwap,3)} depth_cost={_cost:.2f}")
      continue
     ask=round(vwap,4)
     # REALLY-LEANING gate (same as main): watcher was the path that filled
     # DOGE Down vs an 86% opposite bar. Tickwise bar is fresh (250ms sampler).
     _tw=(STATUS.get("tickwise_bars") or {}).get(coin)
     if _tw and _tw.get("window")!=ts:_tw=None
     _opp=_pred_opp  # AUDIT Dec16 fresh-opp: lean/dirt exemption judged on fresh opp fetched above, not stale PRED opp (fallback inside fetch keeps pred opp on error)
     _lean_ok,_fav=really_leaning(side,ask,_opp,_tw)
     if dirt_ok(prob,ask,_opp,osc_score=_os) and (_fav is None or _fav>15):_lean_ok=True
     if (_auto_watch or _tier_watch) and _judge0.get("bar_action")!="veto" and (_fav is None or _fav>15 or ask>=0.35):_lean_ok=True  # Dec17 bar-honor: no blanket lean override on trap bar
     if not _lean_ok:
      if (ts,coin) not in WATCH_SKIP:
       WATCH_SKIP.add((ts,coin));log(f"watcher NOT-REALLY-LEANING skip {coin} {side} prob={prob:.3f} ask={ask} bar_fav_ours={_fav}% tau={tau:.0f}")
      continue
     if tau>170 and ask>0.50 and prob-ask<0.15 and _tier_watch!="seven_fav_early":continue  # early defer: same rule as main, coin re-evals later
     wal=wallet()
     bankroll=paper_state(wal)["equity"] if CFG.get("paper") else wal
     stake=max(1.0,round(bankroll*CFG.get("stake_pct",0.05),2))
     if window_spent(ts,stake)+max(1.0,round(stake*0.5,2))>max(stake,bankroll*CFG.get("max_window_stake_pct",0.35))+0.01:_watch_log(ts,coin,"SILENT-CONTINUE window stake cap",f"{side} prob={prob:.3f} ask={ask} tau={tau:.0f} spent={window_spent(ts,stake)}");continue  # AUDIT Dec16 16:41 min possible stake 0.5x; exact check after judge below
     if side_counts(ts).get(side,0)>=CFG.get("max_same_side",3):log(f"watcher same-side cap skip {coin} {side} counts={side_counts(ts)}");continue
     _paths=[]
     if longshot_ok(prob,ask,_pred_opp,coin=coin,osc_score=_os):_paths.append("longshot")
     if 75<=tau<=135 and bar_div_ok(prob,ask,_pred_opp,osc_score=_os,bar_vel=bar_vel_60(ts,coin,side)):_paths.append("bar_div")
     if float(CFG.get("dirt_tau_min",35))<=tau<=float(CFG.get("dirt_tau_max",90)) and dirt_ok(prob,ask,_pred_opp,osc_score=_os):_paths.append("dirt")
     if float(CFG.get("dirt_tau_min",35))<=tau<=float(CFG.get("dirt_tau_max",90)) and nov28_ok(prob,ask,_pred_opp,osc_score=_os):_paths.append("nov28")
     if _nov28_scan:_paths.append("nov28_scan")
     if _judge0.get("seven_judgment"):_paths.append("seven_judgment")
     if _tier_watch:_paths.append(_tier_watch)
     _edge_path="+".join(_paths) or "watcher"
     _bp=bar_path_summary(ts,coin);_shape=(_bp or {}).get("shape")
     _sh=(((pr.get("bar_intuition") or {}).get("shape_stats") or {}).get(_shape,{}) or {}).get("fav_held_shrunk")
     _pc=nov28_pcons(coin,ts);_pcs=pcons_side(_pc,side)
     _judge=judge_candidate(coin,side,prob,ask,_pred_opp,tau=tau,osc_score=_os,bar_path=_bp,pred_age=_pred_age,bar_vel=bar_vel_60(ts,coin,side),shape_hold=_sh,pcons=_pcs,spread=_spread_w,fee_rate=pr.get("fee_rate"))
     if CFG.get("judgment_enabled",True) and _judge["verdict"]=="PASS":
      if (ts,coin) not in WATCH_SKIP:
       WATCH_SKIP.add((ts,coin));log(f"watcher JUDGMENT PASS {coin} {side} score={_judge['score']} prob={prob:.3f} ask={ask} tau={tau:.0f} inv={_judge['invalidation']}")
      continue
     limit=round(min(0.59 if _judge.get("tier")=="seven_mid" else 0.92 if _judge.get("tier") in ("seven_fav","seven_fav_early") else float(CFG.get("dirt_ask_max",0.16)) if _ls_watch else 0.92,ask+(0.01 if _judge.get("tier") in ("seven_fav","seven_fav_early") else 0.02 if _judge.get("tier")=="seven_mid" else 0.03)),2)  # AUDIT Dec14 dirt cap; NOV28 tier caps/pads
     intent=dict(token=tok,shares=round(stake/limit,2),limit=limit,rate=fee_rate_for(coin,{"_fee_rate":pr.get("fee_rate")}),tick=0.01,neg_risk=False,cid=pr["cid"],p_side=prob,edge=round(prob-ask,4),cash=wal,equity=wal,stake_frac=stake/max(wal,1),max_min_frac=1.0,end=ts+300,tau=tau,signal_ts=time.time())
     meta={"_coin":coin,"_side":side,"_ask":ask,"_prob":prob,"_longshot":_ls_watch,"limit":limit,"shares":intent["shares"],"token":tok,"_stake":stake,"_fee_rate":pr.get("fee_rate"),"_fee_exponent":pr.get("fee_exponent"),"_badge":bet_badge(bool(CFG.get("paper")),_ls_watch),"_edge_path":_edge_path,"_osc":_os,"_tau":round(tau),"_pred_age":round(_pred_age),"_bar_fav_ours":_fav,"_judgment_score":_judge["score"],"_judgment_verdict":_judge["verdict"],"_confluences":_judge["confluences"],"_invalidation":_judge["invalidation"],"_alignment":_judge["alignment"],"_pcons":_pc,"_pcons_side":_pcs,"_edge_tags":_judge.get("edge_tags"),"_seven_judgment":bool(_judge.get("seven_judgment")),"_tier":_judge.get("tier"),"_nov28_mode":bool(_judge.get("nov28_mode")),"_band":_judge.get("band"),"_opp":_pred_opp,"_spread":_spread_w,"_lean_flip_test_small":_lean_flip_test_small,"_bar_test_small":_judge.get("bar_action")=="test_small","_stake_mult":(0.5 if (_lean_flip_test_small or _judge.get("bar_action")=="test_small") else nov28_stake_mult("mid") if _judge.get("tier")=="seven_mid" else nov28_stake_mult("fav") if _judge.get("tier")=="seven_fav" else 0.5 if _judge["verdict"]=="TEST-SMALL" else 1.0)}
     if _ls_watch:log(f"watcher LONGSHOT ENGINEERED {coin} {side} path={_edge_path} judge={_judge['verdict']} score={_judge['score']} align={_judge['alignment']} prob={prob:.3f} vwap_ask={ask} opp_ask={_pred_opp} edge={prob-ask:.3f} osc={_os} pred_age={_pred_age:.0f}s bar_fav_ours={_fav}% tau={tau:.0f}")
     if not CFG.get("paper") and ask<=float(CFG.get("dirt_ask_max",0.16)) and prob>=float(CFG.get("dirt_prob_min",0.80)):  # AUDIT Dec14 06:41 live watcher dirt fresh-quant parity (live bypasses paper_fill choke point)
      _fpn,_fosc=fresh_quant(coin,ts);_fprob=None if _fpn is None else (_fpn if side=="Up" else round(1-_fpn,3))
      _lpcs=pcons_side(nov28_pcons(coin,ts),side)  # AUDIT Dec16 15:41 live watcher pcons parity: paper_fill + live main confirm dirt on fresh p_norm>=.80 OR Nov28 pcons>=.80, live watcher only checked p_norm - paper-proven pcons dirt fills would die live, watcher is the main dirt path
      _lconfirm=max([x for x in (_fprob,_lpcs) if x is not None],default=None)
      if _lconfirm is None or _lconfirm<float(CFG.get("dirt_prob_min",0.80)):
       if (ts,coin) not in WATCH_SKIP:
        WATCH_SKIP.add((ts,coin));log(f"watcher LIVE-DIRT-FRESH-PROB skip {coin} {side} prob={prob:.3f} fresh_prob={_fprob} pcons_side={_lpcs} ask={ask} tau={tau:.0f}")
       continue
      prob=min(prob,_lconfirm)
     _exp=expected_stake(stake,meta)
     if window_spent(ts,stake)+_exp>max(stake,bankroll*CFG.get("max_window_stake_pct",0.35))+0.01:_watch_log(ts,coin,"SILENT-CONTINUE window stake cap exact",f"{side} prob={prob:.3f} ask={ask} tau={tau:.0f} spent={window_spent(ts,stake)} exp={_exp}");continue
     if not CFG.get("paper"):meta["_stake"]=_exp;intent["shares"]=round(_exp/limit,2);meta["shares"]=intent["shares"]  # AUDIT Dec16 16:41 live stake-mult/stacked parity (paper_fill does this in paper)
     if _judge.get("tier") in ("seven_fav","seven_fav_early") and time.time()-FAV_REQUOTE_LAST.get((ts,coin),0)<20:_watch_log(ts,coin,"SILENT-CONTINUE fav requote cooldown",f"{side} tier={_judge.get('tier')} prob={prob:.3f} ask={ask} tau={tau:.0f}");continue
     if _judge.get("tier") in ("seven_fav","seven_fav_early"):FAV_REQUOTE_LAST[(ts,coin)]=time.time()
     if coin not in claim(ts,[coin],[side],{coin:_exp}):_watch_log(ts,coin,"SILENT-CONTINUE claim lost",f"{side} prob={prob:.3f} ask={ask} tau={tau:.0f}");continue
     if CFG.get("paper"):
      fm=paper_fill(ts,meta,stake,wal,source="watcher")
      if fm:WINDOW_STAKES.setdefault(ts,{})[coin]=float(fm.get("_stake",stake));STATUS["trades"].append({"window":ts,"bets":[fm],"result":"PAPER watcher fill","paper":True});save_status()
      else:release(ts,[coin])
      continue
     ex=executors.LiveExecutor(live_creds.load(),books_fn=books_fn);res=ex.execute([intent])
     log(f"WATCHER LIVE {meta} result {res}")
     STATUS["trades"].append({"window":ts,"bets":[meta],"result":str(res)});save_status()
     with open(os.path.join(HERE,"trades.jsonl"),"a") as f:f.write(json.dumps({"window":ts,"bets":[meta],"result":str(res),"wallet":wal,"stake":stake})+"\n")
     if res and isinstance(res[0],dict) and res[0].get("shares"):meta["shares"]=min(res[0]["shares"],round(meta.get("_stake",1)/max(meta["limit"],0.01)*1.2,2))
     if res and (res[0].get("ok") if isinstance(res[0],dict) else getattr(res[0],"ok",False)):
      STATUS["last_bet_alert"]={"badge":meta["_badge"],"coin":coin,"side":side,"stake":stake,"ask":ask,"prob":prob,"longshot":_ls_watch,"paper":False,"window":ts,"ts":time.time()};save_status();log(f"{meta['_badge']} ALERT LIVE FILL {coin} {side}");announce(f"Bet alert. {coin.upper()} {side}{' longshot' if _ls_watch else ''} filled")
      threading.Thread(target=cashout,args=(ts,meta),daemon=True).start()
     else:release(ts,[coin])
    except Exception as e:log(f"watcher coin err {coin} {e!r} (isolated, other coins continue)")  # AUDIT Dec16 09:41 per-coin isolation: one book timeout/error aborted whole 2s watcher pass for all later coins
  except Exception as e:log(f"watcher err {e!r}")
# --- near-real-time SSE stream (100ms check, ms timestamps) ---
def _scrub(t):
 import re as _re
 t=_re.sub(r"0x[0-9a-fA-F]{16,}","[id]",t);t=_re.sub(r"\b\d{25,}\b","[id]",t)
 return _re.sub(r"(?i)(api[_-]?key|secret|password|token)[=: ]+\S+",r"\1=[redacted]",t)
def public_state():
 import re as _re
 trades=[]
 for t in STATUS.get("trades",[])[-30:]:
  if "cashout" in t:
   c=t["cashout"];trades.append({"type":"cashout","coin":c.get("_coin"),"side":c.get("_side"),"bid":t.get("bid"),"verified":bool(t.get("verified"))});continue
  oks=_re.findall(r"'ok': (True|False)",t.get("result",""))
  if t.get("paper"):oks=["True"]*len(t.get("bets",[]))  # paper bets in STATUS are realistic fills only
  for b,ok in zip(t.get("bets",[]),oks or ["?"]*len(t.get("bets",[]))):
   trades.append({"type":"paper" if t.get("paper") else "bet","paper":bool(t.get("paper")),"window":t.get("window"),"coin":b.get("_coin"),"side":b.get("_side"),
    "ask":b.get("_ask"),"prob":round(b["_prob"],3) if b.get("_prob") else None,
    "stake":b.get("_stake"),"longshot":bool(b.get("_longshot")),"nov28_mode":bool(b.get("_nov28_mode")),"band":b.get("_band"),"badge":b.get("_badge") or bet_badge(bool(t.get("paper")),bool(b.get("_longshot"))),"limit":b.get("limit"),"shares":b.get("shares"),"filled":ok=="True"})
 loglines=[]
 try:
  with open(os.path.join(HERE,"agent.log"),"rb") as f:
   f.seek(0,2);sz=f.tell();f.seek(max(0,sz-12000));loglines=[_scrub(x) for x in f.read().decode(errors="ignore").strip().splitlines()[-60:]]
 except:pass
 load_cfg();_rep=bank_reporting((STATUS.get("paper_stats") or {}).get("equity"))
 return {"server_ms":int(time.time()*1000),"published":int(time.time()),"heartbeat":time.time(),"mode":"LIVE+PAPER_SHADOW" if _rep["primary_bank"]=="live" else ("PAPER" if CFG.get("paper") else "LIVE"),"paper":bool(CFG.get("paper")),**_rep,
  "window":STATUS.get("window"),"wallet":STATUS.get("wallet"),"stake":STATUS.get("stake"),
  "knights":STATUS.get("knights",{}),"agents":STATUS.get("agents",{}),"tickwise_bars":STATUS.get("tickwise_bars",{}),"positions":STATUS.get("positions",{}),"paper_stats":STATUS.get("paper_stats"),"last_bet_alert":STATUS.get("last_bet_alert"),"last_outcome_alert":STATUS.get("last_outcome_alert"),"nov28_mode":bool(CFG.get("nov28_mode_enabled",True)),"band_stats":(STATUS.get("paper_stats") or {}).get("band_stats",{}),"nov28_band_stats":(STATUS.get("paper_stats") or {}).get("nov28_band_stats",{}),"tag_stats":(STATUS.get("paper_stats") or {}).get("tag_stats",{}),
  "trades":trades[-30:],"log":loglines,"updated_ms":STATUS.get("updated_ms")}
def _sse(handler,public=False):
 handler.send_response(200)
 handler.send_header("Content-Type","text/event-stream")
 handler.send_header("Cache-Control","no-cache")
 handler.send_header("Connection","keep-alive")
 handler.send_header("Access-Control-Allow-Origin","*")
 handler.send_header("X-Accel-Buffering","no");handler.end_headers()
 last="";last_ping=0
 try:
  while True:
   state=public_state() if public else dict(STATUS,server_ms=int(time.time()*1000))
   sig=json.dumps({k:v for k,v in state.items() if k not in ("server_ms","published","heartbeat")},sort_keys=True,default=str)
   now=time.time()
   if sig!=last:
    last=sig;handler.wfile.write(f"event: state\ndata: {json.dumps(state,default=str)}\n\n".encode());handler.wfile.flush();last_ping=now
   elif now-last_ping>1:
    handler.wfile.write(f"event: ping\ndata: {{\"server_ms\":{int(now*1000)}}}\n\n".encode());handler.wfile.flush();last_ping=now
   time.sleep(0.05)
 except Exception:pass
def serve_public():
 # READ-ONLY public stream server: no files, no POST, no controls, sanitized only
 from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
 class P(BaseHTTPRequestHandler):
  def log_message(self,*a):pass
  def do_GET(self):
   if self.path.startswith("/stream"):return _sse(self,public=True)
   if self.path.startswith("/state.json") or self.path.startswith("/health"):
    body=json.dumps(public_state()).encode()
    self.send_response(200);self.send_header("Content-Type","application/json")
    self.send_header("Access-Control-Allow-Origin","*");self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(body);return
   self.send_response(404);self.end_headers()
  def do_POST(self):self.send_response(405);self.end_headers()
 ThreadingHTTPServer(("127.0.0.1",8766),P).serve_forever()
def serve():
 from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
 class H(SimpleHTTPRequestHandler):
  def log_message(self,*a):pass  # pythonw has no stderr; default logger kills requests
  def do_GET(self):
   if self.path.startswith("/stream"):return _sse(self,public=False)
   # never serve secrets/keys over dashboard HTTP
   if any(x in self.path.lower() for x in ("nous_keys","live_creds","poly_clob",".txt","secret","credential","memory/","memory\\")):
    self.send_response(403);self.end_headers();self.wfile.write(b"forbidden");return
   return SimpleHTTPRequestHandler.do_GET(self)
  def do_POST(self):
   if self.path=="/config":
    n=int(self.headers.get("Content-Length",0));d=json.loads(self.rfile.read(n) or b"{}")
    cur=load_cfg();cur.update({k:d[k] for k in ("kill","paper","edge","stake_pct","max_window_stake_pct","voice","sound","coin_edge","prob_floor","max_same_side","paper_fee_rate","fee_rate","coin_fee_rate","cashout_min_net_pct","cashout_min_net_pct_late","cashout_slippage","lean_fav_min_pct","lean_cheap_ask_max","lean_opp_block_pct","longshot_only","longshot_ask_min","longshot_ask_max","longshot_prob_min","longshot_edge_min","paper_bank_usd","paper_epoch") if k in d})
    _atomic_json(os.path.join(HERE,"config.json"),cur)  # AUDIT Dec14 12:41 atomic config write;STATUS["paper"]=bool(cur.get("paper"));STATUS["mode"]="PAPER" if STATUS["paper"] else "LIVE";save_status();log(f"config updated {cur}")
    self.send_response(200);self.send_header("Content-Type","application/json");self.end_headers();self.wfile.write(json.dumps(cur).encode())
   else:self.send_response(404);self.end_headers()
 os.chdir(HERE);ThreadingHTTPServer(("0.0.0.0",8765),H).serve_forever()
def load_executed():
 # restart duplicate-guard: rebuild TRADED/EXECUTED from filled trades this/recent window
 try:
  import re as _re
  for line in open(os.path.join(HERE,"trades.jsonl")):
   t=json.loads(line); oks=_re.findall(r"'ok': (True|False)",t.get("result",""))
   for b,ok in zip(t.get("bets",[]),oks):
    if ok=="True":
     TRADED.setdefault(t["window"],set()).add(b["_coin"]);EXECUTED.setdefault(t["window"],set()).add(b["_coin"]);SIDES.setdefault(t["window"],{})[b["_coin"]]=b.get("_side");WINDOW_STAKES.setdefault(t["window"],{})[b["_coin"]]=float(b.get("_stake") or t.get("stake") or 0) or WINDOW_STAKES.setdefault(t["window"],{}).get(b["_coin"],0)
  try:
   for line in open(os.path.join(HERE,"paper_trades.jsonl")):
    t=json.loads(line)
    if t.get("event")=="fill":
     TRADED.setdefault(t["window"],set()).add(t["coin"]);EXECUTED.setdefault(t["window"],set()).add(t["coin"]);SIDES.setdefault(t["window"],{})[t["coin"]]=t.get("side");WINDOW_STAKES.setdefault(t["window"],{})[t["coin"]]=float(t.get("stake") or 0)
  except Exception as e:log(f"load_executed paper err {e!r}")
  log(f"startup traded-window guard restored (single instance, not a duplicate launch) {dict((k,sorted(v)) for k,v in list(EXECUTED.items())[-3:])}")
 except Exception as e:log(f"load_executed err {e!r}")

# --- the trader resting-limit $0.68 path (the operator Dec16 18:02 EST) ---
# Separate from paper book + $1 FOK executor. One post-only 5-share dirt
# limit, price <=.13/max $0.65, cancel tau<=35/invalidation. Live placement
# requires config resting_limit_live_armed=true (build alone does not arm).
def _resting_books(ts):
 toks={}
 for coin in COINS:
  tk=TW_TOKS.get((ts,coin)) or (PRED.get(coin) or {}).get("toks")
  if tk:toks[coin]=tk
 flat=[t for tk in toks.values() for t in tk];books={}
 if flat:
  r=S.post("https://clob.polymarket.com/books",json=[{"token_id":t} for t in flat],timeout=3)
  if r.status_code==429:return toks,{}
  books={b.get("asset_id"):b for b in r.json() if isinstance(b,dict)}
 return toks,books
def _resting_side(book):
 asks=sorted(float(x["price"]) for x in (book or {}).get("asks",[]))
 bids=[float(x["price"]) for x in (book or {}).get("bids",[])]
 return (asks[0] if asks else None, round(asks[0]-max(bids),3) if asks and bids else None)
def resting_scan_candidates(ts):
 tau=ts+300-synced_now();out=[]
 if not (float(CFG.get('resting_limit_tau_min',35))<=tau<=float(CFG.get('resting_limit_tau_max',180))):return out  # Dec16 23:51 tau35-180 evidence gate shapes outside 45-120
 toks,books=_resting_books(ts)
 for coin,tk in toks.items():
  sides=[_resting_side(books.get(tk[i])) for i in (0,1)]
  if not any(a is not None and 0.05<=a<=0.16 for a,_sp in sides):continue
  fpn,fosc=fresh_quant(coin,ts);pc=nov28_pcons(coin,ts)
  o=(fosc or {}).get("score_up");pr=PRED.get(coin) or {}
  for i,side in enumerate(("Up","Down")):
   ask,spread=sides[i];opp=sides[1-i][0]
   if ask is None or not (0.05<=ask<=0.16):continue
   fresh=None if fpn is None else round(fpn if side=="Up" else 1-fpn,3)
   pcs=pcons_side(pc,side);gate=max([x for x in (fresh,pcs) if x is not None],default=None)
   osc=None if o is None else (o if side=="Up" else -o)
   _bp=bar_path_summary(ts,coin);_shape=(_bp or {}).get("shape")
   _sh=(((pr.get("bar_intuition") or {}).get("shape_stats") or {}).get(_shape,{}) or {}).get("fav_held_shrunk")  # AUDIT Dec16 18:41 resting judge parity: main/watcher pass shape_hold (bar-intuition memory +/-1 score); resting omitted it, costing TAKE>=7 at the margin
   judgment=judge_candidate(coin,side,gate,ask,opp_ask=opp,tau=tau,osc_score=osc,
    bar_path=_bp,pred_age=(time.time()-pr.get("ts",0) if pr.get("window")==ts else None),
    bar_vel=bar_vel_60(ts,coin,side),shape_hold=_sh,pcons=pcs,spread=spread,fee_rate=fee_rate_for(coin))
   out.append({"coin":coin,"side":side,"token":str(tk[i]),"window":ts,"tau":round(tau,1),
    "ask":ask,"opp":opp,"spread":spread,"osc":osc,"fresh_prob":fresh,
    "pcons_side":pcs,"judgment":judgment,"bar_path":_bp})
 return out
def resting_revalidate(order):
 ts=int(order["window"]);coin=order["coin"];side=order["side"]
 toks,books=_resting_books(ts);tk=toks.get(coin)
 if not tk:return False,"tokens_unavailable",{}
 i=0 if side=="Up" else 1;ask,spread=_resting_side(books.get(tk[i]));opp=_resting_side(books.get(tk[1-i]))[0]
 fpn,fosc=fresh_quant(coin,ts);pcs=pcons_side(nov28_pcons(coin,ts),side)
 fresh=None if fpn is None else round(fpn if side=="Up" else 1-fpn,3)
 gate=max([x for x in (fresh,pcs) if x is not None],default=None)
 freshd={"ask":ask,"opp":opp,"spread":spread,"fresh_prob":fresh,"pcons_side":pcs,"gate_prob":gate}
 if gate is None or gate<0.65:return False,f"gate_prob_collapsed:{gate}",freshd
 if fresh is not None and fresh<0.40:return False,f"fresh_collapsed:{fresh}",freshd
 if pcs is not None and pcs<0.40:return False,f"pcons_collapsed:{pcs}",freshd
 if opp is not None and opp>=0.96:return False,f"opp_fight:{opp}",freshd
 return True,"ok",freshd
def resting_limit_worker():
 try:
  import seven_resting_limit as _rl
  _w=_rl.RestingLimit(lambda:(load_cfg(),CFG)[1],resting_scan_candidates,
   resting_revalidate,poly_outcome,log,announce)
  _w.run_forever(now_fn=synced_now)
 except Exception as e:log(f"RESTING-LIMIT worker fatal {e!r}")

def main():
 try:
  import ctypes
  _m=ctypes.windll.kernel32.CreateMutexW(None,False,"SevenKnightsAgentMutex")
  if ctypes.windll.kernel32.GetLastError()==183:
   log("DUPLICATE INSTANCE BLOCKED - exiting");return
 except Exception:pass
 log("single-instance mutex acquired - one the trader only")
 _startup_housekeeping()
 load_executed();sync_clock()
 try:
  _old=json.load(open(os.path.join(HERE,"status.json")))
  for _k in ("agents","trades","wallet","stake","window","positions","mode","paper"):
   if _old.get(_k) not in (None,{},[]):STATUS[_k]=_old[_k]
  log(f"status restored wallet={STATUS.get('wallet')} agents={len(STATUS.get('agents',{}))}")
 except Exception as e:log(f"status restore err {e!r}")
 threading.Thread(target=serve,daemon=True).start();threading.Thread(target=serve_public,daemon=True).start();threading.Thread(target=watcher,daemon=True).start();threading.Thread(target=dirt_monitor_1s,daemon=True).start();threading.Thread(target=bar_sampler,daemon=True).start();threading.Thread(target=tickwise_bar_sampler,daemon=True).start();threading.Thread(target=resting_limit_worker,daemon=True).start();log("dashboard http://:8765/dashboard.html stream SSE 100ms public-readonly 127.0.0.1:8766")
 os.makedirs(HERE,exist_ok=True);refresh_models()
 for c in COINS:
  try:PROFILE[c]=profile(c);log(f"profile {c} {PROFILE[c]['daily_history']}")
  except Exception as e:log(f"profile {c} err {e!r}")
 _alive=bring_knights_alive();log(f"ALL SEVEN NUMBER FIVES ALIVE {sum(1 for v in _alive.values() if v.get('alive'))}/7 PAPER={CFG.get('paper')}");log("NOV28-BETTER RULE: "+NOV28_BETTER_RULE);log("KNIGHT TRUST/AUTONOMY (the operator Dec16 16:35-16:36, all 7 knights): "+KNIGHT_TRUST);log("WINNING TRADES / MANY DAILY WINS (the operator Dec16 17:26-17:27, all 7 knights): "+KNIGHT_MISSION)
 # the operator Dec16 16:37: no canned restart line; voice only for takes/fills/pendings/outcomes/tests
 if "--once" in sys.argv:
  ts=int(time.time());ts-=ts%300;run_window(ts,live="--live" in sys.argv);return
 last=0;last_refresh=time.time();last_profile=time.time();DONE=set()
 while True:
  now=synced_now();ts=int(now);ts-=ts%300;tau=ts+300-now
  check_announce_test()
  load_cfg()
  load_cfg();_rep=bank_reporting((STATUS.get("paper_stats") or {}).get("equity"));_atomic_json(os.path.join(HERE,"heartbeat.json"),{"ts":now,"window":ts,"tau":tau,"models":MODELS,"mode":"LIVE+PAPER_SHADOW" if _rep["primary_bank"]=="live" else ("PAPER" if CFG.get("paper") else "LIVE"),"paper":bool(CFG.get("paper")),**_rep,"nov28_mode":bool(CFG.get("nov28_mode_enabled",True)),"nov28_better_rule":NOV28_BETTER_RULE,"knight_trust":KNIGHT_TRUST,"knight_mission":KNIGHT_MISSION,"knight_stats":(STATUS.get("paper_stats") or {}).get("knight_stats",{}),"paper_stats":STATUS.get("paper_stats"),"band_stats":(STATUS.get("paper_stats") or {}).get("band_stats",{}),"nov28_band_stats":(STATUS.get("paper_stats") or {}).get("nov28_band_stats",{}),"tag_stats":(STATUS.get("paper_stats") or {}).get("tag_stats",{}),"book_state":BOOK_STATE,"dirt_tradeable_coins":sorted(c for c,v in BOOK_STATE.items() if v.get("tradeable")) if float(CFG.get("dirt_tau_min",35))<=tau<=float(CFG.get("dirt_tau_max",90)) else []})
  # AUDIT Dec16 14:41 hourly refresh must never eat a dirt mark: refresh_models
  # (timeout=20) + sync_clock (timeout=5) ran inline in the main loop BEFORE the
  # mark check, at whatever tau the hour landed on; a slow refresh at tau35-90
  # delays/skips that mark (window +-15s, no retry) and a clock-offset jump
  # mid-dirt-window shifts tau under the marks. Defer to tau>150 early window
  # (retries each second until then, max ~150s late); same shape as 13:41 settle.
  if now-last_refresh>3600 and tau>150:refresh_models();sync_clock();last_refresh=now
  if now-last_profile>21600:
   last_profile=now
   def _reprofile():
    for c in COINS:
     try:PROFILE[c]=profile(c);log(f"profile refreshed {c}")
     except Exception as e:log(f"profile refresh {c} err {e!r}")
   threading.Thread(target=_reprofile,daemon=True).start()
  for mark in (225,180,135,100,65,40,20):  # the operator Dec13 more fills: 7 marks trigger tau~240/195/150/115/80/55/35 (was 5, 90s gaps starved watcher PRED); tau120-200 measured best ROI band
   key=(ts,mark)
   if key not in DONE and mark-15<=tau<=mark+15:
    DONE.add(key)
    only=[c for c in COINS if c not in TRADED.get(ts,set())]
    if only:
     try:run_window(ts,live=True,only=only)
     except Exception as e:log(f"window err {e!r}")
  time.sleep(1)
if __name__=="__main__":main()

