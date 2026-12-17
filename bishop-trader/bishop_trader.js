// BISHOP KNIGHT - Hyperliquid paper trader (separate component).
// Paper only, $50 default start, own ledger, no live keys/orders.
// Code fetches candles + enforces gates; an LLM judge (via your own
// OpenAI-compatible endpoint) judges closed bars. No scanner decides.
const fs=require('fs'),path=require('path'),http=require('http'),{execFile}=require('child_process');
const HERE=__dirname, DIR=path.join(HERE,'bishop_trader');
fs.mkdirSync(DIR,{recursive:true});
const STATE=path.join(DIR,'state.json'),TRADES=path.join(DIR,'trades.jsonl'),
 LEARN=path.join(DIR,'learning.jsonl'),ALERTS=path.join(DIR,'alerts.jsonl'),
 HB=path.join(DIR,'heartbeat.json'),LOGF=path.join(DIR,'agent.log'),
 MEM=path.join(DIR,'memory.md'),BILLREC=path.join(DIR,'bill_record.json'),
 DOCTRINE=(()=>{try{return fs.readFileSync(path.join(HERE,'DOCTRINE_BISHOP.md'),'utf8')}catch(e){return ''}})();
const LLM_BASE=process.env.BISHOP_LLM_BASE_URL||'http://127.0.0.1:18787';
const LLM_KEY=process.env.BISHOP_LLM_API_KEY||'';
const LLM_MODEL=process.env.BISHOP_LLM_MODEL||'';
const HL=process.env.BISHOP_HL_INFO_URL||'https://api.hyperliquid.xyz/info';
const FEE=0.00035, LOOP_MS=15*60*1000;
let state=null, loopBusy=false;
function log(...a){const s=new Date().toISOString()+' '+a.join(' ');console.log(s);try{fs.appendFileSync(LOGF,s+'\n')}catch(e){}}
function readJSON(p){try{return JSON.parse(fs.readFileSync(p,'utf8'))}catch(e){return null}}
function saveState(){const t=STATE+'.tmp';fs.writeFileSync(t,JSON.stringify(state,null,1));fs.renameSync(t,STATE)}
function append(p,o){try{fs.appendFileSync(p,JSON.stringify(o)+'\n')}catch(e){log('append fail',p,String(e).slice(0,100))}}
function alert(kind,reason){append(ALERTS,{ts:Date.now()/1000,kind,reason});log('ALERT',kind,reason)}
function loadState(){
  state=readJSON(STATE);
  if(!state){state={epoch:1,bank:Number(process.env.BISHOP_PAPER_BANK_USD)||50,equity:Number(process.env.BISHOP_PAPER_BANK_USD)||50,wins:0,losses:0,breakevens:0,fills:0,open:{},pending:{},seq:0,last_loop:0,loops:0,started:new Date().toISOString()};saveState();log('BISHOP KNIGHT fresh epoch1 bank $50');}
}
function heartbeat(extra){try{fs.writeFileSync(HB,JSON.stringify(Object.assign({ts:Date.now()/1000,equity:state.equity,wins:state.wins,losses:state.losses,fills:state.fills,open:Object.keys(state.open).length,pending:Object.keys(state.pending).length,loops:state.loops,last_loop:state.last_loop},extra||{})))}catch(e){}}
// voice
const vq=[];let vBusy=false;
function announce(text){vq.push(String(text).slice(0,180));pumpVoice();}
function pumpVoice(){if(vBusy||!vq.length)return;vBusy=true;const text=vq.shift();
  const safe=text.replace(/'/g,'');
  const ps="Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;$s.Rate=1;$s.Speak('"+safe+"')";
  execFile('powershell',['-NoProfile','-WindowStyle','Hidden','-Command',ps],{timeout:30000,windowsHide:true},(err)=>{
    log('ANNOUNCE '+(err?'FAIL '+String(err).slice(0,160):'ok')+': '+text);vBusy=false;pumpVoice();});}
function checkVoiceTest(){const p=path.join(DIR,'voice_test.txt');
  if(fs.existsSync(p)){const t=fs.readFileSync(p,'utf8').trim();try{fs.unlinkSync(p)}catch(e){}
    if(t)announce(t);}}
// HL public data, 429 = hard stop this loop
let rateLimited=false;
async function hl(body){
  const r=await fetch(HL,{method:'POST',signal:AbortSignal.timeout(20000),headers:{'Content-Type':'application/json',...(LLM_KEY?{Authorization:'Bearer '+LLM_KEY}:{})},body:JSON.stringify(body)});
  if(r.status===429){rateLimited=true;throw new Error('HL 429 hard stop');}
  if(!r.ok)throw new Error('HL '+r.status);
  return r.json();
}
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function candles(coin,interval,bars){
  const ms={'15m':900000,'1h':3600000,'4h':14400000,'1d':86400000}[interval];
  const end=Date.now(),start=end-ms*(bars+2);
  const d=await hl({type:'candleSnapshot',req:{coin,interval,startTime:start,endTime:end}});
  const now=Date.now();
  return (d||[]).filter(c=>c.T<=now).map(c=>({t:c.t,T:c.T,o:+c.o,h:+c.h,l:+c.l,c:+c.c,v:+c.v}));
}
function ema(vals,n){const k=2/(n+1);let e=vals[0];for(const v of vals)e=v*k+e*(1-k);return e;}
function summarize(cs){
  if(!cs||cs.length<25)return null;
  const closes=cs.map(c=>c.c),last=cs[cs.length-1];
  const hi=Math.max(...cs.slice(-48).map(c=>c.h)),lo=Math.min(...cs.slice(-48).map(c=>c.l));
  const e9=ema(closes.slice(-60),9),e21=ema(closes.slice(-80),21);
  const greens=cs.slice(-3).filter(c=>c.c>c.o).length;
  const hh=cs.slice(-10).reduce((a,c,i,arr)=>a+(i&&c.h>arr[i-1].h?1:0),0);
  const ll=cs.slice(-10).reduce((a,c,i,arr)=>a+(i&&c.l<arr[i-1].l?1:0),0);
  let dir='FLAT';
  // Ted-fix Dec17: hint only. Old greens>=2 requirement flattened most TFs,
  // alignment_hint>=3 almost never formed (67/74 judgments align2).
  if(last.c>e9&&e9>=e21)dir='LONG'; else if(last.c<e9&&e9<=e21)dir='SHORT';
  else if(last.c>e21&&hh>ll)dir='LONG'; else if(last.c<e21&&ll>hh)dir='SHORT';
  return {close:last.c,ema9:+e9.toPrecision(6),ema21:+e21.toPrecision(6),range48:[lo,hi],
    range_pos:hi>lo?+((last.c-lo)/(hi-lo)).toFixed(2):0.5,greens3:greens,hh10:hh,ll10:ll,dir,
    last3:cs.slice(-3).map(c=>[c.o,c.h,c.l,c.c]),closes12:cs.slice(-12).map(c=>c.c),vol_last:last.v};
}
// code gates, mirror Bill
const METHOD_SIDE={M1:'LONG',M3:'SHORT',M5:'LONG',M6:'SHORT'};
function gate(d,mark){
  const {coin,side,method,alignment,entry,stop,tp,natural_target,signal_close}=d;
  if(!METHOD_SIDE[method])return 'method suspended/killed/unknown '+method;
  if(METHOD_SIDE[method]!==side)return 'method/side mismatch';
  if(!(alignment>=0&&alignment<=4))return 'alignment missing';
  // Ted-like Dec17: patience = align>=3 full first; align2 only capped
  // M3/M5/M6 test-small righteous; M1 align2 churn (62 PASS, 0 takes) banned;
  // align<2 never. One good aligned take beats test-small counters.
  if(alignment<2)return 'alignment under 2, Ted pass';
  if(method==='M1'&&alignment<3)return 'M1 needs alignment>=3 (Ted)';
  if(alignment===2&&!['M3','M5','M6'].includes(method))return 'align2 capped methods only';
  if(![entry,stop,tp,natural_target,signal_close].every(x=>isFinite(x)&&x>0))return 'non-finite geometry';
  if(side==='LONG'&&!(stop<entry&&entry<tp))return 'long geometry';
  if(side==='SHORT'&&!(tp<entry&&entry<stop))return 'short geometry';
  const risk=Math.abs(entry-stop),rew=Math.abs(tp-entry);
  if(rew<1.95*risk)return 'TP under 2R';
  if(side==='LONG'&&natural_target<tp)return 'natural_target under TP';
  if(side==='SHORT'&&natural_target>tp)return 'natural_target above TP';
  const chase=(side==='LONG'?entry-signal_close:signal_close-entry)/risk;
  if(Math.abs(chase)>0.25&&!d.pending)return 'chase '+chase.toFixed(2)+'R';
  if(d.pending&&method!=='M6')return 'pendings M6 only';
  if(d.pending&&side==='SHORT'&&entry<=mark)return 'pending not passive';
  if(state.open[coin])return 'already open';
  if(state.pending[coin]&&!d.pending)return 'pending live on coin';
  const overdue=Object.values(state.open).some(t=>Date.now()-t.opened_ms>48*3600*1000);
  if(overdue)return 'overdue 48h cap blocks new exposure';
  return null;
}
function sizeFor(d){
  const capped=d.alignment<=2||d.method==='M3'||d.method==='M5';
  const riskPct=capped?0.0075:0.015;
  const riskUsd=state.equity*riskPct;
  const stopPct=Math.abs(d.entry-d.stop)/d.entry;
  return {size:+(riskUsd/stopPct).toFixed(2),risk_usd:+riskUsd.toFixed(4),risk_pct:riskPct,capped};
}
// --- Bishop charts (the operator Dec17: "I want bishops charts too") ---
// Violet BISHOP KNIGHT SVG per take: candles, entry/SL/TP lines, arc
// (below bullish/above bearish), ellipse in frame, 2-3 confluences in
// blank space, thesis. Alert carries chart path for Bill badge to the operator.
// WINNER stamp on winning close chart; losing chart never shared.
const CHARTDIR=path.join(DIR,'charts');
async function chartTake(t,stamp){
  try{
    fs.mkdirSync(CHARTDIR,{recursive:true});
    const cs=await candles(t.coin,'15m',60);
    const bars=cs.slice(-48); if(bars.length<10)return null;
    const W=1200,H=700,padL=70,padR=170,padT=90,padB=60;
    const prices=bars.flatMap(b=>[b.h,b.l]).concat([t.entry,t.stop,t.tp]);
    let hi=Math.max(...prices),lo=Math.min(...prices);const rng=(hi-lo)||hi*0.01;hi+=rng*0.08;lo-=rng*0.08;
    const X=i=>padL+(W-padL-padR)*(i+0.5)/bars.length;
    const Y=v=>padT+(H-padT-padB)*(hi-v)/(hi-lo);
    const cw=Math.max(3,(W-padL-padR)/bars.length*0.6);
    const esc=x=>String(x).replace(/&/g,'&amp;').replace(/</g,'&lt;');
    let svg=`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">`;
    svg+=`<rect width="${W}" height="${H}" fill="#12081f"/>`;
    svg+=`<text x="40" y="48" font-family="Arial" font-size="34" font-weight="bold" fill="#c084fc">BISHOP KNIGHT</text>`;
    svg+=`<text x="40" y="78" font-family="Arial" font-size="20" fill="#e9d5ff">${esc(t.id)} ${esc(t.coin)} ${esc(t.side)} ${esc(t.method)} alignment ${t.alignment}/4</text>`;
    // ellipse fully in frame around last third
    svg+=`<ellipse cx="${X(bars.length*0.78)}" cy="${Y(t.entry)}" rx="${(W-padL-padR)*0.16}" ry="${(H-padT-padB)*0.22}" fill="none" stroke="#a855f7" stroke-width="3" opacity="0.8"/>`;
    // arc below if bullish, above if bearish
    const arcY=t.side==='LONG'?H-padB+28:padT-18, arcMidY=t.side==='LONG'?H-padB-70:padT+70;
    svg+=`<path d="M ${X(bars.length*0.55)} ${arcY} Q ${X(bars.length*0.78)} ${arcMidY} ${X(bars.length-1)} ${Y(t.tp)}" fill="none" stroke="#c084fc" stroke-width="4" marker-end="url(#arr)"/>`;
    svg+=`<defs><marker id="arr" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto"><path d="M0,0 L8,3 L0,6 Z" fill="#c084fc"/></marker></defs>`;
    bars.forEach((b,i)=>{const up=b.c>=b.o,col=up?'#a855f7':'#f0abfc';
      svg+=`<line x1="${X(i)}" y1="${Y(b.h)}" x2="${X(i)}" y2="${Y(b.l)}" stroke="${col}" stroke-width="1.5"/>`;
      svg+=`<rect x="${X(i)-cw/2}" y="${Y(Math.max(b.o,b.c))}" width="${cw}" height="${Math.max(2,Math.abs(Y(b.o)-Y(b.c)))}" fill="${col}"/>`;});
    for(const [v,label,col] of [[t.entry,'ENTRY','#ffffff'],[t.stop,'SL','#f87171'],[t.tp,'TP 2R','#4ade80']]){
      svg+=`<line x1="${padL}" y1="${Y(v)}" x2="${W-padR+10}" y2="${Y(v)}" stroke="${col}" stroke-width="2" stroke-dasharray="8 5"/>`;
      svg+=`<text x="${W-padR+16}" y="${Y(v)+6}" font-family="Arial" font-size="17" fill="${col}">${label} ${v}</text>`;}
    const conf=(t.confluences&&t.confluences.length?t.confluences:[t.reason||'aligned setup']).slice(0,3);
    conf.forEach((c,i)=>{svg+=`<text x="40" y="${H-92+i*26}" font-family="Arial" font-size="17" fill="#e9d5ff">• ${esc(String(c).slice(0,95))}</text>`;});
    svg+=`<text x="40" y="${H-14}" font-family="Arial" font-size="15" fill="#a78bfa">Invalidation: ${esc(String(t.invalidation||'').slice(0,110))}</text>`;
    if(stamp)svg+=`<text x="${W/2}" y="${H/2}" font-family="Arial" font-size="92" font-weight="bold" fill="#4ade80" opacity="0.75" text-anchor="middle" transform="rotate(-14 ${W/2} ${H/2})">${esc(stamp)}</text>`;
    svg+='</svg>';
    const svgFile=path.join(CHARTDIR,`${t.coin}_BISHOP_${t.id}${stamp?'_WINNER':''}.svg`);
    fs.writeFileSync(svgFile,svg);
    const pngFile=svgFile.replace(/\.svg$/,'.png');
    // PNG for the operator badge via PIL helper (bishop_chart.py beside trader)
    const pngOk=await new Promise(resolve=>{
      const {spawn}=require('child_process');
      const py=spawn('python',[path.join(HERE,'bishop_chart.py')],{windowsHide:true});
      let err='';py.stderr.on('data',d=>err+=d);
      py.on('error',()=>resolve(false));
      py.on('close',code=>resolve(code===0&&fs.existsSync(pngFile)&&fs.statSync(pngFile).size>8000));
      py.stdin.end(JSON.stringify({file:pngFile,coin:t.coin,side:t.side,method:t.method,alignment:t.alignment,id:t.id,
        entry:t.entry,stop:t.stop,tp:t.tp,invalidation:t.invalidation||'',confluences:conf,stamp:stamp||null,
        bars:bars.map(b=>[b.o,b.h,b.l,b.c])}));
    });
    const file=pngOk?pngFile:svgFile;
    const ok=fs.statSync(file).size>3000&&svg.includes('BISHOP KNIGHT')&&svg.includes('ENTRY')&&svg.includes('<ellipse');
    log('CHART',file,'bytes',fs.statSync(file).size,'qa',ok?'PASS':'FAIL','png',pngOk);
    return ok?file:null;
  }catch(e){log('CHART FAIL',String(e).slice(0,160));return null;}
}
function openTrade(d,mark){
  const g=gate(d,mark); if(g)return {refused:g};
  const s=sizeFor(d); state.seq++;
  const id='BISHOP-'+String(state.seq).padStart(3,'0');
  const t={id,coin:d.coin,side:d.side,method:d.method,alignment:d.alignment,entry:d.entry,stop:d.stop,
    effective_stop:d.stop,tp:d.tp,natural_target:d.natural_target,signal_close:d.signal_close,
    invalidation:d.invalidation||'',reason:d.reason||'',size_usd:s.size,risk_usd:s.risk_usd,
    risk_pct:s.risk_pct,capped:s.capped,opened_ms:Date.now(),opened_at:new Date().toISOString(),
    peak_r:0,status:'open',entry_fee:+(s.size*FEE).toFixed(4),
    confluences:(d.side==='LONG'?d.confluences_long:d.confluences_short)||[]};
  state.open[d.coin]=t;state.fills++;saveState();
  append(TRADES,Object.assign({event:'open',ts:Date.now()/1000},t));
  append(LEARN,{ts:Date.now()/1000,event:'take',id,coin:d.coin,side:d.side,method:d.method,alignment:d.alignment,reason:d.reason,invalidation:d.invalidation});
  const msg=`Bishop Knight ${d.side} ${d.coin} ${d.method} alignment ${d.alignment} of 4 entry ${d.entry} stop ${d.stop} target ${d.tp} risk ${s.risk_usd} dollars. Bank ${state.equity.toFixed(2)} dollars.`;
  announce(msg);
  alert('take',`♟️ BISHOP KNIGHT TAKE ${id} ${d.coin} ${d.side} ${d.method} alignment ${d.alignment}/4 entry ${d.entry} SL ${d.stop} TP ${d.tp} size $${s.size} risk $${s.risk_usd} bank $${state.equity.toFixed(2)} — ${d.reason||''}`);
  chartTake(t).then(f=>{if(f){t.chart=f;saveState();alert('chart',`♟️ BISHOP KNIGHT CHART ${id} ${d.coin} ${d.side} chart=${f} bank $${state.equity.toFixed(2)}`);}});
  log('TAKE',id,d.coin,d.side,d.method,'align',d.alignment);
  return {opened:id};
}
function placePending(d,mark){
  const g=gate(Object.assign({},d,{pending:true}),mark); if(g)return {refused:g};
  const s=sizeFor(d); state.seq++;
  const id='BISHOP-PEND-'+String(state.seq).padStart(3,'0');
  state.pending[d.coin]=Object.assign({},d,{id,size_usd:s.size,risk_usd:s.risk_usd,risk_pct:s.risk_pct,
    capped:s.capped,placed_ms:Date.now(),expires_ms:Date.now()+60*60*1000,mark});
  saveState();
  append(TRADES,{event:'pending',ts:Date.now()/1000,id,coin:d.coin,side:d.side,method:d.method,alignment:d.alignment,entry:d.entry,stop:d.stop,tp:d.tp,reason:d.reason});
  announce(`Bishop Knight reporting. Pending ${d.side.toLowerCase()} ${d.coin} ${d.method} alignment ${d.alignment} of 4, limit ${d.entry}, risk ${s.risk_usd} dollars`);
  alert('pending',`♟️ BISHOP KNIGHT PENDING ${id} ${d.coin} ${d.side} ${d.method} alignment ${d.alignment}/4 limit ${d.entry} SL ${d.stop} TP ${d.tp} risk $${s.risk_usd} expires 60m — ${d.reason||''}`);
  return {pending:id};
}
function closeTrade(t,exit,why){
  const dir=t.side==='LONG'?1:-1;
  const r=dir*(exit-t.entry)/Math.abs(t.entry-t.stop);
  const gross=dir*(exit-t.entry)/t.entry*t.size_usd;
  const fees=t.entry_fee+t.size_usd*FEE;
  const pnl=+(gross-fees).toFixed(4);
  state.equity=+(state.equity+pnl).toFixed(4);
  if(pnl>0.005)state.wins++;else if(pnl<-0.005)state.losses++;else state.breakevens++;
  delete state.open[t.coin];saveState();
  const rec={event:'close',ts:Date.now()/1000,id:t.id,coin:t.coin,side:t.side,method:t.method,alignment:t.alignment,
    entry:t.entry,exit,why,r:+r.toFixed(3),pnl,peak_r:t.peak_r,equity:state.equity,wins:state.wins,losses:state.losses};
  append(TRADES,rec);append(LEARN,Object.assign({},rec,{event:'outcome'})); // Ted-fix: rec.event='close' was overwriting 'outcome', learning_fed always 0
  const word=pnl>0?'winner':(pnl<0?'loser':'breakeven');
  announce(`Bishop Knight ${t.coin} closed ${word} ${r.toFixed(2)} R, ${pnl} dollars. Bank ${state.equity.toFixed(2)} dollars.`);
  alert('close',`${pnl>0?'🏆':'❌'} BISHOP KNIGHT ${word.toUpperCase()} ${t.id} ${t.coin} ${t.side} ${t.method} alignment ${t.alignment}/4 exit ${exit} ${why} ${r.toFixed(2)}R net $${pnl} bank $${state.equity.toFixed(2)} W${state.wins}/L${state.losses}`);
  if(pnl>0)chartTake(t,'WINNER').then(f=>{if(f)alert('chart',`🏆 BISHOP KNIGHT WINNER CHART ${t.id} ${t.coin} chart=${f} bank $${state.equity.toFixed(2)}`);});
  log('CLOSE',t.id,t.coin,why,r.toFixed(2)+'R','$'+pnl);
}
async function manage(){
  for(const coin of Object.keys(state.pending)){
    const p=state.pending[coin];
    if(Date.now()>p.expires_ms){delete state.pending[coin];saveState();
      append(TRADES,{event:'pending_expired',ts:Date.now()/1000,id:p.id,coin});
      announce('Bishop Knight reporting. Pending expired unfilled '+coin+' '+p.side+' limit '+p.entry);alert('pending_expired',`♟️ BISHOP KNIGHT pending expired unfilled ${p.id} ${coin} ${p.side} limit ${p.entry}`);continue;}
    const cs=await candles(coin,'15m',6);await sleep(150);
    const bar=cs.filter(c=>c.t>=p.placed_ms).pop();
    if(!bar)continue;
    if(bar.h>=p.entry){ // short limit touched
      if(bar.h>=p.stop){delete state.pending[coin];
        const t=Object.assign({},p,{opened_ms:bar.T,effective_stop:p.stop,peak_r:0,entry_fee:+(p.size_usd*FEE).toFixed(4),status:'open'});
        state.open[coin]=t;state.fills++;saveState();closeTrade(t,p.stop,'same-bar stop');}
      else if(bar.c>p.entry){delete state.pending[coin];saveState();
        append(TRADES,{event:'pending_cancelled_invalid',ts:Date.now()/1000,id:p.id,coin,bar_close:bar.c});
        alert('pending_cancelled',`♟️ BISHOP KNIGHT pending cancelled-invalid ${p.id} ${coin} fill bar closed ${bar.c} through limit ${p.entry}`);}
      else{delete state.pending[coin];saveState();openTrade(p,bar.c);}
    }
  }
  for(const coin of Object.keys(state.open)){
    const t=state.open[coin];
    const cs=await candles(coin,'15m',40);await sleep(150);
    const bars=cs.filter(c=>c.T>t.opened_ms);
    if(!bars.length)continue;
    const dir=t.side==='LONG'?1:-1,risk=Math.abs(t.entry-t.stop);
    let exited=false;
    for(const b of bars){
      const rClose=dir*(b.c-t.entry)/risk;
      if(rClose>t.peak_r)t.peak_r=+rClose.toFixed(3);
      // ratchet on closed-bar marks
      if(t.peak_r>=1.75){const trail=t.entry+dir*risk*(t.peak_r-0.75);
        if(dir>0?t.effective_stop<trail:t.effective_stop>trail)t.effective_stop=+trail.toPrecision(8);}
      else if(t.peak_r>=1.25){const lock=t.entry+dir*risk;
        if(dir>0?t.effective_stop<lock:t.effective_stop>lock)t.effective_stop=+lock.toPrecision(8);}
      else if(t.peak_r>=1){if(dir>0?t.effective_stop<t.entry:t.effective_stop>t.entry)t.effective_stop=t.entry;}
      const stopHit=dir>0?b.l<=t.effective_stop:b.h>=t.effective_stop;
      const tpHit=dir>0?b.h>=t.tp:b.l<=t.tp;
      if(stopHit){closeTrade(t,t.effective_stop,t.effective_stop===t.stop?'stop':'trail/lock stop');exited=true;break;}
      if(tpHit&&t.peak_r<2){/* runner: trail arms, do not auto-exit past TP */}
    }
    if(exited)continue;
    const last=bars[bars.length-1],ageH=(Date.now()-t.opened_ms)/3600000;
    const rNow=dir*(last.c-t.entry)/risk;
    if(ageH>=48){closeTrade(t,last.c,'48h hard cap');continue;}
    if(ageH>=24&&rNow<1){closeTrade(t,last.c,'24h soft stop');continue;}
    saveState();
    log('MGMT',t.id,coin,'mark',last.c,'R',rNow.toFixed(2),'peak',t.peak_r,'eff_stop',t.effective_stop,'age_h',ageH.toFixed(1));
  }
}

// --- own learning fed into EVERY judgment (Dec16 the operator fix, same class as
// Rook: learning.jsonl was append-only diary, never read back, so loss
// shapes were invisible to the next judgment). Persistent memory.md
// snapshot rewritten each judgment; Bill disagreement record fed too. ---
function learningSummary(){
  // Ted-fix Dec17: tail-256k read pushed the only outcome out of window
  // (learning_fed=0) while 10 identical align2 PASS templates fed back and
  // poisoned every judgment into copying PASS, even align3/4. Read whole
  // file, outcomes last12, judgments deduped, PASS feed capped.
  let rows=[];
  try{rows=fs.readFileSync(LEARN,'utf8').split(/\r?\n/).filter(Boolean).map(l=>{try{return JSON.parse(l)}catch(e){return null}}).filter(Boolean);}catch(e){}
  const outs=rows.filter(r=>r.event==='outcome'||r.event==='close').slice(-12);
  const seenJ=new Set(),dedup=[];
  for(const j of rows.filter(r=>r.event==='judgment').slice().reverse()){
    const k=[j.verdict,j.side,j.method,j.alignment].join('|');
    if(seenJ.has(k))continue;seenJ.add(k);dedup.push(j);if(dedup.length>=12)break;}
  const judgs=dedup.reverse();
  const bill=readJSON(BILLREC);
  const lines=outs.map(o=>`${o.coin} ${o.side} ${o.method} align${o.alignment}/4 entry=${o.entry} exit=${o.exit} ${o.why} -> ${o.pnl>0?'WIN':'LOSS'} ${o.r}R pnl=${o.pnl}`);
  const jlines=judgs.map(j=>`${j.coin} ${j.verdict} ${j.side||''} ${j.method||''} align${j.alignment}/4 - ${j.reason||''}`);
  const openList=Object.values(state.open).map(t=>`${t.id} ${t.coin} ${t.side} ${t.method} align${t.alignment}/4 entry ${t.entry} stop ${t.effective_stop} tp ${t.tp}`);
  const pendList=Object.values(state.pending).map(t=>`${t.id} ${t.coin} ${t.side} ${t.method} align${t.alignment}/4 limit ${t.entry} stop ${t.stop} tp ${t.tp}`);
  let billText='Bill record: none fed yet (bill_record.json absent) - do not assume Bill agrees with you.';
  if(bill){billText=`Bill disagreement record (updated ${bill.updated||'?'}): Bill bank $${bill.bank} W${bill.wins}/L${bill.losses}, open: ${(bill.open||[]).join('; ')||'flat'}. Recent Bill: ${(bill.recent||[]).map(r=>`${r.coin} ${r.side} ${r.result} - ${r.note||''}`).join('; ')||'none'}. When Bill is flat/passing a shape you like, that is evidence against you, not a race.`;}
  let coachText='';try{coachText='\n\n'+fs.readFileSync(path.join(DIR,'coach_lessons.md'),'utf8').slice(0,4000);}catch(e){}
  const text='\n\nYOUR OWN RECENT LEARNING - you MUST use this, it is your settled record, not theory:'+
    `\nBank $${state.equity.toFixed(2)} W${state.wins}/L${state.losses} fills ${state.fills} (last ${outs.length} outcomes).`+
    (lines.length?'\n'+lines.join('\n'):'\n(no settled outcomes yet - your first judgments below are your only scars, respect them)')+
    '\nRecent judgments:\n'+(jlines.join('\n')||'(none)')+
    '\nOpen: '+(openList.join('; ')||'none')+'\nPending: '+(pendList.join('; ')||'none')+
    '\n'+billText+
    '\nLessons: M1 align2 churn is banned (Ted). Align>=3 + method + natural 2R + chase<=0.25R is the Ted TAKE - do not PASS it by resemblance to align2 PASSes; resemblance only counts same method AND same alignment. Align2 only M3/M5/M6 capped test-small righteous geometry. Chase/TP-through-supply refused. Never force.'+coachText;
  try{const tmp=MEM+'.tmp';fs.writeFileSync(tmp,'# BISHOP KNIGHT persistent memory\nUpdated '+new Date().toISOString()+'\n'+text+'\n');fs.renameSync(tmp,MEM);}catch(e){}
  return {text,count:outs.length,judgments_fed:judgs.length,bill_fed:!!bill,last:lines[lines.length-1]||jlines[jlines.length-1]||null};
}

async function judge(finalists){
  const learn=learningSummary();
  const prompt=DOCTRINE+learn.text+'\n\nJUDGMENT-BASED ANALYSIS (the operator Dec16): code only fetched closed candles and surfaced finalists. dir/alignment_hint are surfacing hints, NOT signals and NOT your verdict. YOU read each chart yourself: 15m/1h/4h/1d structure, range position, EMA9/21, higher-highs/lower-lows, last candles, volume. Tally confluences long AND short per finalist, name counter-evidence, then decide alignment, method, invalidation. No scanner decides; PASS is honorable and expected when alignment/geometry is not there.'+
    '\nFinalists:\n'+JSON.stringify(finalists.map(f=>({coin:f.coin,mark:f.mark,surface_hint_dir:f.dir,alignment_hint:f.alignment_hint,tf:Object.fromEntries(Object.entries(f.tf).map(([k,v])=>[k,v?{close:v.close,ema9:v.ema9,ema21:v.ema21,range_pos:v.range_pos,greens3:v.greens3,hh10:v.hh10,ll10:v.ll10,range48:v.range48,last3_ohlc:v.last3,closes12:v.closes12,vol_last:v.vol_last}:null]))})))+
    '\nReply ONLY JSON array, one per finalist: {"coin":"BTC","verdict":"TAKE"|"PENDING"|"PASS","side":"LONG"|"SHORT","method":"M1"|"M3"|"M5"|"M6","alignment":0-4,"confluences_long":[".."],"confluences_short":[".."],"counter_evidence":"one line","entry":num,"stop":num,"tp":num,"natural_target":num,"signal_close":num,"invalidation":"text","reason":"one line, name any resemblance to your recent losses/PASSes"}'+
    '\nTED RULES (trade like Ted, who banked aligned takes): patience, one good aligned take beats test-small counters, both directions equal, no directional loyalty, short the pullback cover at support.'+
    '\nTAKE when alignment>=3 AND method pattern real AND natural_target reaches 2R TP AND entry within 0.25R of signal_close. That is a TAKE, not a PASS - name counter-evidence but do not veto on it alone.'+
    '\nAlignment 2: TAKE/PENDING only M3/M5/M6 capped test-small with righteous geometry; M1 alignment2 = PASS always. Alignment<2 = PASS.'+
    '\nGeometry is yours to compute exactly: entry=signal_close (15m close) or mark, stop beyond invalidation/pullback high, tp exactly >=2R, natural_target = first supply/support beyond tp. If natural target cannot reach 2R, PASS naming the level. PENDING only M6 limit above mark. Never force a shape that is not there.';
  const r=await fetch(LLM_BASE+'/v1/chat/completions',{method:'POST',signal:AbortSignal.timeout(90000),
    headers:{'Content-Type':'application/json',...(LLM_KEY?{Authorization:'Bearer '+LLM_KEY}:{})},
    body:JSON.stringify({model:'auto',messages:[{role:'user',content:prompt}],max_tokens:1600,temperature:0.2,tags:['user=bishop-knight-trader']})});
  if(!r.ok)throw new Error('rotator '+r.status);
  const j=await r.json();
  const txt=j.choices&&j.choices[0]&&j.choices[0].message&&j.choices[0].message.content||'';
  let decisions=null;
  const m=txt.match(/\[[\s\S]*\]/);
  if(m){try{decisions=JSON.parse(m[0]);}catch(e){}}
  if(!decisions){const objs=txt.match(/\{[^{}]*\}/g)||[];const out=[];
    for(const o of objs){try{out.push(JSON.parse(o));}catch(e){}}
    if(out.length)decisions=out;}
  if(!decisions)throw new Error('judge parse fail: '+txt.slice(0,160));
  return {decisions,model:j.model||'auto',learning_fed:learn.count,judgments_fed:learn.judgments_fed,bill_fed:learn.bill_fed,learning_last:learn.last};
}

// --- every-chart hand judgment (the operator Dec16 16:25): Bishop reads EVERY
// HL coin chart each loop like Bill, direction call each, in LLM batches.
// Code fetches closed 1h candles + compact summaries only; Bishop's LLM
// makes every direction call and nominates finalists. No scanner signal.
async function judgeDirections(scanned){
  const learn=learningSummary();
  const calls=[],nominations=[];let batches=0,failed=0;
  for(let i=0;i<scanned.length;i+=30){
    const batch=scanned.slice(i,i+30);batches++;
    const prompt='You are BISHOP KNIGHT reading every Hyperliquid chart by hand, closed 1h bars. For EACH coin call direction LONG/SHORT/FLAT from structure, EMA9/21, range position, higher-highs/lower-lows, last closes. Your judgment, not a scanner. Nominate the BEST LONG and the BEST SHORT finalist in this batch (2 nominations, one each direction if any coin qualifies; shorts are equal citizens - pullback shorts into support are Ted trades). Score honestly 0-10: stretched range_pos>0.85 longs and <0.15 shorts score low, most coins are not 9s. Never force.\nCoins:\n'+
      JSON.stringify(batch.map(x=>({coin:x.coin,mark:x.mark,close:x.h1.close,ema9:x.h1.ema9,ema21:x.h1.ema21,range_pos:x.h1.range_pos,greens3:x.h1.greens3,hh10:x.h1.hh10,ll10:x.h1.ll10,closes6:x.h1.closes12.slice(-6)})))+
      '\nReply ONLY JSON {"calls":[{"coin":"BTC","dir":"LONG|SHORT|FLAT","reason":"short"}],"nominations":[{"coin":"BTC","score":0,"reason":"short"}]} with a call for every coin.';
    let parsed=null;
    for(let attempt=0;attempt<2&&!parsed;attempt++){
      try{
        const r=await fetch(LLM_BASE+'/v1/chat/completions',{method:'POST',signal:AbortSignal.timeout(90000),
          headers:{'Content-Type':'application/json',...(LLM_KEY?{Authorization:'Bearer '+LLM_KEY}:{})},
          body:JSON.stringify({model:'auto',messages:[{role:'user',content:prompt}],max_tokens:1800,temperature:0.2,tags:['user=bishop-knight-trader']})});
        if(!r.ok)throw new Error('rotator '+r.status);
        const j=await r.json(),txt=j.choices&&j.choices[0]&&j.choices[0].message&&j.choices[0].message.content||'';
        const m=txt.match(/\{[\s\S]*\}/);if(!m)throw new Error('no json');
        try{parsed=JSON.parse(m[0]);}catch(pe){const objs=txt.match(/\{[^{}]*\}/g)||[];const salv=[];for(const o of objs){try{const q=JSON.parse(o);if(q&&q.coin&&q.dir)salv.push(q);}catch(e2){}}if(salv.length){parsed={calls:salv,nominations:[]};log('direction batch',batches,'salvaged',salv.length,'calls');}else throw pe;}
      }catch(e){log('direction batch',batches,'attempt',attempt+1,'fail',String(e).slice(0,120));await sleep(3000);}
    }
    if(!parsed){failed++;for(const x of batch)calls.push({coin:x.coin,dir:'UNJUDGED',reason:'LLM unavailable, no direction call, no take from this batch'});continue;}
    const byCoin={};for(const c of (parsed.calls||[]))byCoin[c.coin]=c;
    for(const x of batch){const c=byCoin[x.coin];
      calls.push(c?{coin:x.coin,dir:['LONG','SHORT','FLAT'].includes(c.dir)?c.dir:'FLAT',reason:String(c.reason||'').slice(0,120)}
                  :{coin:x.coin,dir:'UNJUDGED',reason:'missing from LLM batch reply'});}
    for(const n of (parsed.nominations||[]).slice(0,4)){
      const x=batch.find(b=>b.coin===n.coin);if(!x)continue;
      const call=calls.find(c=>c.coin===n.coin);
      nominations.push({coin:n.coin,score:+n.score||0,dir:call?call.dir:'FLAT',reason:String(n.reason||'').slice(0,160),mark:x.mark,h1:x.h1});
    }
  }
  return {calls,nominations,batches,failed,learning_fed:learn.count,judgments_fed:learn.judgments_fed,bill_fed:learn.bill_fed};
}

// Dec16 freq alignment-first finalists: any alignment_hint>=3 nomination is
// judged (not cut by top-6 nomination score), plus best LONG and best SHORT
// even if align<3. Pending/open coins excluded (finalist slot was wasted,
// gate refuses them anyway). alignment_hint is surfacing only; Bishop LLM
// still decides alignment/verdict per finalist.
function selectFinalists(enriched){
 // Ted-fix Dec17: old select judged ONE finalist/15m (best-long only, no
 // shorts nominated) - conversion starved. Now up to 8: every align>=3
 // (cap6), best 3 LONG + best 3 SHORT. Judge still decides each.
 const pool=enriched.filter(f=>!state.pending[f.coin]&&!state.open[f.coin])
  .sort((a,b)=>(b.alignment_hint-a.alignment_hint)||((b.score||0)-(a.score||0)));
 const picked=new Map();
 for(const f of pool)if(f.alignment_hint>=3&&picked.size<6)picked.set(f.coin,f);
 for(const dir of ['LONG','SHORT'])
   for(const f of [...pool].filter(x=>x.dir===dir).sort((a,b)=>((b.alignment_hint*10+(b.score||0))-(a.alignment_hint*10+(a.score||0)))).slice(0,3))
     if(picked.size<8)picked.set(f.coin,f);
 return [...picked.values()].sort((a,b)=>(b.alignment_hint-a.alignment_hint)||((b.score||0)-(a.score||0)));
}
async function loop(){
  if(loopBusy)return;
  const slot=Math.floor(Date.now()/900000);
  if(state&&state.last_slot===slot){log('LOOP skip, slot',slot,'already judged');return;}
  // Dec16 freq: slot burns only on completed judgment or after 3 bounded
  // attempts (error used to burn the whole 15m slot at loop start).
  state.slot_attempts=(state.slot_attempts&&state.slot_attempts.slot===slot)?state.slot_attempts:{slot,count:0};
  if(state.rate_limit_until&&Date.now()<state.rate_limit_until){log('LOOP 429 cooldown until',new Date(state.rate_limit_until).toISOString());return;}
  if(state.slot_attempts.count>=3){state.last_slot=slot;saveState();log('LOOP slot',slot,'burned after 3 bounded attempts');return;}
  state.slot_attempts.count++;saveState();
  log('LOOP slot',slot,'attempt',state.slot_attempts.count,'of 3');
  loopBusy=true;rateLimited=false;
  try{
    state.last_loop=Date.now()/1000;saveState();heartbeat();
    await manage();
    const [meta,ctxs]=await hl({type:'metaAndAssetCtxs'});
    // EVERY coin, like Bill chart-all: no top-N cut.
    const universe=meta.universe.map((u,i)=>({coin:u.name,vol:+(ctxs[i]&&ctxs[i].dayNtlVlm||0),mark:+(ctxs[i]&&ctxs[i].markPx||0)}))
      .filter(x=>x.mark>0);
    const scanned=[];
    // Ted-fix: sequential scan took ~4min/slot. Sequential paced 450ms (parallel hit HL 429 Dec17), 429 hard stop.
    for(let i=0;i<universe.length&&!rateLimited;i+=1){
      const chunk=universe.slice(i,i+1);
      const res=await Promise.all(chunk.map(async u=>{
        try{const cs=await candles(u.coin,'1h',100);const sm=summarize(cs);
          return sm?{coin:u.coin,mark:u.mark,h1:sm}:null;}catch(e){if(rateLimited)throw e;return null;}}));
      scanned.push(...res.filter(Boolean));await sleep(450); // HL weight pacing ~50 req/min; parallel burst hit 429 Dec17
    }
    if(rateLimited)throw new Error('HL 429 hard stop');
    // Bishop reads every chart: LLM direction call per coin, in batches.
    const dirRes=await judgeDirections(scanned);
    if(dirRes.batches&&dirRes.failed>=dirRes.batches)throw new Error('all direction batches failed, slot retry');
    const dirs={LONG:0,SHORT:0,FLAT:0,UNJUDGED:0};
    dirRes.calls.forEach(c=>dirs[c.dir]=(dirs[c.dir]||0)+1);
    append(LEARN,{ts:Date.now()/1000,event:'direction_calls',universe:universe.length,scanned:scanned.length,
      batches:dirRes.batches,failed_batches:dirRes.failed,dirs,calls:dirRes.calls,
      nominations:dirRes.nominations.map(n=>({coin:n.coin,score:n.score,dir:n.dir,reason:n.reason})),
      learning_fed:dirRes.learning_fed,judgments_fed:dirRes.judgments_fed,bill_fed:dirRes.bill_fed});
    log('DIRECTIONS universe',universe.length,'scanned',scanned.length,'batches',dirRes.batches,'failed',dirRes.failed,JSON.stringify(dirs),
      'nominations',dirRes.nominations.map(n=>n.coin+':'+n.dir+':'+n.score).join(','));
    // Finalists are Bishop's own nominations, full checklist next.
    // Dec16 freq: enrich ALL nominations, exclude pending/open coins, then
    // alignment-first select (any align>=3 judged + best long/short).
    const noms=dirRes.nominations.filter(n=>n.dir!=='UNJUDGED'&&!state.pending[n.coin]&&!state.open[n.coin]);
    const excluded=dirRes.nominations.filter(n=>state.pending[n.coin]||state.open[n.coin]).map(n=>n.coin);
    if(excluded.length)log('FINALISTS excluded pending/open coins',excluded.join(','));
    const enrichedAll=[];
    for(const f of noms){
      const tf={};
      for(const iv of ['15m','4h','1d']){tf[iv]=summarize(await candles(f.coin,iv,100));await sleep(150);}
      tf['1h']=f.h1;
      const align=['15m','1h','4h','1d'].filter(iv=>tf[iv]&&tf[iv].dir===f.dir).length;
      enrichedAll.push({coin:f.coin,mark:f.mark,dir:f.dir,score:f.score,alignment_hint:align,tf});
    }
    const enriched=selectFinalists(enrichedAll);
    log('FINALISTS alignment-first judged',enriched.map(e=>e.coin+':'+e.dir+':align'+e.alignment_hint+':score'+e.score).join(',')||'none','of nominations',enrichedAll.length);
    log('LOOP scan',scanned.length,'dirs',JSON.stringify(dirs),'finalists',enriched.map(e=>e.coin+':'+e.dir+':'+e.alignment_hint).join(','));
    let decisions=[],judgeMeta={learning_fed:0,judgments_fed:0,bill_fed:false};
    if(enriched.length){
      // Chunked so any align>=3 finalist really gets judged (prompt cap).
      for(let ci=0;ci<enriched.length;ci+=6){
        const chunk=enriched.slice(ci,ci+6);
        try{const jr=await judge(chunk);decisions.push(...jr.decisions);judgeMeta=jr;}
        catch(e){log('judge retry chunk',ci,String(e).slice(0,120));await sleep(5000);
          const jr=await judge(chunk);decisions.push(...jr.decisions);judgeMeta=jr;}
      } // judge unavailable after retry throws -> bounded slot retry, no unjudged take, slot not burned
      log('JUDGE learning_fed='+judgeMeta.learning_fed,'judgments_fed='+judgeMeta.judgments_fed,'bill_fed='+judgeMeta.bill_fed,'model='+(judgeMeta.model||'none'),'decisions',decisions.length);
    }
    let takes=0,passes=0;
    // Every finalist gets a retained judgment: missing from LLM reply = PASS.
    for(const f of enriched)if(!decisions.find(d=>d.coin===f.coin))
      decisions.push({coin:f.coin,verdict:'PASS',side:f.dir==='SHORT'?'SHORT':'LONG',method:f.dir==='SHORT'?'M6':'M1',alignment:f.alignment_hint,reason:'missing from LLM finalist reply, fail-soft PASS'});
    for(const d of decisions){
      const f=enriched.find(e=>e.coin===d.coin);const mark=f?f.mark:d.entry;
      append(LEARN,{ts:Date.now()/1000,event:'judgment',coin:d.coin,verdict:d.verdict,side:d.side,method:d.method,alignment:d.alignment,reason:d.reason,
        confluences_long:d.confluences_long||null,confluences_short:d.confluences_short||null,counter_evidence:d.counter_evidence||null,
        invalidation:d.invalidation||null,learning_fed:judgeMeta.learning_fed,judgments_fed:judgeMeta.judgments_fed,bill_fed:judgeMeta.bill_fed,model:judgeMeta.model||null});
      if(d.verdict==='TAKE'){const res=openTrade(d,mark);if(res.opened)takes++;else log('REFUSED',d.coin,res.refused);}
      else if(d.verdict==='PENDING'){const res=placePending(d,mark);if(res.pending)takes++;else log('REFUSED pending',d.coin,res.refused);}
      else passes++;
    }
    const verdicts=decisions.map(d=>d.coin+':'+d.verdict+':'+(d.method||'')+':align'+d.alignment);
    append(LEARN,{ts:Date.now()/1000,event:'loop',scanned:scanned.length,dirs,finalists:enriched.map(e=>e.coin),verdicts,takes,passes,equity:state.equity});
    log('VERDICTS',verdicts.join(',')||'none','takes',takes);
    state.loops++;state.last_slot=slot;state.slot_attempts={slot,count:0};saveState();heartbeat({scanned:scanned.length,dirs,verdicts,finalists:enriched.map(e=>e.coin)});
    log('LOOP done takes',takes,'passes',passes,'equity',state.equity,'open',Object.keys(state.open).length);
  }catch(e){if(rateLimited){state.rate_limit_until=Date.now()+5*60*1000;log('HL 429 cooldown 5m, no retry hammering');}log('LOOP ERROR attempt',state.slot_attempts?state.slot_attempts.count:'?',String(e).slice(0,240));
    append(LEARN,{ts:Date.now()/1000,event:'loop_error',slot,attempt:state.slot_attempts?state.slot_attempts.count:null,error:String(e).slice(0,240)});
    if(state.slot_attempts&&state.slot_attempts.count>=3){state.last_slot=slot;log('LOOP slot',slot,'burned after bounded retries');}
    else log('LOOP slot',slot,'NOT burned, bounded retry next minute');
    saveState();heartbeat({error:String(e).slice(0,160)});}
  loopBusy=false;
}
// synthetic gate test: BISHOP_TEST=1 node bishop_trader.js
if(process.env.BISHOP_TEST){
  loadState();
  const base={coin:'BTC',side:'LONG',method:'M1',alignment:3,entry:100,stop:99,tp:102,natural_target:102.5,signal_close:100};
  const cases=[['valid M1 align3',base,100,null],
    ['M2 killed',{...base,method:'M2'},100,'method'],
    ['M1 align2 banned Ted',{...base,alignment:2},100,'M1 needs'],
    ['M6 align2 capped',{coin:'ETH',side:'SHORT',method:'M6',alignment:2,entry:100,stop:101,tp:98,natural_target:97.5,signal_close:100},100,null],
    ['align1 banned',{...base,alignment:1},100,'under 2'],
    ['TP through supply',{...base,natural_target:101},100,'natural'],
    ['chase 0.5R',{...base,entry:100.5,tp:103.5,natural_target:104},100.5,'chase'],
    ['non-M6 pending',{...base,pending:true},99,'M6'],
    ['M6 pending valid',{coin:'ETH',side:'SHORT',method:'M6',alignment:3,entry:101,stop:102,tp:99,natural_target:98.5,signal_close:100,pending:true},100,null]];
  let ok=true;
  for(const [name,d,mark,expect] of cases){const g=gate(d,mark);
    const pass=expect===null?g===null:(g&&g.includes(expect));
    console.log(pass?'PASS':'FAIL',name,'->',g,'size',JSON.stringify(sizeFor(d)));if(!pass)ok=false;}
  state.pending={PEND:{}};state.open={OPEN:{}};
  const fin=selectFinalists([
    {coin:'A',dir:'LONG',score:5,alignment_hint:3},{coin:'B',dir:'SHORT',score:9,alignment_hint:2},
    {coin:'C',dir:'LONG',score:10,alignment_hint:1},{coin:'D',dir:'SHORT',score:4,alignment_hint:4},
    {coin:'PEND',dir:'LONG',score:10,alignment_hint:4},{coin:'OPEN',dir:'SHORT',score:10,alignment_hint:4},
    {coin:'E',dir:'LONG',score:3,alignment_hint:2}]);
  const finCoins=fin.map(f=>f.coin).join(',');
  const finPass=finCoins==='D,A,B,E,C'; // align>=3 D,A + best3 long C,E,A + best short B; pending/open excluded
  console.log(finPass?'PASS':'FAIL','alignment-first finalists ->',finCoins);if(!finPass)ok=false;
  state.pending={};state.open={};
  const learn=learningSummary();
  console.log('LEARNING learning_fed='+learn.count,'judgments_fed='+learn.judgments_fed,'bill_fed='+learn.bill_fed,'memory_md='+fs.existsSync(MEM));
  console.log(learn.text.slice(0,600));
  console.log(ok?'ALL GATE TESTS PASS':'GATE TESTS FAILED');process.exit(ok?0:1);
}

if(process.env.BISHOP_CHART_TEST){
  loadState();
  chartTake({id:'TEST-CHART',coin:'BTC',side:'LONG',method:'M1',alignment:3,entry:0,stop:0,tp:0,reason:'TEST chart pipeline only, not a take',invalidation:'test',confluences:['test confluence one','test confluence two']}).then(async f=>{
    // entry 0 geometry invalid for scale; redo with live mark geometry
    const cs=await candles('BTC','15m',5);const m=cs[cs.length-1].c;
    const f2=await chartTake({id:'TEST-CHART',coin:'BTC',side:'LONG',method:'M1',alignment:3,entry:m,stop:m*0.99,tp:m*1.02,reason:'TEST chart pipeline only, not a take',invalidation:'test invalidation',confluences:['15m/1h/4h aligned (test)','pullback held EMA21 (test)','natural target reaches 2R (test)']});
    console.log('CHART_TEST',f2);process.exit(f2?0:1);});
}
const srv=process.env.BISHOP_CHART_TEST?null:http.createServer((req,res)=>{res.writeHead(200,{'Content-Type':'application/json'});
  res.end(JSON.stringify({name:'BISHOP KNIGHT',equity:state&&state.equity,open:state&&Object.keys(state.open).length}));});
if(srv)srv.on('error',e=>{log('singleton port busy, another Bishop alive, exiting',String(e).slice(0,80));process.exit(0);});
if(srv)srv.listen(18894,'127.0.0.1',()=>{
  loadState();log('BISHOP KNIGHT online epoch1 equity',state.equity,'W'+state.wins+'/L'+state.losses,'open',Object.keys(state.open).length);
  heartbeat();checkVoiceTest();learningSummary();
  setInterval(()=>{heartbeat();checkVoiceTest();},30000);
  setInterval(()=>{if(!loopBusy)manage().catch(e=>log('manage err',String(e).slice(0,160)));},5*60*1000);
  loop(); // slot-guarded: restart does not re-judge the same 15m slot
  setInterval(()=>loop(),60000);
});
