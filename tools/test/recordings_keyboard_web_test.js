// Keyboard-only paths through the actual library UI. All APIs are intercepted.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const html = fs.readFileSync(path.join(__dirname,'../../web/index.html'),'utf8');
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined)});
  try {
    for (const width of [1280,390]) {
      const page = await browser.newPage({viewport:{width,height:900}}), errors=[], writes=[];
      page.setDefaultTimeout(7000);
      page.on('pageerror', e => errors.push(e.message));
      const item = id => ({id,title:'Show',sub:'Episode '+id,desc:'Description',status:'done',start:100,end:700,guide:'5.1',name:'Fixture',dur:600,pos:0,bytes:1000,url:'/rec/'+id+'/index.m3u8'});
      await page.route('http://fixture/**', route => {
        const u = new URL(route.request().url());
        if (route.request().method()!=='GET') writes.push(u.pathname);
        if (u.pathname==='/api/dvr') return route.fulfill({json:{items:[item('first'),item('second')],series:[],disk:null}});
        if (u.pathname==='/api/lineup') return route.fulfill({json:[]});
        if (u.pathname==='/api/guide') return route.fulfill({json:{channels:{}}});
        if (u.pathname.startsWith('/api/')) return route.fulfill({json:{}});
        return route.fulfill({body:u.pathname==='/'?html:'',contentType:u.pathname==='/'?'text/html':'text/javascript'});
      });
      await page.goto('http://fixture/');
      // Reach Menu with Tab, then Recordings using arrows; no mouse or .click().
      for (let i=0;i<40 && !(await page.evaluate(()=>document.activeElement.id==='menu-toggle'));i++) await page.keyboard.press('Tab');
      assert.equal(await page.evaluate(()=>document.activeElement.id),'menu-toggle');
      await page.keyboard.press('Enter');
      for (let i=0;i<20 && !(await page.evaluate(()=>document.activeElement.id==='recbtn'));i++) await page.keyboard.press('ArrowDown');
      assert.equal(await page.evaluate(()=>document.activeElement.id),'recbtn');
      await page.keyboard.press('Enter');
      await page.waitForFunction(()=>layers.includes(recsLayer)&&recsLayer.rows().length===1);
      await page.keyboard.press('Enter'); // Enter title group.
      await page.waitForFunction(()=>R.group==='show');
      await page.keyboard.press('Enter'); // Open first recording's details.
      await page.waitForFunction(()=>topLayer()===dlgLayer);
      assert.match(await page.locator('#dlg').innerText(),/Episode first/);
      await page.keyboard.press('Escape');
      await page.keyboard.press('ArrowDown'); await page.keyboard.press('Enter');
      await page.waitForFunction(()=>topLayer()===dlgLayer);
      assert.match(await page.locator('#dlg').innerText(),/Episode second/);
      await page.keyboard.press('Escape');
      // Header navigation must not leave Enter bound to a stale category button.
      await page.keyboard.press('ArrowUp'); await page.keyboard.press('ArrowUp');
      assert.equal(await page.evaluate(()=>R.zone),'head');
      await page.keyboard.press('ArrowRight'); await page.keyboard.press('Enter');
      await page.keyboard.press('ArrowLeft'); await page.keyboard.press('Enter');
      await page.keyboard.press('ArrowDown'); await page.keyboard.press('Enter');
      await page.waitForFunction(()=>R.group==='show');
      await page.keyboard.press('Enter');
      await page.waitForFunction(()=>topLayer()===dlgLayer);
      await page.keyboard.press('Escape');
      // A timer refresh must preserve logical selection and actual focus.
      await page.evaluate(()=>loadDvr());
      await page.keyboard.press('Enter');
      await page.waitForFunction(()=>topLayer()===dlgLayer);
      assert.deepEqual(writes,[]); assert.deepEqual(errors,[]);
      console.log('PASS keyboard-only recordings at '+width+': Menu, groups, details, return, header categories and refresh; no incidental playback');
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
