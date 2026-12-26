// Exercise the actual recording-player code with media events and a controlled
// network. Offline: no browser, tuner, installed server or real media required.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const html = fs.readFileSync(path.join(__dirname, '../../web/index.html'), 'utf8');
for (const match of html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)) new vm.Script(match[1]);
const section = html.split('// ---- recordings playback (same player, VOD-style playlist) ----')[1].split('// ---- timeshift:')[0];
const video = new EventTarget();
Object.assign(video, {paused:true, ended:false, seeking:false, readyState:0, currentTime:0,
  muted:true, removeAttribute() {}, load() { this.dispatchEvent(new Event('emptied')); }});
const requests = [], timers = new Map();
let nextTimer = 0, holdPing = null, pendingPing = null;
const context = vm.createContext({
  v:video, msg:{style:{}}, MV:{on:false}, document:{body:{classList:{add(){}, remove(){}}}},
  recsLayer:{}, popLayer(){}, mvExit(){}, teardown(){video.load();}, saveRecLocation(){}, startCommercialPlayback(){}, resetCommercialPlayback(){},
  play(url, options){context.lastPlay = options;}, updateNow(){}, updateRecBtn(){},
  setViewMode(){}, refreshGuide(){}, loadDvr(){}, openRecs(){}, playbackView:'theater',
  q:() => '?sid=fixture',
  api:async (url, method) => {
    requests.push({url, method});
    if (holdPing && url.startsWith('rping/')) { pendingPing = holdPing; holdPing = null; await pendingPing; }
    return {};
  },
  setInterval(fn){const id=++nextTimer; timers.set(id,fn); return id;},
  clearInterval(id){timers.delete(id);}
});
vm.runInContext("let playMode='live', recItem=null, recPing=null, hls=null, recPlaying=false, recReport=Promise.resolve();\n" + section, context);
const run = code => vm.runInContext(code, context);
const flush = () => run('recReport');
const event = name => video.dispatchEvent(new Event(name));
const tick = () => [...timers.values()].forEach(fn=>fn());
const pingCount = () => requests.filter(r=>r.url.startsWith('rping/')).length;
const item = {id:'gunfight', dur:600, pos:0, url:'/fixture.m3u8'};
(async () => {
  context.item=item;
  // Opening a recording, waiting for data, or autoplay denial is not playback.
  run('playRecording(item, true)'); tick(); event('waiting'); tick(); await flush();
  assert.equal(requests.length,0);
  event('playing'); tick(); await flush(); // A stale event while paused is ignored.
  assert.equal(requests.length,0);
  video.paused=false; video.readyState=4; event('playing'); await flush();
  assert.equal(pingCount(),1); tick(); await flush(); assert.equal(pingCount(),2);
  // Pausing removes the entry and throttled/background timer ticks cannot revive it.
  video.paused=true; event('pause'); await flush();
  assert.match(requests.at(-1).url,/^rstop\/gunfight/);
  for(let i=0;i<12;i++)tick(); await flush(); assert.equal(pingCount(),2);
  video.paused=false; video.currentTime=15; event('playing'); await flush();
  assert.match(requests.at(-1).url,/pos=15$/);
  event('waiting'); await flush(); tick(); await flush();
  assert.match(requests.at(-1).url,/^rstop\//);
  event('playing'); await flush(); event('seeking'); await flush(); tick(); await flush();
  assert.match(requests.at(-1).url,/^rstop\//);
  // Delayed network completion cannot resurrect a stopped playback entry.
  let release; holdPing=new Promise(resolve=>{release=resolve;});
  event('playing'); await Promise.resolve(); video.paused=true; event('pause');
  release(); await flush(); assert.match(requests.at(-1).url,/^rstop\//);
  video.paused=false; event('playing'); await flush(); context.lastPlay.onFatal(); await flush();
  const before=pingCount(); tick(); await flush(); assert.equal(pingCount(),before);
  await run('exitRec(false)'); await flush();
  assert.equal(timers.size,0); assert.match(requests.at(-1).url,/^rstop\//);
  // A new recording which never plays does not generate a final phantom ping.
  video.paused=true; video.currentTime=0; run('playRecording(item, true)');
  await run('exitRec(false)'); await flush(); assert.equal(pingCount(),before+1); // Previous exit saved position 15.
  assert.equal(timers.size,0);
  console.log('PASS recording activity: startup/autoplay denial, playing, pause, background ticks, resume, buffering, seeking, delayed heartbeat ordering, fatal error and exit; full inline script syntax');
})().catch(error=>{console.error(error);process.exitCode=1;});
