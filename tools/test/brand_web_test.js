const {chromium}=require('playwright');
const {fixtureBrowserArgs}=require('./browser_fixture_network');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..'),out=path.join(root,'tools/test/.work/brand-smoke');
fs.mkdirSync(out,{recursive:true});
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXE||(process.platform==='win32'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe':undefined),args:fixtureBrowserArgs()});
 try{
  for(const width of [1280,768,390]){
   const page=await browser.newPage({viewport:{width,height:800}});
   const errors=[];page.on('pageerror',e=>errors.push(e.message));
   await page.route('**/*',route=>{
    const u=new URL(route.request().url()),p=u.pathname;
    if(p.startsWith('/api/')){
     const now=Date.now()/1000;
     let data=p==='/api/lineup'?[{guide:'5.1',name:'Local fixture',fav:true,hd:true}]:
      p==='/api/guide'?{updated:1,channels:{'5.1':[{s:now-120,e:now+3600,t:'Synthetic local guide'}]}}:
      p==='/api/dvr'?{items:[],series:[],disk:{free:1e10,total:2e10}}:{};
     return route.fulfill({json:data});
    }
    const name=p==='/'?'index.html':p.slice(1);
    if(['index.html','config.html','status.html','brand-mark.svg','hls.min.js'].includes(name))return route.fulfill({body:fs.readFileSync(path.join(root,'web',name)),contentType:name.endsWith('.svg')?'image/svg+xml':name.endsWith('.js')?'application/javascript':'text/html'});
    return route.abort();
   });
   await page.goto('http://rooftoptv.test/');
   await page.locator('#ghead h1').waitFor();
   assert.equal(await page.title(),'Rooftop TV');
   assert.equal(await page.locator('#ghead h1').innerText(),'Rooftop TV');
   await page.waitForFunction(()=>document.querySelector('.brand img').naturalWidth>0);
   assert.ok(await page.locator('.brand img').isVisible());
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
   assert.deepEqual(errors,[]);
   await page.screenshot({path:path.join(out,`web-${width}.png`)});
   console.log(`PASS Rooftop TV branding, roofline asset, title, no horizontal overflow or JS exceptions at ${width}px`);
   await page.close();
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
