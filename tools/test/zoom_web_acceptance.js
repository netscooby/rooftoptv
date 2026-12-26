// Real media with the active checkout HTML and existing server API. Own viewer leases only.
const {chromium}=require('playwright'),fs=require('node:fs'),assert=require('node:assert/strict');
const http=require('node:http'),{Readable}=require('node:stream');
assert(process.argv[2] && !process.argv[2].startsWith('--'), 'Pass an explicitly authorized test-server URL as the first argument');
const base=process.argv[2].replace(/\/$/,''), out='tools/test/.work/ui-enhancements-web-real.json';
const report={events:[]}; const pause=ms=>new Promise(r=>setTimeout(r,ms));
const api=async path=>{const r=await fetch(base+'/api/'+path);assert.ok(r.ok);return r.json();};
async function wait(fn,label,seconds=120){const end=Date.now()+seconds*1000;while(Date.now()<end){if(await fn())return;await pause(400);}throw Error('Timeout '+label);}
const note=(message,data)=>{report.events.push({message,data});fs.writeFileSync(out,JSON.stringify(report,null,2));console.log('PASS '+message);};
(async()=>{
  const before=await api('status');assert.equal(before.recordings.length,0,'Run outside active DVR capture');
  const lineup=await api('lineup'),existing=before.sessions.filter(s=>s.alive).map(s=>s.guide);
  const choices=[...new Set([...existing,...['17.1','22.1','28.1','50.1','5.1','11.1'].filter(g=>lineup.some(c=>c.guide===g))])].slice(0,4);
  assert.equal(choices.length,4);assert.ok(existing.every(g=>choices.includes(g)),'Do not crowd out unrelated captures');
  const browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',args:['--autoplay-policy=no-user-gesture-required']});
  // A real loopback HTTP origin avoids Chromium treating a CDP-fulfilled LAN document
  // as a public-address-space page. This proxy changes no files on the server.
  const proxy=http.createServer(async(req,res)=>{
    try {
      if(req.url==='/' || req.url==='/hls.min.js') {
        res.writeHead(200,{'Content-Type':req.url==='/'?'text/html; charset=utf-8':'text/javascript'});
        res.end(fs.readFileSync(req.url==='/'?'web/index.html':'web/hls.min.js'));return;
      }
      const chunks=[];for await(const chunk of req)chunks.push(chunk);
      const headers={...req.headers};delete headers.host;delete headers.connection;headers['accept-encoding']='identity';
      const body=Buffer.concat(chunks),r=await fetch(base+req.url,{method:req.method,headers,body:body.length?body:undefined});
      const responseHeaders=Object.fromEntries(r.headers);delete responseHeaders['transfer-encoding'];delete responseHeaders.connection;delete responseHeaders['content-encoding'];delete responseHeaders['content-length'];
      res.writeHead(r.status,responseHeaders);if(r.body)Readable.fromWeb(r.body).pipe(res);else res.end();
    }catch(error){res.writeHead(502);res.end('Test proxy request failed');}
  });
  await new Promise(resolve=>proxy.listen(0,'127.0.0.1',resolve));
  const origin='http://127.0.0.1:'+proxy.address().port;
  const context=await browser.newContext({viewport:{width:1280,height:900}});
  await context.addInitScript(()=>{localStorage.setItem('playbackQuality','low');localStorage.setItem('webStartup','guide');});
  const page=await context.newPage();let watches=0;report.pageErrors=[];report.networkFailures=[];
  page.on('pageerror',e=>report.pageErrors.push(e.message));
  page.on('requestfailed',r=>{if(new URL(r.url()).pathname.startsWith('/api/'))report.networkFailures.push({path:new URL(r.url()).pathname,reason:r.failure()?.errorText});});
  page.on('request',r=>{if(new URL(r.url()).pathname.startsWith('/api/watch/'))watches++;});
  const sample=()=>page.evaluate(()=>MV.wins.map(w=>({guide:w.guide,position:w.video.currentTime,paused:w.video.paused,
    ready:w.video.readyState,state:w.recovery?.policy.state,range:mvSeekRange(w),frames:w.video.getVideoPlaybackQuality?.().totalVideoFrames||0})));
  try{
    await page.goto(origin+'/');await page.waitForFunction(()=>channels.length>0);
    await page.evaluate(gs=>{MV.on=true;setViewMode('theater');document.querySelector('#mv').style.display='block';gs.forEach(g=>mvAdd(g));},choices);
    await wait(async()=>{const s=await sample();return s.length===4&&s.every(x=>x.state==='PLAYING'&&x.ready>=2&&x.range&&x.range[1]-x.range[0]>=25);},'four playing tiles and measured seekable windows',150);
    const grid=await api('status'),baselineWatches=watches;
    await page.evaluate(()=>{window.zoomBaseline=MV.wins.map(w=>({owner:w.recovery,player:w.video,lease:w.recovery.session.lease_id,generation:w.recovery.session.generation}));});
    note('four real-media tiles ready',{choices,tuners:grid.tuners.used,windows:await sample()});
    for(let turn=0;turn<3;turn++){
      await page.evaluate(i=>{MV.sel=i;mvZoom(MV.wins[i]);},turn);
      await page.locator('#mv-zoom-pause').click();await pause(400);
      const start=await sample();await pause(2500);const held=await sample();
      assert.ok(Math.abs(held[turn].position-start[turn].position)<.25,'Selected tile did not pause');
      assert.ok(held.every((x,i)=>i===turn||x.position>start[i].position+1),'Another tile stopped advancing');
      await page.locator('#mv-zoom-back').click();await pause(600);const rewound=await sample();
      assert.ok(rewound[turn].position<held[turn].position-10,'Meaningful rewind unavailable');
      await page.locator('#mv-zoom-pause').click();await pause(2200);const resumed=await sample();
      assert.ok(resumed[turn].position>rewound[turn].position+1,'Rewound media did not resume');
      await page.locator('#mv-zoom-live').click();await pause(1000);const live=await sample();
      assert.ok(live[turn].range[1]-live[turn].position<12,'Go Live did not reach the live edge');
      await page.locator('#mv-zoom-back').click();await page.keyboard.press('Escape');await pause(800);
      const board=await sample();assert.ok(!await page.evaluate(()=>!!MV.zoom));
      assert.ok(board[turn].range[1]-board[turn].position<12&&!board[turn].paused,'Back did not return zoomed tile to live');
      assert.equal(watches,baselineWatches,'Zoom allocated/reacquired a stream');
      assert.ok(await page.evaluate(()=>MV.wins.every((w,i)=>w.recovery===zoomBaseline[i].owner&&w.video===zoomBaseline[i].player&&w.recovery.session.lease_id===zoomBaseline[i].lease&&w.recovery.session.generation===zoomBaseline[i].generation)));
      const status=await api('status');assert.equal(status.tuners.used,grid.tuners.used,'Zoom changed tuner allocation');
      note('real-media zoom cycle '+(turn+1),{start,held,rewound,resumed,live,board,additionalWatchRequests:watches-baselineWatches,tuners:status.tuners.used});
    }
    await page.screenshot({path:'tools/test/.work/ui-enhancements-web-grid.png'});report.passed=true;
  }finally{
    report.client=await page.evaluate(()=>({ready:document.readyState,channels:typeof channels==='undefined'?-1:channels.length,lineupError:document.querySelector('#grows .empty')?.textContent||''})).catch(()=>null);
    await page.evaluate(async()=>{await Promise.allSettled(MV.wins.map(w=>mvStopWin(w)));MV.wins=[];MV.on=false;}).catch(()=>{});
    await browser.close();proxy.closeAllConnections();await new Promise(resolve=>proxy.close(resolve));await pause(1500);const after=await api('status');report.after={tuners:after.tuners.used,sessions:after.sessions.length,recordings:after.recordings.length};
    fs.writeFileSync(out,JSON.stringify(report,null,2));
  }
})().catch(error=>{report.failure=error.stack;fs.writeFileSync(out,JSON.stringify(report,null,2));console.error(error);process.exitCode=1;});
