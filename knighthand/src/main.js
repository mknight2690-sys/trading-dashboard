// KnightHand - Bill & Ted Polymarket trader. Electron app reading the
// Polymarket trader state files live; pause/voice/autostart controls write
// the same files the trader reads. Polymarket Paper + Live only.
const { app, BrowserWindow, Tray, Menu, ipcMain, nativeImage, shell } = require('electron');
const fs = require('fs'); const path = require('path'); const os = require('os');
const { spawn, spawnSync } = require('child_process');
/* Trader dir resolution: env override first; packaged builds seed the
   bundled polymarket-trader (extraResources) into userData so state/config
   are writable (app bundle / Program Files are not), refreshing code files
   on upgrade but preserving config + state; dev runs use the sibling
   ../polymarket-trader checkout. */
function resolveTraderDir() {
  if (process.env.KNIGHTHAND_TRADER_DIR) return process.env.KNIGHTHAND_TRADER_DIR;
  if (!app.isPackaged) return path.join(__dirname, '..', '..', 'polymarket-trader');
  const bundled = path.join(process.resourcesPath, 'polymarket-trader');
  const dir = path.join(app.getPath('userData'), 'trader');
  try {
    if (!fs.existsSync(path.join(dir, 'engine.py'))) {
      fs.cpSync(bundled, dir, { recursive: true });
    } else {
      for (const f of fs.readdirSync(bundled)) {
        if (/\.(py|txt|md)$/.test(f))
          fs.copyFileSync(path.join(bundled, f), path.join(dir, f));
      }
      /* TICKWISE-INSTALLER-IDENTICAL-1057: existing installs must not keep
         a pre-1.8.0 calibrated config. If config lacks NOV28_SETTINGS
         tuned3 or still carries tickwise_calibrated_dec27, back it up and
         install the bundled identical paper config. */
      let _cfgOk = false;
      try { const _c = JSON.parse(fs.readFileSync(
          path.join(dir, 'config.json'), 'utf8').replace(/^\uFEFF/, ''));
        _cfgOk = !!(_c.NOV28_SETTINGS &&
          _c.NOV28_SETTINGS.logic ===
            'tuned3_fav3_mid3_dirt3_weed_midcash80_20261222' &&
          !_c.tickwise_calibrated_dec27);
      } catch (e) {}
      if (!_cfgOk) {
        try { fs.copyFileSync(path.join(dir, 'config.json'),
          path.join(dir, 'config.json.bak_pre_1.8.0')); } catch (e) {}
        fs.copyFileSync(path.join(bundled, 'config.json'),
          path.join(dir, 'config.json'));
      }
    }
  } catch (e) { /* fall through: app still shows bars, trader folder may be empty */ }
  return dir;
}
const TRADER = resolveTraderDir();
const ICON = path.join(__dirname, '..', 'assets',
  process.platform === 'win32' ? 'icon.ico' : 'icon.png');
const TRAYICON = path.join(__dirname, '..', 'assets', 'tray.png');
let win = null, tray = null, last = null, quitting = false, barsCache = null;
const barHist = {};
/* Tickwise bars: app-side live feed all 7 coins (trader only writes near-edge
   candidates, which left most coins stuck on "waiting"). Gamma outcomePrices
   = up/down mids; ring history gives sparkline + flips + shape. */
