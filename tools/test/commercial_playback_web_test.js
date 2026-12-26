// Actual player UI with intercepted APIs/media. No tuner, real recording or deployment.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../../web/index.html'), 'utf8');
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
  try {
    for (const width of [1280, 420]) {
      const page = await browser.newPage({viewport:{width,height:900}}), errors = [], requests = [];
      page.on('pageerror', e => errors.push(e.message));
      const recording = {id:'fixture', title:'Fixture Show', sub:'Episode', desc:'Program description.', status:'done', start:100, started:100,
        end:700, guide:'5.1', name:'Fixture', dur:600, pos:0, bytes:1000, url:'/rec/fixture/index.m3u8',
        export:{state:'ready',url:'/export/fixture.mp4',name:'fixture.mp4'}, commercial:{state:'ready',marker_count:2}};
      let markers = [{id:'first',start:100,end:130},{id:'second',start:200,end:240}];
      await page.route('http://fixture/**', async route => {
        const url = new URL(route.request().url()); requests.push(url.pathname);
        if (url.pathname === '/api/dvr') return route.fulfill({json:{items:[recording],series:[],disk:null}});
        if (url.pathname === '/api/dvr/commercials/fixture') {
          return route.fulfill({json:{state:'ready',markers}});
        }
        if (url.pathname === '/api/lineup') return route.fulfill({json:[]});
        if (url.pathname === '/api/guide') return route.fulfill({json:{channels:{}}});
        if (url.pathname.startsWith('/api/')) return route.fulfill({json:{}});
        return route.fulfill({body:url.pathname==='/'?html:'',contentType:url.pathname==='/'?'text/html':'text/javascript'});
      });
      await page.goto('http://fixture/');
      await page.evaluate(() => openRecs());
      await page.waitForFunction(() => dvr.items.length === 1);
      await page.locator('#rbody .rrow').click(); // Title group.
      assert.equal(await page.locator('#rbody [aria-label="Ready to download"]').count(),1);
      assert.equal(await page.locator('#rbody [aria-label="Commercial analysis complete"]').count(),1);
      assert.equal(await page.locator('#rbody .exp, #rbody .del').count(),0);
      await page.locator('#rbody .rrow').click();
      assert.match(await page.locator('#dlg').innerText(), /Program description/);
      assert.match(await page.locator('#dlg').innerText(), /Export: Ready to download/);
      assert.match(await page.locator('#dlg').innerText(), /Commercial analysis: Complete/);
      assert.equal(await page.evaluate(() => playMode), 'live');
      assert.equal(requests.some(p => p.startsWith('/api/rping/') || p.startsWith('/api/dvr/commercials/')), false);
      assert.match(await page.locator('#dlg button.fx').innerText(), /Play/);
      if (process.env.PLAYBACK_SHOT_DIR) { fs.mkdirSync(process.env.PLAYBACK_SHOT_DIR,{recursive:true}); await page.screenshot({path:path.join(process.env.PLAYBACK_SHOT_DIR,'recording-dialog-'+width+'.png')}); }
      await page.keyboard.press('Escape');
      // The same dialog supports resumed recordings and keeps the existing details.
      recording.pos = 60;
      await page.evaluate(async () => { await loadDvr(); recAction(dvr.items[0]); });
      assert.match(await page.locator('#dlg').innerText(), /Resume from.*Start from the beginning/s);
      // Confirmation is still required; merely opening it does not delete.
      await page.locator('#dlg button').filter({hasText:/^Delete$/}).click();
      assert.match(await page.locator('#dlg').innerText(), /Delete this recording/);
      assert.equal(requests.some(p => p.includes('/delete/')),false);
      await page.keyboard.press('Escape');
      // Synthetic media avoids decoding or a playback heartbeat. Exercise real key routing.
      await page.evaluate(() => {
        while (layers.length) popLayer(topLayer()); playMode='rec'; recItem=dvr.items[0];
        Object.defineProperties(v, {currentTime:{configurable:true,writable:true,value:110},
          seekable:{configurable:true,value:{length:1,start:()=>0,end:()=>600}}, error:{configurable:true,value:null}, ended:{configurable:true,value:false}});
        setViewMode('theater',false); hideBar(); startCommercialPlayback(recItem);
      });
      await page.waitForFunction(() => commercialPlayback.markers.length === 2);
      assert.equal(await page.locator('#commercial-prompt').isVisible(),true);
      if (process.env.PLAYBACK_SHOT_DIR) await page.screenshot({path:path.join(process.env.PLAYBACK_SHOT_DIR,'commercial-prompt-'+width+'.png')});
      await page.keyboard.press('Enter');
      assert.equal(await page.evaluate(() => barShown()),true);
      assert.equal(await page.locator('#commercial-prompt').isVisible(),false);
      await page.keyboard.press('ArrowDown');
      assert.equal(await page.evaluate(() => barShown()),false);
      assert.equal(await page.locator('#commercial-prompt').isVisible(),true);
      await page.keyboard.press('ArrowLeft');
      assert.equal(await page.locator('#commercial-prompt').isVisible(),false);
      await page.keyboard.press('Enter'); await page.keyboard.press('ArrowDown');
      assert.equal(await page.locator('#commercial-prompt').isVisible(),false); // Dismissal survives menu.
      await page.evaluate(() => { v.currentTime=90; v.dispatchEvent(new Event('timeupdate')); v.currentTime=110; v.dispatchEvent(new Event('timeupdate')); });
      assert.equal(await page.locator('#commercial-prompt').isVisible(),false); // And rewinding.
      await page.evaluate(() => { v.currentTime=210; v.dispatchEvent(new Event('timeupdate')); });
      assert.equal(await page.locator('#commercial-prompt').isVisible(),true); // Next break is independent.
      await page.keyboard.press('ArrowRight');
      assert.equal(await page.evaluate(() => v.currentTime),240);
      assert.equal(await page.evaluate(() => barShown()),false);
      await page.keyboard.press('ArrowLeft'); await page.keyboard.press('ArrowRight');
      assert.equal(await page.evaluate(() => barShown()),false); // Outside a break, arrows do not open controls.
      // Updated offsets are supplied by the read-only endpoint, not written into metadata.
      markers = [{id:'first',start:101,end:129},{id:'second',start:201,end:238}];
      await page.waitForFunction(() => commercialPlayback.markers[1]?.end === 238, null, {timeout:15000});
      await page.evaluate(() => { v.currentTime=210; v.dispatchEvent(new Event('timeupdate')); });
      await page.locator('#commercial-skip').click();
      assert.equal(await page.evaluate(() => v.currentTime),238);
      // Do not truncate a skip to an unavailable endpoint.
      await page.evaluate(() => {
        v.currentTime=210;
        Object.defineProperty(v, 'seekable', {configurable:true,value:{length:1,start:()=>0,end:()=>220}});
        v.dispatchEvent(new Event('timeupdate'));
      });
      await page.keyboard.press('ArrowRight');
      assert.equal(await page.evaluate(() => v.currentTime),210);
      assert.match(await page.locator('#toast').innerText(), /not seekable/);
      // Menu has priority over commercial arrows; Down from Recent then hides it.
      await page.evaluate(() => {
        resetCommercialPlayback(); playMode='live'; recItem=null; current='1.1';
        channels=[{guide:'2.1',name:'Recent',fav:true}]; recentHistory=['2.1']; showBar();
      });
      await page.keyboard.press('ArrowDown');
      assert.equal(await page.evaluate(() => mainLayer.barRow),'recent');
      assert.equal(await page.evaluate(() => barShown()),true);
      await page.keyboard.press('ArrowDown');
      assert.equal(await page.evaluate(() => barShown()),false);
      assert.equal(requests.some(p => p.startsWith('/api/rping/')),false);
      assert.deepEqual(errors,[]);
      console.log('PASS commercial playback UI at width '+width+': recording dialog/status, no incidental activity, menu priority, Down, skip, dismissal, rewind, next break and refreshed offsets');
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode=1; });
