const {chromium}=require('playwright');
const fs=require('fs'),path=require('path'),assert=require('node:assert/strict');
const base=process.argv[2],out=path.resolve(process.argv[3]||path.join(__dirname,'../.work/multiview'));
assert(base,'Pass the test-server URL explicitly');fs.mkdirSync(out,{recursive:true});
(async()=>{const result={errors:[]};let b,p;
 try{
  b=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXE||(process.platform==='win32'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe':undefined),args:['--autoplay-policy=no-user-gesture-required']});
  p=await b.newPage({viewport:{width:1280,height:900}});p.on('pageerror',e=>result.errors.push(e.message));
  await p.goto(base);await p.waitForSelector('#grows .gcell');
  await p.locator('#menu-toggle').click();await p.locator('#nav-multiview').click();
  await p.locator('.grow[data-g="4.1"] .glabel').click();
  await p.getByRole('button',{name:'Add Screen',exact:true}).click();
  await p.locator('.grow[data-g="4.2"] .glabel').click();
  await p.waitForFunction(()=>MV.wins.length===2&&MV.wins.every(w=>w.video.videoWidth>0&&!w.video.paused&&w.video.readyState>=2),null,{timeout:90000});
  const sample=()=>p.evaluate(()=>MV.wins.map(w=>({guide:w.guide,time:w.video.currentTime,frames:w.video.getVideoPlaybackQuality().totalVideoFrames,width:w.video.videoWidth,height:w.video.videoHeight})));
  result.first=await sample();await p.waitForTimeout(5000);result.second=await sample();
  assert(result.second.every((v,i)=>v.frames>result.first[i].frames&&v.time>result.first[i].time));
  await p.screenshot({path:path.join(out,'grid.png')});
  await p.evaluate(()=>mvMenu());await p.getByRole('button',{name:'Zoom',exact:true}).click();
  await p.waitForFunction(()=>!!MV.zoom);await p.locator('#mv-zoom-grid').click();
  await p.waitForFunction(()=>!MV.zoom);await p.evaluate(()=>mvMenu());
  await p.getByRole('button',{name:'Exit Multiview',exact:true}).click();
  await p.waitForFunction(()=>!MV.on);await p.evaluate(()=>stopPlayback());
  assert.deepEqual(result.errors,[]);result.pass=true;console.log('PASS real Multiview: two distinct channels advance frames, zoom/grid and exit');
 }catch(e){result.error=e.stack;throw e}
 finally{if(p)try{await p.evaluate(async()=>{if(MV.on)await mvExit(false);stopPlayback()})}catch{};if(b)await b.close();fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2))}
})().catch(e=>{console.error(e);process.exitCode=1});