async function fetchBars(){
  const coins=['btc','eth','sol','xrp','doge','bnb','hype'];
  const win5=Math.floor(Date.now()/1000/300)*300;
  try{
    const rows=await Promise.all(coins.map(async c=>{
      try{
        const r=await fetchT(`https://gamma-api.polymarket.com/events?slug=${c}-updown-5m-${win5}`,{},2500);
        if(!r.ok)return null;const ev=(await r.json())[0];if(!ev||!ev.markets||!ev.markets[0])return null;
        const m=ev.markets[0];const prices=JSON.parse(m.outcomePrices||'[0.5,0.5]');
        const upMid=Number(prices[0]),downMid=Number(prices[1]);
        const key=c+':'+win5;barHist[key]=barHist[key]||[];
        const h=barHist[key];if(!h.length||h[h.length-1]!==upMid)h.push(upMid);
        if(h.length>120)h.shift();
        let flips=0;for(let i=1;i<h.length;i++)if((h[i-1]-0.5)*(h[i]-0.5)<0)flips++;
        const favUp=upMid*100;
        const shape=flips>=4?'flippy':favUp>=85?'steady strong':favUp>=65?'steady lean':
          favUp<=15?'steady strong down':favUp<=35?'leaning down':'contested';
        return {coin:c,window:win5,upMid,downMid,favUp,shape,flips,hist:h.slice(-40),
          tokens:(()=>{try{return JSON.parse(m.clobTokenIds||'[]')}catch(e){return[]}})(),
          upAsk:m.bestAsk!=null?Number(m.bestAsk):null,
          downAsk:m.bestBid!=null?Number((1-Number(m.bestBid)).toFixed(3)):null};
      }catch(e){return null;}
    }));
    const good=rows.filter(Boolean);
    if(good.length)barsCache={ts:Date.now()/1000,window:win5,
      tau:win5+300-Date.now()/1000,markets:good};
    Object.keys(barHist).forEach(k=>{if(!k.endsWith(':'+win5))delete barHist[k];});
  }catch(e){}
}
fetchBars(); setInterval(fetchBars,1500);

if (!app.requestSingleInstanceLock()) app.quit();
app.on('second-instance', () => { if (win) { win.show(); win.focus(); } });
/* Last-good cache: trader rewrites state files every ~1-2s non-atomically;
   a partial read must never flicker the app to stale/flat/empty. */
const _jsonCache={},_jsonlCache={},_logCache={};
function readJson(name) { try { const v=JSON.parse(fs.readFileSync(path.join(TRADER, name), 'utf8').replace(/^\uFEFF/, ''));
    _jsonCache[name]=v; return v; } catch (e) { return _jsonCache[name] ?? null; } }
function tailJsonl(name, n) {
  try { const lines = fs.readFileSync(path.join(TRADER, name), 'utf8').trim().split(/\r?\n/).slice(-n);
    const v=lines.map(l => { try { return JSON.parse(l); } catch (e) { return null; } }).filter(Boolean);
    if(v.length)_jsonlCache[name]=v; return v.length?v:(_jsonlCache[name]||[]);
  } catch (e) { return _jsonlCache[name] || []; }
}
function tailLog(name, maxBytes=65536, n=140, dir=TRADER) {
  try { const p=path.join(dir,name), fd=fs.openSync(p,'r'),
    size=fs.fstatSync(fd).size, len=Math.min(size,maxBytes), buf=Buffer.alloc(len);
    fs.readSync(fd,buf,0,len,size-len); fs.closeSync(fd);
    const v=buf.toString('utf8').split(/\r?\n/).filter(Boolean).slice(-n);
    if(v.length)_logCache[dir+name]=v; return v.length?v:(_logCache[dir+name]||[]);
  } catch(e){ return _logCache[dir+name] || []; }
}
/* Code stream: Polymarket trader log; SETTLE-WAIT spam collapsed to the
   latest line per coin/window so fills/winners stay visible. */
function codeStream(){
  const trader=tailLog('agent.log',65536,160);
  const seenWait=new Set(),kept=[];
  for(let i=trader.length-1;i>=0;i--){const l=trader[i];
    const m=l.match(/SETTLE-WAIT (\w+) (\w+) window=(\d+)/);
    if(m){const k=m[1]+m[2]+m[3];if(seenWait.has(k))continue;seenWait.add(k);}
    kept.unshift(l);}
  return kept.slice(-140);
}

/* ---- Low-latency streaming: Polymarket CLOB WS (price_change), fast IPC
   throttled to animation-frame cadence; fs.watch for trader files. ---- */
