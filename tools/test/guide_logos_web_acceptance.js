// Use copied guide metadata and real logo images; never open a tuner stream.
const {chromium}=require('playwright'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {fixtureBrowserArgs}=require('./browser_fixture_network');
const dir=process.argv[2];if(!dir)throw Error('Supply the local guide rehearsal directory');
const guide=JSON.parse(fs.readFileSync(path.join(dir,'guide-preview.json'))),lineup=JSON.parse(fs.readFileSync(path.join(dir,'lineup.json')));
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXE||(process.platform==='win32'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe':undefined),args:fixtureBrowserArgs()});
 try{
  for(const width of [1280,900,390]){
   const page=await browser.newPage({viewport:{width,height:850}}),errors=[];let watches=0;
   page.on('pageerror',e=>errors.push(e.message));
   await page.addInitScript(()=>localStorage.setItem('webStartup','guide'));
   await page.route('http://rooftoptv.test/**',route=>{
    const p=new URL(route.request().url()).pathname;
    if(p==='/')return route.fulfill({contentType:'text/html',body:fs.readFileSync('web/index.html','utf8')});
    if(p==='/hls.min.js')return route.fulfill({contentType:'application/javascript',body:fs.readFileSync('web/hls.min.js','utf8')});
    if(p.startsWith('/api/watch/'))watches++;
    const data=p==='/api/guide'?guide:p==='/api/lineup'?lineup:p==='/api/info'?{max_windows:4}:{items:[],series:[],disk:null};
    return route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   });
   await page.goto('http://rooftoptv.test/');
   await page.waitForFunction(()=>[...document.querySelectorAll('.grow .channel-logo')].some(i=>i.naturalWidth>0));
   await page.waitForTimeout(1000);
   const result=await page.evaluate(()=>({loaded:[...document.querySelectorAll('.grow .channel-logo')].filter(i=>i.naturalWidth>0).length,
    labels:[...document.querySelectorAll('.grow[data-g]')].map(r=>({guide:r.dataset.g,text:r.querySelector('.glabel').textContent}))}));
   assert.ok(result.loaded>0);for(const row of result.labels){const c=lineup.find(c=>c.guide===row.guide);assert.ok(row.text.includes(c.guide)&&row.text.includes(c.name));}
   assert.equal(await page.locator('.grow[data-g="2.1"] .callsign').evaluate(el=>el.scrollWidth<=el.clientWidth || getComputedStyle(el).display==='inline'),true,'Callsign should fit beside the logo');
   assert.equal(watches,0);assert.deepEqual(errors,[]);
   await page.screenshot({path:path.join(dir,'guide-logos-'+width+'.png')});
   console.log('PASS real feed logos at width '+width+': '+result.loaded+' images loaded; number/callsign retained; zero tunes');
   await page.close();
  }
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
