const {chromium}=require('playwright');const fs=require('node:fs');
// Run only against quality_fixture.py with --nextgen-tools.
const base=process.env.QUALITY_BASE||'http://127.0.0.1:18886';const targetChannel=process.env.NEXTGEN_CHANNEL||'111.1';const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function api(path,body){const r=await fetch(base+'/api/'+path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});const d=await r.json();if(!r.ok)throw Error(JSON.stringify(d));return d}
(async()=>{
 const b=await chromium.launch({headless:true,executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',args:['--autoplay-policy=no-user-gesture-required']});const p=await b.newPage();const evidence=[];let recording;
 try{
  const config=await api('config');if(!config.path.endsWith('/acceptance/config.json'))throw Error('Disposable fixture required');await p.goto(base);await p.waitForFunction(()=>typeof tune==='function');
  await p.evaluate(targetChannel=>{lset('captionChoice','auto');tune(targetChannel);setViewMode('theater')},targetChannel);
  await p.waitForFunction(()=>hls?.levels?.length===3&&ccTracks(v).some(t=>t.cues?.length),{},{timeout:90000});
  evidence.push({live:await p.evaluate(()=>({tracks:ccTracks(v).map(t=>({label:t.label,cues:t.cues?.length,active:[...(t.activeCues||[])].map(c=>c.text)})),position:v.currentTime}))});
  const now=Date.now()/1000;recording=(await api('dvr/record',{guide:targetChannel,ps:now,pe:now+120,t:'NextGen caption retention acceptance',now:true})).item;
  await pause(18000);await p.evaluate(()=>teardown(true));await pause(10000);
  await api('dvr/cancel/'+recording.id,{});
  let item;
  for(let i=0;i<120;i++){item=(await api('dvr')).items.find(x=>x.id===recording.id);if(item?.status==='done')break;await pause(250)}
  if(item?.status!=='done'||!item.url.includes('captions-master'))throw Error(JSON.stringify(item));
  await p.evaluate(item=>playRecording(item,true),item);
  await p.waitForFunction(()=>v.readyState>=2&&ccTracks(v).some(t=>t.cues?.length),{},{timeout:30000});
  const before=await p.evaluate(()=>({position:v.currentTime,tracks:ccTracks(v).map(t=>({label:t.label,cues:t.cues?.length}))}));
  await p.evaluate(()=>{v.currentTime=(v.seekable.start(0)+v.seekable.end(0))/2});
  await p.waitForFunction(()=>!v.seeking&&v.readyState>=2);
  const after=await p.evaluate(()=>({position:v.currentTime,active:ccTracks(v).flatMap(t=>[...(t.activeCues||[])].map(c=>c.text)),width:v.videoWidth,audioBytes:v.webkitAudioDecodedByteCount,levels:hls.levels.length}));
  if(after.levels!==1)throw Error('Completed recording exposed adaptive ladder');
  evidence.push({recording:item.id,url:item.url,before,after});
  await p.screenshot({path:'tools/test/.work/nextgen-integrated-captions.png'});
  console.log(JSON.stringify(evidence,null,2));
 }finally{if(recording)await api('dvr/cancel/'+recording.id,{}).catch(()=>{});await p.evaluate(()=>teardown(true)).catch(()=>{});await b.close();fs.writeFileSync(process.env.NEXTGEN_CAPTION_OUTPUT||'tools/test/.work/nextgen-caption-acceptance.json',JSON.stringify(evidence,null,2))}
})().catch(e=>{console.error(e);process.exitCode=1});