let fastTimer=null,lastFeedTs=null,polyWs=null,polyWsWindow=null;
function fastPush(){
  if(fastTimer)return;
  fastTimer=setTimeout(()=>{fastTimer=null;
    if(win&&!win.isDestroyed())win.webContents.send('fast',
      {sentAt:Date.now(),feedTs:lastFeedTs,bars:barsCache});
  },16);
}
function connectPolyWs(){
  if(!barsCache||polyWsWindow===barsCache.window)return;
  const ids=[];const byToken={};
  (barsCache.markets||[]).forEach(mk=>(mk.tokens||[]).forEach((t,i)=>{
    ids.push(t);byToken[t]={coin:mk.coin,side:i===0?'up':'down'};}));
  if(!ids.length)return;
  try{if(polyWs)polyWs.close();}catch(e){}
  polyWsWindow=barsCache.window;
  try{polyWs=new WebSocket('wss://ws-subscriptions-clob.polymarket.com/ws/market');}catch(e){return;}
  polyWs.onopen=()=>{try{polyWs.send(JSON.stringify({assets_ids:ids,type:'market'}));}catch(e){}};
  polyWs.onmessage=ev=>{
    let msgs;try{msgs=JSON.parse(ev.data);}catch(e){return;}
    if(!Array.isArray(msgs))msgs=[msgs];
    let dirty=false;
    msgs.forEach(msg=>{
      if(msg.timestamp){const t=Number(msg.timestamp);lastFeedTs=t>1e12?t:t*1000;}
      const changes=msg.price_changes||(msg.asset_id?[msg]:[]);
      changes.forEach(ch=>{
        const meta=byToken[ch.asset_id];if(!meta||!barsCache)return;
        const mk=barsCache.markets.find(x=>x.coin===meta.coin);if(!mk)return;
        const bid=ch.best_bid!=null?Number(ch.best_bid):null;
        const ask=ch.best_ask!=null?Number(ch.best_ask):null;
        if(meta.side==='up'){if(ask!=null)mk.upAsk=ask;
          if(bid!=null&&ask!=null){mk.upMid=(bid+ask)/2;mk.favUp=mk.upMid*100;}}
        else{if(ask!=null)mk.downAsk=ask;}
        dirty=true;});
    });
    if(dirty&&barsCache){barsCache.ts=Date.now()/1000;fastPush();}
  };
  polyWs.onclose=()=>{polyWsWindow=null;setTimeout(connectPolyWs,2000);};
  polyWs.onerror=()=>{try{polyWs.close();}catch(e){}};
}
setInterval(connectPolyWs,3000);
try{let watchTimer=null;
  fs.watch(TRADER,(ev,name)=>{
    if(!/bill_|agent\.log|knighthand_|config\.json/.test(name||''))return;
    if(watchTimer)return;
    watchTimer=setTimeout(()=>{watchTimer=null;push();},30);
  });}catch(e){}

