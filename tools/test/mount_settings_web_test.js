// Real settings DOM and validation; fixture API preserves state across reloads.
const {chromium}=require('playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXE || (process.platform==='win32'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe':undefined)});
 try{
  const page=await browser.newPage();let posts=[];
  const fields=[
   {key:'recordings_dir',label:'Recordings folder',type:'path',value:'/var/lib/rooftoptv/recordings',default:'/var/lib/rooftoptv/recordings'},
   {key:'recordings_mount',label:'Recording drive mount point',type:'path_or_empty',value:'',default:''},
   {key:'recordings_require_mount',label:'Require a mounted drive',type:'bool',value:false,default:false}
  ].map(f=>({...f,group:'Rewind & recording',help:'Storage policy',restart:true}));
  await page.route('http://fixture/**',async route=>{
   const req=route.request(),pathname=new URL(req.url()).pathname;
   if(pathname==='/api/lineup')return route.fulfill({json:[]});
   if(pathname==='/api/recording-folder/check')return route.fulfill({json:{ready:true,message:'Ready for recordings'}});
   if(pathname==='/api/config'){
    if(req.method()==='POST'){
     const body=req.postDataJSON();posts.push(body);
     if(body.recordings_dir==='/denied/new')return route.fulfill({status:400,json:{error:'Recording storage was not saved',fields:{recordings_dir:'rooftoptv cannot create or use recordings folder: parent not writable'}}});
     for(const field of fields)if(Object.hasOwn(body,field.key))field.value=body[field.key];
    }
    const view={items:fields,path:'/fixture/config.json',writable:true,pending_restart:[],can_restart:false};
    return route.fulfill({json:req.method()==='POST'?{view,applied:[]}:view});
   }
   return route.fulfill({body:fs.readFileSync(path.join(__dirname,'../../web/config.html')),contentType:'text/html'});
  });
  await page.goto('http://fixture/config.html');
  const mount=page.locator('#f-recordings_mount'),requireMount=page.locator('#f-recordings_require_mount'),folder=page.locator('#f-recordings_dir'),save=page.getByRole('button',{name:'Save changes'});
  await mount.waitFor();assert.equal(await mount.inputValue(),'');assert.equal(await mount.evaluate(e=>e.required),false);
  await requireMount.check();assert.equal(await mount.evaluate(e=>e.required),true);
  assert.equal(await save.isDisabled(),true,'checked blank cannot be saved');
  await mount.fill('/mnt/dvr');await page.locator('#check-folder').click();await page.waitForFunction(()=>!document.querySelector('#save').disabled);await save.click();await page.waitForFunction(()=>document.querySelector('#msg').textContent.startsWith('Saved.'));
  await page.reload();await requireMount.waitFor();assert.equal(await requireMount.isChecked(),true);assert.equal(await mount.inputValue(),'/mnt/dvr');
  await requireMount.uncheck();await mount.fill('');await page.locator('#check-folder').click();await page.waitForFunction(()=>!document.querySelector('#save').disabled);await save.click();await page.waitForFunction(()=>document.querySelector('#msg').textContent.startsWith('Saved.'));
  assert.equal(posts.at(-1).recordings_mount,'');assert.equal(posts.at(-1).recordings_require_mount,false);
  await page.reload();await mount.waitFor();assert.equal(await mount.inputValue(),'');assert.equal(await requireMount.isChecked(),false);assert.equal(await mount.evaluate(e=>e.required),false);
  await folder.fill('/denied/new');await page.locator('#check-folder').click();await page.waitForFunction(()=>!document.querySelector('#save').disabled);await save.click();await page.locator('.row.bad[data-key="recordings_dir"]').waitFor();
  assert.match(await page.locator('.row.bad .err').innerText(),/rooftoptv.*parent not writable/);
  await page.reload();await folder.waitFor();assert.equal(await folder.inputValue(),'/var/lib/rooftoptv/recordings');
  console.log('PASS settings mount checkbox: optional blank off, required on, save/reload both ways, service-user folder errors and failed-save persistence');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
