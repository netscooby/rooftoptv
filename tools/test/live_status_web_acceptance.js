// Opt-in real single-channel diagnostics. Uses an existing capture when possible;
// releases only this page's viewer lease and never changes DVR jobs.
const {chromium}=require('playwright'),fs=require('node:fs'),assert=require('node:assert/strict');
const http=require('node:http'),{Readable}=require('node:stream');
assert(process.argv[2] && !process.argv[2].startsWith('--'), 'Pass an explicitly authorized test-server URL as the first argument');
const base=process.argv[2].replace(/\/$/,''),out=process.argv[3]||'tools/test/.work/live-status/web-baseline.json';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const get=async p=>{const r=await fetch(base+'/api/'+p);assert.ok(r.ok);return r.json();};
 const status=await get('status'),lineup=await get('lineup');
 const guide=process.argv.find(a=>a.startsWith('--guide='))?.split('=')[1]||status.sessions.find(s=>s.alive)?.guide||status.recordings[0]?.guide||lineup.find(c=>c.guide==='17.1')?.guide||lineup[0].guide;
 const report={guide,initial:{tuners:status.tuners.used,recordings:status.recordings.length},samples:[]};
 fs.mkdirSync(require('node:path').dirname(out),{recursive:true});
 let proxy=null,origin=base;
 if(process.argv.includes('--checkout')){
  proxy=http.createServer(async(req,res)=>{
   try{
    if(req.url==='/'||req.url==='/hls.min.js'){
     res.writeHead(200,{'Content-Type':req.url==='/'?'text/html':'application/javascript'});
     res.end(fs.readFileSync(req.url==='/'?'web/index.html':'web/hls.min.js'));return;
    }
    const parts=[];for await(const part of req)parts.push(part);
    const headers={...req.headers,'accept-encoding':'identity'};delete headers.host;delete headers.connection;
    const body=Buffer.concat(parts),r=await fetch(base+req.url,{method:req.method,headers,body:body.length?body:undefined});
    const h=Object.fromEntries(r.headers);for(const key of ['connection','transfer-encoding','content-encoding','content-length'])delete h[key];
    res.writeHead(r.status,h);if(r.body)Readable.fromWeb(r.body).pipe(res);else res.end();
   }catch(e){res.writeHead(502);res.end('Test proxy error');}
  });await new Promise(r=>proxy.listen(0,'127.0.0.1',r));origin='http://127.0.0.1:'+proxy.address().port;
 }
 const browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',args:['--autoplay-policy=no-user-gesture-required']});
 const page=await browser.newPage();let watches=0;page.on('request',r=>{if(new URL(r.url()).pathname.startsWith('/api/watch/'))watches++;});
 const sample=async label=>{
  const s=await page.evaluate(()=>{
   const d=hls?.latestLevelDetails||hls?.levels?.[hls.currentLevel]?.details||hls?.levels?.find(l=>l.details)?.details;
   return {position:v.currentTime,paused:v.paused,state:mainRecovery?.policy.state,ready:v.readyState,label:document.querySelector('#behind').textContent,
    range:range(),estimatedEdge:liveEdge(),behind:behindLive(),sync:hls?.liveSyncPosition,latency:hls?.latency,targetLatency:hls?.targetLatency,
    playlist:d?{edge:d.edge,age:d.age,target:d.targetduration,total:d.totalduration,startSN:d.startSN,endSN:d.endSN,live:d.live,type:d.type}:null,
    frames:v.getVideoPlaybackQuality?.().totalVideoFrames||0};
  });report.samples.push({stage:label,at:Date.now(),...s});fs.writeFileSync(out,JSON.stringify(report,null,2));return s;
 };
 try{
  await page.addInitScript(()=>localStorage.setItem('webStartup','guide'));
  await page.goto(origin+'/');await page.waitForFunction(()=>channels.length>0);
  await page.evaluate(g=>watchChannel(g),guide);
  await page.waitForFunction(()=>v.readyState>=2&&mainRecovery?.policy.state==='PLAYING',{},{timeout:90000});
  for(let i=0;i<25;i++){await sample('startup '+i);await sleep(1000);}
  for(let i=0;i<8;i++){
   await sample('before Live '+i);await page.evaluate(()=>document.querySelector('#golive').click());
   for(let t=0;t<4;t++){await sleep(1000);await sample('after Live '+i+' '+t);}
  }
  // A cold start can already be closer to the edge than the normal sync point.
  // Wait through that lead before checking twelve seconds of added timeshift.
  const lead=await page.evaluate(()=>typeof livePosition==='function'?Math.max(0,v.currentTime-(livePosition()??v.currentTime)):0);
  await sample('before pause');await page.evaluate(()=>v.pause());await sleep(12000+lead*1000);await sample('paused');
  await page.evaluate(()=>skip(-15));await sample('rewound paused');
  await page.evaluate(()=>document.querySelector('#golive').click());await sleep(3000);await sample('final Live');
  report.watches=watches;
  if(process.argv.includes('--verify')){
   const liveSamples=report.samples.filter(s=>s.stage.startsWith('startup')||s.stage.startsWith('after Live')||s.stage==='final Live');
   assert.ok(liveSamples.every(s=>s.label==='LIVE'&&s.behind<8),'Normal startup/repeated Live must remain LIVE');
   assert.ok(report.samples.find(s=>s.stage==='paused').behind>=10,'Pause must accumulate delay');
   assert.ok(report.samples.find(s=>s.stage==='rewound paused').behind>=25,'Rewind must add actual delay');
   assert.equal(watches,1,'Live actions must not reacquire a stream');report.passed=true;
  }
  console.log(JSON.stringify({guide,watches,labels:[...new Set(report.samples.map(s=>s.label))],behindRange:[Math.min(...report.samples.filter(s=>!s.paused).map(s=>s.behind)),Math.max(...report.samples.filter(s=>!s.paused).map(s=>s.behind))],samples:report.samples.length}));
  const hold=Number(process.argv.find(a=>a.startsWith('--hold='))?.split('=')[1]||0);if(hold)await sleep(hold*1000);
 }finally{
  await page.evaluate(()=>stopPlayback()).catch(()=>{});await browser.close();if(proxy){proxy.closeAllConnections();await new Promise(r=>proxy.close(r));}await sleep(1000);
  const after=await get('status');report.after={tuners:after.tuners.used,sessions:after.sessions.length,recordings:after.recordings.length};
  fs.writeFileSync(out,JSON.stringify(report,null,2));
 }
})().catch(e=>{console.error(e);process.exitCode=1;});