function snapshot() {
  const hb = readJson('heartbeat.json'), watch = readJson('bill_watch.json'),
    cand = readJson('bill_candidates.json'), learn = readJson('bill_learning.json'),
    cfg = readJson('config.json') || {},
    pause = readJson('knighthand_pause.json') || {}, owner = readJson('knighthand_owner.json') || {};
  const alerts = tailJsonl('bill_alerts.jsonl', 320);
  const st = readJson('bill_paper_state.json');
  const hbEff = hb || (st && { ts: null, bank: st.bank ?? st.equity, cash: st.cash,
    wins: st.wins, losses: st.losses, open: Object.keys(st.open || {}).length, scans: null });
  const settled = alerts.filter(a => (a.event === 'settled' || a.event === 'settle_correction') && a.bank != null);
  return { now: Date.now() / 1000, host: os.hostname(), traderDir: TRADER, hb: hbEff, watch, cand,
    learn: learn && { probation: learn.probation, disabled_tiers: learn.disabled_tiers,
      adjustments: learn.adjustments, stats: learn.stats, updated_ts: learn.updated_ts },
    cfg: { paper: true, live_enabled: false, /* INSTALLER-AUTO-1541 paper-default live fenced */
      paper_bank_usd: cfg.paper_bank_usd, voice: cfg.voice, sound: cfg.sound,
      stake_pct: cfg.stake_pct, live_stake_cap: cfg.live_stake_cap_usd },
    paused: !!pause.paused, owner,
    /* Paper tab = paper book only; Live tab = live book only. Alerts carry
       an explicit paper flag from the trader. */
    feed: alerts.filter(a => a.paper !== false).slice(-60).reverse(),
    liveFeed: alerts.filter(a => a.paper === false).slice(-60).reverse(),
    bankSeries: settled.slice(-120).map(a => ({ ts: a.ts, bank: a.bank, won: a.won, coin: a.coin })),
    autostart: autostartOn(),
    bars: barsCache, codeStream: codeStream(),
    feedKey: alerts.filter(a=>['fill','settled','settle_correction'].includes(a.event))
      .slice(-40).map(a=>a.ts+':'+a.event+':'+(a.bank??'')).join('/') };
}
function trayMenu() {
  const s = last || {}; const hb = s.hb || {};
  const bank = hb.bank != null ? `$${Number(hb.bank).toFixed(2)}` : '$—';
  return Menu.buildFromTemplate([
    { label: `♟ KnightHand — Bank ${bank}`, enabled: false },
    { label: `W${hb.wins ?? '—'} / L${hb.losses ?? '—'} · ${hb.open ?? 0} open · ${s.paused ? 'PAUSED' : 'TRADING'}`, enabled: false },
    { label: `Mode: ${s.cfg && s.cfg.live_enabled ? (s.watch && s.watch.live_blocked ? 'LIVE BLOCKED (no credentials)' : 'LIVE ENABLED') : 'PAPER'}`, enabled: false },
    { type: 'separator' },
    { label: 'Open KnightHand', click: () => { win && (win.show(), win.focus()); } },
    { label: s.paused ? '▶ Resume trading' : '⏸ Pause new fills', click: () => setPaused(!s.paused) },
    { label: 'Open trader folder', click: () => shell.openPath(TRADER) },
    { type: 'separator' },
    { label: 'Quit KnightHand (trader keeps running)', click: () => { quitting = true; app.quit(); } },
  ]);
}
function setPaused(p) {
  fs.writeFileSync(path.join(TRADER, 'knighthand_pause.json'),
    JSON.stringify({ paused: p, ts: Date.now() / 1000, by: 'KnightHand app' }, null, 1));
  push();
}
let _trayKey='';
function push() {
  try{ last = snapshot(); }catch(e){ if(!last)return; }
  if (win && !win.isDestroyed()) win.webContents.send('state', last);
  if (tray) { const hb = last.hb || {};
    /* Rebuilding the tray menu q500ms made it unclickable; only on change. */
    const key=[hb.bank,hb.wins,hb.losses,hb.open,last.paused,
      last.cfg&&last.cfg.live_enabled,last.watch&&last.watch.live_blocked].join('/');
    if(key!==_trayKey){_trayKey=key;
      tray.setToolTip(`KnightHand — Bank $${Number(hb.bank || 0).toFixed(2)} · W${hb.wins ?? 0}/L${hb.losses ?? 0} · ${hb.open ?? 0} open${last.paused ? ' · PAUSED' : ''}`);
      tray.setContextMenu(trayMenu()); } }
}
function createWindow() {
  win = new BrowserWindow({ width: 1440, height: 920, minWidth: 1024, minHeight: 680,
    backgroundColor: '#071126', icon: ICON, title: 'KnightHand — Bill & Ted Poly Trader',
    autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false } });
  win.loadFile(path.join(__dirname, 'index.html'), { hash: process.env.KNIGHTHAND_TAB ? 'tab-' + process.env.KNIGHTHAND_TAB : '' });
  win.on('close', e => { if (!quitting) { e.preventDefault(); win.hide(); } }); // close = to tray
  win.webContents.on('did-finish-load', () => { push();
    if (process.env.KNIGHTHAND_SHOT_ALL) setTimeout(async () => {
      const dir=process.env.KNIGHTHAND_SHOT_ALL;
      try{fs.mkdirSync(dir,{recursive:true});}catch(e){}
      const tabs=[['poly','paper'],['poly','live']];
      const audit={};
      for(const [t,sub] of tabs){
        await win.webContents.executeJavaScript(
          `document.querySelector('[data-tab="${t}"]').click();
           document.querySelector('[data-sub="${sub}"]').click(); window.scrollTo(0,0);`);
        await new Promise(r=>setTimeout(r,3500));
        const img=await win.webContents.capturePage();
        fs.writeFileSync(path.join(dir,`audit_${t}_${sub}.png`),img.toPNG());
        audit[t+'-'+sub]=await win.webContents.executeJavaScript(`(()=>{const g=id=>{const e=document.getElementById(id);return e?e.innerText.slice(0,400):null};
          return {bank:g('bank'),wl:g('wl'),tau:g('tau'),hb:g('hbAge'),latency:g('latencyBadge'),
          feed:(g('feed')||'').slice(0,300),open:g('openList'),
          liveBank:g('live-bank'),liveStrip:g('liveStrip'),streamTail:(g('codeStream')||'').slice(-300)};})()`);
      }
      await win.webContents.executeJavaScript(
        `document.querySelector('[data-tab="poly"]').click();
         document.querySelector('[data-sub="paper"]').click(); window.scrollTo(0,0);`);
      fs.writeFileSync(path.join(dir,'audit_dom.json'),JSON.stringify(audit,null,1));
    }, 7000);
    if (process.env.KNIGHTHAND_SHOT) setTimeout(async () => {
      if (process.env.KNIGHTHAND_TAB) await win.webContents.executeJavaScript(
        `document.querySelector('[data-tab="${process.env.KNIGHTHAND_TAB.split('-')[0]}"]').click();
         document.querySelector('[data-sub="${process.env.KNIGHTHAND_TAB.split('-')[1]||'paper'}"]').click();`);
      await new Promise(r=>setTimeout(r,2500));
      if (process.env.KNIGHTHAND_SCROLL) await win.webContents.executeJavaScript(
        `window.scrollTo(0, document.body.scrollHeight)`), await new Promise(r=>setTimeout(r,800));
      const img = await win.webContents.capturePage();
      fs.writeFileSync(process.env.KNIGHTHAND_SHOT, img.toPNG());
      if (process.env.KNIGHTHAND_SHOT2) { await new Promise(r=>setTimeout(r,12000));
        const img2 = await win.webContents.capturePage();
        fs.writeFileSync(process.env.KNIGHTHAND_SHOT2, img2.toPNG()); }
      quitting = true; app.quit();
    }, 6000); });
}
/* ---- Trader spawn: OPT-IN ONLY. Fresh installs are viewer-only and must
   never auto-spawn a trader (surprise second trader = double-trade risk).
   Spawn only with explicit opt-in: KNIGHTHAND_TRADER=1 env, or
   "trader_autostart": true in trader config.json. KNIGHTHAND_NO_TRADER=1
   hard-disables even then. Existing trader hosts keep behavior via that
   opt-in in their own env/config. Fresh heartbeat = a trader already owns
   the book: never spawn a second one. KNIGHTHAND_PYTHON pins interpreter. ---- */
