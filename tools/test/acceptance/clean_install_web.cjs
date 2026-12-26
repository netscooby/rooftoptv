const {chromium}=require('playwright');
const fs=require('fs'),path=require('path'),assert=require('node:assert/strict');
const base=process.argv[2],guide=process.argv[3]||'4.1',out=path.resolve(process.argv[4]||path.join(__dirname,'../.work/clean-install'));
assert(base,'Pass the test-server URL explicitly');fs.mkdirSync(out,{recursive:true});
const pause=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const result={base,errors:[]}; let p,b,created;
 async function data(url){const r=await p.request.get(base+url);assert.equal(r.status(),200,url);return r.json()}
 async function waitItem(check,timeout=60000){const until=Date.now()+timeout;while(Date.now()<until){const d=await data('/api/dvr');const it=d.items.find(x=>x.id===created);if(it&&check(it))return it;await pause(1000)}throw new Error('DVR state timeout')}
 async function control(id){await p.evaluate(()=>showBar());await p.locator(id).click()}
 function sample(){return p.locator('#v').evaluate(v=>({time:v.currentTime,paused:v.paused,width:v.videoWidth,height:v.videoHeight,ready:v.readyState,frames:v.getVideoPlaybackQuality().totalVideoFrames,audioBytes:v.webkitAudioDecodedByteCount||0,duration:v.duration,seekEnd:v.seekable.length?v.seekable.end(v.seekable.length-1):null}))}
 try{
 b=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXE||(process.platform==='win32'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe':undefined),args:['--autoplay-policy=no-user-gesture-required']});
 p=await b.newPage({viewport:{width:1280,height:900}});p.setDefaultTimeout(30000);
 p.on('pageerror',e=>result.errors.push(e.message));
 await p.goto(base+'/config.html');await p.waitForSelector('#f-use_vaapi');
 assert.equal(await p.locator('#f-use_vaapi').isChecked(),false);
 assert.equal(await p.locator('#f-recordings_require_mount').isChecked(),false);
 assert.equal(await p.locator('#f-recordings_mount').inputValue(),'');
 assert.equal(await p.locator('#f-recordings_dir').inputValue(),'/var/lib/rooftoptv/recordings');
 result.settingsFields=await p.locator('.row label').count();assert.equal(result.settingsFields,28);
 await p.screenshot({path:path.join(out,'settings.png'),fullPage:true});
 await p.goto(base+'/');await p.waitForSelector('#grows .gcell');
 result.guideRows=await p.locator('#grows .grow').count();result.guideCells=await p.locator('#grows .gcell').count();
 await p.screenshot({path:path.join(out,'guide.png'),fullPage:true});
 await p.locator('.grow[data-g="'+guide+'"] .glabel').click();
 await p.waitForFunction(()=>document.querySelector('#v').videoWidth>0&&document.querySelector('#v').readyState>=2&&!document.querySelector('#v').paused,null,{timeout:120000});
 const live1=await sample();await pause(5000);const live2=await sample();
 assert(live2.frames>live1.frames&&live2.time>live1.time,'live frames/time advance');
 result.live={first:live1,second:live2};await p.screenshot({path:path.join(out,'live.png')});
 await control('#pp');await p.waitForFunction(()=>document.querySelector('#v').paused);
 const paused=await sample();await pause(1500);assert(Math.abs((await sample()).time-paused.time)<0.1,'pause holds time');
 await control('#pp');await pause(12000);const beforeSeek=await sample();
 await control('#back');await pause(700);const afterSeek=await sample();assert(afterSeek.time<beforeSeek.time-3,'15-second rewind changes position');
 await control('#golive');await pause(1500);result.timeshift={beforeSeek,afterSeek,afterLive:await sample()};
 const response=p.waitForResponse(r=>r.url().endsWith('/api/dvr/record')&&r.request().method()==='POST');
 await control('#rec');const recorded=await(await response).json();assert(recorded.item?.id,JSON.stringify(recorded));created=recorded.item.id;result.recordingId=created;
 await waitItem(it=>it.status==='recording'&&it.bytes>0);await pause(16000);
 await control('#rec');await p.getByRole('button',{name:'Stop recording',exact:true}).click();
 const finished=await waitItem(it=>it.status==='done');assert(finished.dur>=10,'usable recording duration');result.recording=finished;
 await control('#stop');
 await p.locator('#menu-toggle').click();await p.locator('#recbtn').click();await p.locator('#rtab-rec').click();
 for(let i=0;i<3;i++){
   if(await p.evaluate(()=>playMode==='rec'))break;
   const row=p.locator('#rbody .rrow').first();await row.waitFor();await row.click();await pause(700);
 }
 await p.waitForFunction(()=>playMode==='rec'&&document.querySelector('#v').videoWidth>0&&document.querySelector('#v').readyState>=2,null,{timeout:60000});
 const rec1=await sample();await pause(4000);const rec2=await sample();assert(rec2.frames>rec1.frames&&rec2.time>rec1.time,'recording frames/time advance');
 await p.evaluate(()=>showBar());await p.locator('#seek').evaluate(e=>{e.value='500';e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}))});
 await pause(1500);result.recordingPlayback={first:rec1,second:rec2,afterSeek:await sample()};
 await p.screenshot({path:path.join(out,'recording.png')});await control('#stop');
 await p.goto(base+'/status.html');await p.waitForTimeout(1000);await p.screenshot({path:path.join(out,'status.png'),fullPage:true});
 assert.deepEqual(result.errors,[]);result.pass=true;
 console.log('PASS real browser: guide/settings, live moving video, pause/rewind/Live, immediate recording, Completed library playback/seek');
 }catch(e){result.error=e.stack;throw e}
 finally{
  if(p){try{await p.evaluate(()=>{if(typeof stopPlayback==='function')stopPlayback()})}catch{}}
  if(p&&created){try{const d=await data('/api/dvr');if(d.items.find(x=>x.id===created)?.status==='recording')await p.request.post(base+'/api/dvr/cancel/'+created)}catch{}}
  if(b)await b.close();fs.writeFileSync(path.join(out,'browser-result.json'),JSON.stringify(result,null,2));
 }
})().catch(e=>{console.error(e);process.exitCode=1});
