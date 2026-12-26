const {chromium} = require('playwright');
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
(async () => {
 const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || (process.platform==='win32'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe':undefined)});
 try {
  const page = await browser.newPage(); const errors=[]; page.on('pageerror',e=>errors.push(String(e)));
  let saves=0, preparations=0, mode='needs', resolveCheck;
  const fields = [
   {key:'recordings_dir', type:'path', value:'/srv/recordings/rooftoptv'},
   {key:'recordings_mount',type:'path_or_empty',value:'/srv/recordings'},
   {key:'recordings_require_mount',type:'bool',value:true}
  ].map(f=>({...f,default:f.value,label:f.key,group:'Storage',help:'',restart:true}));
  await page.route('http://fixture/**',async route=>{
   const req=route.request(), url=new URL(req.url());
   if(url.pathname==='/api/lineup')return route.fulfill({json:[]});
   if(url.pathname==='/api/config'){
    if(req.method()==='POST'){saves++;for(const [key,value]of Object.entries(req.postDataJSON()))fields.find(f=>f.key===key).value=value;}
    const view={items:fields,writable:true,pending_restart:[],can_restart:false};
    return route.fulfill({json:req.method()==='POST'?{view,applied:[]}:view});
   }
   if(url.pathname==='/api/recording-folder/check'){
    if(mode==='slow')await new Promise(r=>{resolveCheck=r});
    return route.fulfill({json:mode==='missing'?{ready:false,can_prepare:false,message:'Recording drive is not mounted'}:
     mode==='ready'||mode==='slow'?{ready:true,message:'Ready for recordings'}:{ready:false,can_prepare:true,message:'This folder needs preparation'}});
   }
   if(url.pathname==='/api/recording-folder/prepare'){
    preparations++; assert.equal(req.headers()['x-rooftoptv-action'],'prepare-folder');
    return route.fulfill({status:mode==='denied'?403:200,json:mode==='denied'?{error:'Administrator access required. Open settings through an SSH tunnel.'}:{ready:true,message:'Folder created and access verified'}});
   }
   return route.fulfill({body:fs.readFileSync(path.join(__dirname,'../../web/config.html')),contentType:'text/html'});
  });
  await page.goto('http://fixture/config.html');
  const folder=page.locator('#f-recordings_dir'),check=page.locator('#check-folder'),prepare=page.locator('#prepare-folder'),save=page.locator('#save'),result=page.locator('#folder-result');
  await folder.fill('/srv/recordings/rooftoptv/new'); assert.equal(await save.isDisabled(),true);
  await check.click(); await prepare.waitFor({state:'visible'}); assert.equal(await save.isDisabled(),true); assert.equal(saves,0);
  mode='denied'; await prepare.click(); await page.waitForFunction(()=>document.querySelector('#folder-result').textContent.includes('Administrator access'));assert.equal(await save.isDisabled(),true);
  mode='needs'; await check.click();await prepare.waitFor({state:'visible'});await prepare.click();
  await page.waitForFunction(()=>!document.querySelector('#save').disabled);assert.equal(await result.innerText(),'Folder created and access verified');assert.equal(saves,0);
  await folder.fill('/srv/recordings/rooftoptv/other');assert.equal(await save.isDisabled(),true);assert.equal(await prepare.isHidden(),true);
  mode='missing';await check.click();await page.waitForFunction(()=>document.querySelector('#folder-result').textContent==='Recording drive is not mounted');assert.equal(await prepare.isHidden(),true);assert.equal(await save.isDisabled(),true);
  mode='slow';await check.click();await page.waitForTimeout(50);await folder.fill('/srv/recordings/rooftoptv/latest');resolveCheck();await page.waitForFunction(()=>!document.querySelector('#check-folder').disabled);assert.equal(await save.isDisabled(),true,'stale result cannot verify an edited path');
  mode='ready';await check.click();await page.waitForFunction(()=>!document.querySelector('#save').disabled);await save.click();await page.waitForFunction(()=>document.querySelector('#msg').textContent.startsWith('Saved.'));
  assert.equal(saves,1);assert.equal(preparations,2);assert.deepEqual(errors,[]);
  console.log('PASS folder workflow: check, prepare, administrator denial, verification before save, mount failure, edited and stale result invalidation');
 } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