function traderOptIn() {
  if (process.env.KNIGHTHAND_NO_TRADER) return false;
  if (process.env.KNIGHTHAND_TRADER === '1') return true;
  try { return JSON.parse(fs.readFileSync(path.join(TRADER, 'config.json'), 'utf8')
    .replace(/^\uFEFF/, '')).trader_autostart === true; } catch (e) { return false; }
}
let lastSpawnTry = 0;
function traderLog(m) {
  try { fs.appendFileSync(path.join(TRADER, 'knighthand_launch.log'),
    new Date().toISOString() + ' ' + m + '\n'); } catch (e) {}
}
function findPython() {
  const cands = process.env.KNIGHTHAND_PYTHON ? [process.env.KNIGHTHAND_PYTHON]
    : process.platform === 'win32' ? ['pyw', 'pythonw', 'py', 'python']
    : ['python3', 'python'];
  for (const c of cands) {
    try { const r = spawnSync(c, ['--version'], { timeout: 5000 });
      if (r.status === 0) return c; } catch (e) {}
  }
  return null;
}
function ensureTrader() {
  if (!traderOptIn()) return;  // viewer by default: no surprise trader
  let age = 9999;
  try { age = Date.now() / 1000 -
    Number(JSON.parse(fs.readFileSync(path.join(TRADER, 'heartbeat.json'), 'utf8')
      .replace(/^\uFEFF/, '')).ts); } catch (e) {}
  if (age < 30) return;                       // trader alive: hands off
  if (Date.now() - lastSpawnTry < 60000) return;
  lastSpawnTry = Date.now();
  const py = findPython();
  if (!py) { traderLog('no Python 3 found on PATH; trader not started ' +
    '(install Python 3 or set KNIGHTHAND_PYTHON)'); return; }
  const start = () => {
    try {
      const out = fs.openSync(path.join(TRADER, 'trader_stdout.log'), 'a');
      const child = spawn(py, [path.join(TRADER, 'engine.py')],
        { cwd: TRADER, detached: true, stdio: ['ignore', out, out],
          env: { ...process.env, KNIGHTHAND_TRADER_DIR: TRADER },
          windowsHide: true });
      child.unref();
      traderLog(`started trader pid=${child.pid} python=${py} dir=${TRADER}`);
    } catch (e) { traderLog('trader spawn failed: ' + e.message); }
  };
  const marker = path.join(TRADER, '.knighthand_deps_installed');
  if (fs.existsSync(marker)) { start(); return; }
  traderLog('first run: installing Python deps from requirements.txt');
  const pip = spawn(py, ['-m', 'pip', 'install', '--user', '-r',
    path.join(TRADER, 'requirements.txt')], { cwd: TRADER, windowsHide: true });
  let pipOut = '';
  pip.stdout.on('data', d => { pipOut += d; });
  pip.stderr.on('data', d => { pipOut += d; });
  pip.on('error', e => { traderLog('pip failed to launch: ' + e.message); start(); });
  pip.on('close', code => {
    traderLog('pip install exit=' + code + (code ? ' tail: ' + pipOut.slice(-400) : ''));
    if (code === 0) { try { fs.writeFileSync(marker, new Date().toISOString()); } catch (e) {} }
    start();
  });
}
app.whenReady().then(() => {
  app.setAppUserModelId('com.knighthand.trader');
  createWindow();
  tray = new Tray(nativeImage.createFromPath(TRAYICON).resize({ width: 32, height: 32 }));
  tray.on('click', () => { win && (win.isVisible() ? win.focus() : win.show()); });
  tray.on('double-click', () => { win && win.show(); });
  push(); setInterval(push, 500);
  ensureTrader(); setInterval(ensureTrader, 30000);
});
app.on('window-all-closed', e => e.preventDefault()); // tray resident
ipcMain.handle('pause', (e, p) => { setPaused(!!p); return true; });
ipcMain.handle('voice', (e, on) => {
  const p = path.join(TRADER, 'config.json'); const cfg = readJson('config.json') || {};
  cfg.voice = !!on; cfg.sound = !!on;
  fs.writeFileSync(p + '.tmp', JSON.stringify(cfg, null, 1)); fs.renameSync(p + '.tmp', p);
  push(); return true;
});
/* Autostart: mac/win via login items; Linux via XDG autostart desktop
   file (APPIMAGE env points at the .AppImage, execPath is a temp mount). */
