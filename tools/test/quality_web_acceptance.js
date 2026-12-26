// Real broadcast acceptance against the disposable quality_fixture.py service only.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const output=process.env.QUALITY_OUTPUT||'tools/test/.work/quality-evidence/web-acceptance.json';
const base=process.env.QUALITY_BASE||'http://127.0.0.1:18886';
const report={events:[],timings:[]};
const targetChannel=process.env.QUALITY_CHANNEL||'11.1';
const ownPhysical=p=>(p.resources||[]).filter(r=>r.active&&r.channel===targetChannel).length;
const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function waitFor(fn,label,seconds=60){const end=Date.now()+seconds*1000;while(Date.now()<end){if(await fn())return;await pause(250);}throw new Error('Timed out: '+label);}
async function api(path,body){const r=await fetch(base+path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});const data=await r.json();assert.ok(r.ok,JSON.stringify(data));return data;}
function save(){fs.writeFileSync(output,JSON.stringify(report,null,2));}
function note(message,detail){report.events.push({at:new Date().toISOString(),message,detail});save();console.log('PASS '+message+(detail?' '+JSON.stringify(detail):''));}
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.BROWSER_EXE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true,args:['--autoplay-policy=no-user-gesture-required','--disable-background-networking']});
 let recording=null;const pages=[];
 async function page(mode='auto'){
  const context=await browser.newContext();await context.addInitScript(mode=>{localStorage.setItem('playbackQuality',mode)},mode);
  const p=await context.newPage();pages.push(p);p.on('pageerror',e=>report.events.push({error:e.message}));
  await p.goto(base);await p.waitForFunction(()=>typeof tune==='function');return p;
 }
 async function tune(p,channel=targetChannel){
  await p.evaluate(channel=>{window.qualityFirst=null;window.qualityStart=performance.now();v.requestVideoFrameCallback(()=>qualityFirst=performance.now()-qualityStart);tune(channel);setViewMode('theater');},channel);
  await p.waitForFunction(()=>qualityFirst!==null,{},{timeout:30000});
  return p.evaluate(()=>qualityFirst);
 }
 async function stop(p){await p.evaluate(()=>teardown(true));await waitFor(async()=>!(await api('/api/status')).sessions.length,'last live capture stopped',20);}
 async function mode(p,name){await p.evaluate(()=>showBar());await p.locator('#quality').click();await p.getByRole('button',{name:new RegExp('^'+name+'(?: .*|$)')}).click();}
 async function level(p){return p.evaluate(()=>hls?.levels?.[hls.currentLevel]?.height||v.videoHeight);}
 async function identity(p){return p.evaluate(()=>({generation:mainRecovery.session.generation,lease:mainRecovery.session.lease_id,playlist:mainRecovery.url}));}
 try{
  if(!(await api('/api/config')).path.endsWith('/acceptance/config.json'))throw Error('Disposable fixture required');
  let p=await page(process.env.QUALITY_RECORD_FIRST_ONLY ? 'low' : 'auto');
  if (!process.env.QUALITY_RECORD_FIRST_ONLY) {
  for(const adaptive of [0,4]){
   await api('/api/config',{playback_rendition_limit:adaptive});
   const first=await tune(p);report.timings.push({adaptive,kind:'cold',ms:first});
   const warm=await page();report.timings.push({adaptive,kind:'warm',ms:await tune(warm)});
   await warm.evaluate(()=>teardown(true));await warm.close();
   await stop(p);
  }
  note('cold/warm first frames measured',report.timings);
  await api('/api/config',{playback_rendition_limit:4});
  await p.close();p=await page('low');await tune(p);
  await p.waitForFunction(()=>hls?.levels?.length===3,{},{timeout:20000});
  await waitFor(async()=>await level(p)===480,'manual Low actual rendition',35);
  const original=await identity(p);
  const now=Date.now()/1000;
  recording=(await api('/api/dvr/record',{guide:targetChannel,ps:now,pe:now+420,t:'Quality acceptance live-first',now:true})).item;
  assert.ok(recording?.id,'DVR response item');
  await waitFor(async()=>(await api('/api/status')).recordings.length===1,'recording started');
  const second=await page('highest');await tune(second);
  await waitFor(async()=>await level(second)>480,'unrestricted Highest viewer');
  let state=await api('/api/status');assert.equal(state.tuners.used,1);assert.equal(state.playbacks.length,2);
  const physical=await api('/__physical_tuners');assert.equal(ownPhysical(physical),1);note('Low viewer starts DVR; second viewer Highest; one physical tuner',physical);
  const bytesBefore=state.recordings[0].bytes;
  const secondIdentity=await identity(second);
  await mode(p,'Automatic');
  await waitFor(async()=>await level(p)>480,'Auto rises on unrestricted link',90);
  const cdp=await p.context().newCDPSession(p);await cdp.send('Network.enable');
  await cdp.send('Network.emulateNetworkConditions',{offline:false,latency:80,downloadThroughput:200000,uploadThroughput:100000});
  await waitFor(async()=>await level(p)===480,'Auto steps down on 1.6 Mbps link',100);
  assert.ok(await level(second)>480);
  assert.deepEqual(await identity(second),secondIdentity);
  assert.equal((await identity(p)).lease,original.lease);
  note('Auto bandwidth drop affects only constrained viewer');
  await cdp.send('Network.emulateNetworkConditions',{offline:false,latency:0,downloadThroughput:-1,uploadThroughput:-1});
  await waitFor(async()=>await level(p)>480,'Auto steps back up after bandwidth recovery',140);
  note('Auto recovers to Highest without a new viewer attachment');
  await mode(p,'Low');await waitFor(async()=>await level(p)===480,'manual Low after recovery',45);
  await pause(8000);assert.equal(await level(p),480);
  const rewind=await p.evaluate(()=>{v.currentTime=Math.max(v.seekable.start(0)+2,v.currentTime-12);return {position:v.currentTime,lease:mainRecovery.session.lease_id};});
  await mode(p,'Highest');
  const immediately=await p.evaluate(()=>({position:v.currentTime,lease:mainRecovery.session.lease_id}));
  assert.equal(immediately.lease,rewind.lease);assert.ok(Math.abs(immediately.position-rewind.position)<2);
  await waitFor(async()=>await level(p)>480,'manual Highest while rewound',45);
  assert.ok(await level(second)>480);assert.deepEqual(await identity(second),secondIdentity);
  state=await api('/api/status');assert.equal(state.tuners.used,1);assert.ok(state.recordings[0].bytes>bytesBefore);
  note('manual selection holds and switches on rewound timeline; other viewer/DVR continue');
  await api('/api/dvr/cancel/'+recording.id,{});
  await waitFor(async()=>!(await api('/api/status')).recordings.length,'live-first recording finalized',45);
  report.liveFirstRecording=recording.id;recording=null;
  await second.evaluate(()=>teardown(true));await second.close();await stop(p);
  }
  const now2=Date.now()/1000;
  recording=(await api('/api/dvr/record',{guide:targetChannel,ps:now2,pe:now2+120,t:'Quality acceptance recording-first',now:true})).item;
  await pause(10000);await tune(p);await p.waitForFunction(()=>hls?.levels?.length===3,{},{timeout:20000});
  await mode(p,'Low');await waitFor(async()=>await level(p)===480,'Low joins recording-first capture',45);
  const joined=await page('highest');await tune(joined);await waitFor(async()=>await level(joined)>480,'Highest joins recording-first capture',30);
  state=await api('/api/status');assert.equal(state.tuners.used,1);assert.equal(state.playbacks.length,2);
  const physical2=await api('/__physical_tuners');assert.equal(ownPhysical(physical2),1);note('Low and Highest join recording already in progress with one physical tuner',physical2);
  await p.evaluate(()=>teardown(true));await joined.evaluate(()=>teardown(true));await joined.close();
  state=await api('/api/status');assert.equal(state.playbacks.length,0);assert.equal(state.recordings.length,1);
  const b=state.recordings[0].bytes;await waitFor(async()=>(await api('/api/status')).recordings[0].bytes>b,'DVR bytes advance beyond Status cache',25);
  await api('/api/dvr/cancel/'+recording.id,{});
  await waitFor(async()=>!(await api('/api/status')).recordings.length,'recording-first finalized',40);
  report.recordFirstRecording=recording.id;recording=null;
  await waitFor(async()=>(await api('/api/status')).tuners.used===0,'all test tuners released',20);
  report.diagnostics=await p.evaluate(()=>playbackQualityDiagnostics());
  report.completed=true;save();note('DVR grows with no viewers and releases tuner after completion',await api('/__physical_tuners'));
 }finally{
  if(recording) await api('/api/dvr/cancel/'+recording.id,{}).catch(()=>{});
  for(const p of pages){if(!p.isClosed())await p.evaluate(()=>teardown(true)).catch(()=>{});}
  save();await browser.close();
 }
})().catch(e=>{report.failure=e.stack;save();console.error(e);process.exitCode=1;});