function autostartFile() {
  return path.join(os.homedir(), '.config', 'autostart', 'knighthand.desktop');
}
function autostartOn() {
  if (process.platform === 'linux') return fs.existsSync(autostartFile());
  try { return app.getLoginItemSettings().openAtLogin; } catch (e) { return false; }
}
ipcMain.handle('autostart', (e, on) => {
  if (process.platform === 'linux') {
    try {
      if (on) {
        const exe = process.env.APPIMAGE || process.execPath;
        fs.mkdirSync(path.dirname(autostartFile()), { recursive: true });
        fs.writeFileSync(autostartFile(),
          '[Desktop Entry]\nType=Application\nName=KnightHand\n' +
          'Exec="' + exe + '"\nX-GNOME-Autostart-enabled=true\n');
      } else fs.rmSync(autostartFile(), { force: true });
    } catch (err) { traderLog('autostart failed: ' + err.message); }
  } else {
    app.setLoginItemSettings({ openAtLogin: !!on, path: process.execPath,
      args: app.isPackaged ? [] : [path.join(__dirname, '..')] });
  }
  push(); return true;
});
ipcMain.handle('openFolder', () => shell.openPath(TRADER));
/* Mode select: writes the same config keys the trader reads. Live is the
   shipped default; selecting Paper sets live_enabled=false + paper=true. */
ipcMain.handle('mode', (e, live) => {
  const p = path.join(TRADER, 'config.json'); const cfg = readJson('config.json') || {};
  cfg.live_enabled = false; cfg.paper = true; /* INSTALLER-AUTO-1541 paper-default, live fenced in installer */
  fs.writeFileSync(p + '.tmp', JSON.stringify(cfg, null, 1)); fs.renameSync(p + '.tmp', p);
  push(); return true;
});
