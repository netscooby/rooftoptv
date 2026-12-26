// Actual web UI with an intercepted DVR API. Never contacts a tuner or deletes real media.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../../web/index.html'), 'utf8');
const item = (id, title, status, start, more = {}) => ({id, title, status, start, end:start+3600,
  started:0, guide:'5.1', name:'Fixture', sub:'Episode '+id, note:'', dur:600, pos:60, bytes:1000, ...more});
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
  try {
    for (const width of [1280, 768, 390]) {
      const page = await browser.newPage({viewport:{width, height:800}});
      const errors=[]; page.on('pageerror', e => errors.push(e.message));
      let items = [item('old','  Show   One ','done',100), item('new','SHOW ONE','done',200),
        item('other','Other','done',150), item('future','show one','scheduled',500,{started:999}),
        item('sooner','SHOW ONE','scheduled',400), item('active','Show One','recording',300),
        item('failed','Show One','failed',250), item('partial','Show One','done',280,{note:'stopped early: fixture'})];
      const deleted=[];
      await page.route('http://fixture/**', async route => {
        const u = new URL(route.request().url());
        if (u.pathname.startsWith('/api/dvr/delete/')) {
          const id = u.pathname.split('/').pop(); deleted.push(id);
          if (id === 'old') return route.fulfill({status:500,json:{error:'fixture delete failure'}});
          items=items.filter(x=>x.id!==id); return route.fulfill({json:{ok:true}});
        }
        if (u.pathname === '/api/dvr') return route.fulfill({json:{items,series:[],disk:null}});
        if (u.pathname === '/api/lineup') return route.fulfill({json:[]});
        if (u.pathname === '/api/guide') return route.fulfill({json:{channels:{}}});
        if (u.pathname.startsWith('/api/')) return route.fulfill({json:{}});
        return route.fulfill({body:u.pathname==='/'?html:'',contentType:u.pathname==='/'?'text/html':'text/javascript'});
      });
      await page.goto('http://fixture/');
      await page.evaluate(() => openRecs());
      await page.waitForFunction(() => dvr.items.length === 8);
      assert.equal(await page.locator('#rbody .rrow').count(),2);
      assert.match(await page.locator('#rbody .rrow').first().innerText(), /Show\s+One.*7/i);
      await page.locator('#rbody .rrow').first().click();
      assert.equal(await page.locator('#rbody .rrow').count(),7);
      assert.equal(await page.locator('#rbody .del').count(),0);
      assert.match(await page.locator('#rbody').innerText(), /Completed with issues/);
      assert.deepEqual(await page.evaluate(()=>recsLayer.rows().map(x=>x.id)), ['future','sooner','active','partial','failed','new','old']);
      await page.locator('#rtab-up').click();
      await page.locator('#rbody .rrow').first().click();
      assert.deepEqual(await page.evaluate(()=>recsLayer.rows().map(x=>x.id)), ['future','sooner']);
      await page.locator('#rbody .rrow').first().click();
      assert.match(await page.locator('#dlg').innerText(), /Cancel recording/);
      await page.keyboard.press('Escape');
      await page.locator('#rtab-active').click(); await page.locator('#rbody .rrow').first().click();
      await page.locator('#rbody .rrow').first().click();
      assert.match(await page.locator('#dlg').innerText(), /Stop recording/);
      await page.keyboard.press('Escape');
      await page.locator('#rtab-rec').click();
      assert.match(await page.locator('#rbody .rrow').first().innerText(), /2/);
      await page.locator('#rselect').focus(); await page.keyboard.press('Enter');
      assert.equal(await page.evaluate(()=>R.selecting),true);
      await page.locator('#rbody input[type=checkbox]').first().check();
      assert.equal(await page.locator('#rdelete').innerText(),'Delete selected (2)');
      await page.locator('#rbody .open').first().click();
      await page.locator('#rbody input[type=checkbox]').first().uncheck();
      assert.equal(await page.locator('#rdelete').innerText(),'Delete selected (1)');
      await page.locator('#rselectall').click();
      await page.locator('#rdelete').click();
      assert.match(await page.locator('#dlg').innerText(), /Delete 2 recordings/);
      items.push(item('late','show one','done',600)); // Must not enter the confirmed batch.
      items.find(x=>x.id==='new').status='recording'; // Must be rejected on recheck.
      await page.locator('#dlg button').filter({hasText:/^Delete$/}).click();
      await page.waitForFunction(()=>!R.busy);
      assert.deepEqual(deleted,['old']);
      assert.match(await page.locator('#toast').innerText(), /Deleted 0 of 2.*Failed:.*new:.*old:/);
      assert.equal(items.some(x=>x.id==='late'),true);
      await page.locator('#rgroupback').click();
      await page.locator('#rselect').click();
      await page.locator('#rbody input[type=checkbox]').first().check();
      await page.locator('#rdelete').click();
      await page.locator('#dlg button').filter({hasText:/^Delete$/}).click();
      await page.waitForFunction(()=>!R.busy);
      assert.deepEqual(deleted,['old','late','old']);
      assert.match(await page.locator('#toast').innerText(), /Deleted 1 of 2/);
      await page.locator('#rtab-issues').click();
      assert.equal(await page.locator('#rbody .rrow').count(),2);
      assert.equal(await page.locator('#rbody .del').count(),0);
      assert.equal(await page.locator('#rselect').isVisible(),false);
      // Back restores the selected title and its own independently scrolled entries.
      items.push(...Array.from({length:35},(_,i)=>item('long-'+i,'Long Show','done',900-i)));
      items.push(...Array.from({length:30},(_,i)=>item('group-'+i,'Group '+i,'done',800-i)));
      await page.evaluate(async()=>{await loadDvr(); $('#rtab-rec').click(); enterRecGroup('long show'); R.id='long-30'; recsFocus();});
      const top = await page.locator('#rbody').evaluate(el=>el.scrollTop);
      assert.ok(top>0);
      await page.evaluate(()=>recAction(recsLayer.rows().find(it=>it.id==='long-30')));
      await page.keyboard.press('Escape');
      assert.equal(await page.evaluate(()=>R.group),'long show');
      assert.equal(await page.locator('#rbody').evaluate(el=>el.scrollTop),top);
      await page.keyboard.press('Escape');
      assert.equal(await page.evaluate(()=>R.id),'long show');
      await page.evaluate(()=>enterRecGroup('long show'));
      assert.equal(await page.evaluate(()=>R.id),'long-30');
      assert.equal(await page.locator('#rbody').evaluate(el=>el.scrollTop),top);
      assert.deepEqual(errors,[]);
      console.log('PASS recordings UI at width '+width+': grouping, counts, sorting, statuses, Stop/Cancel, selection, frozen confirmation, failures and Issues');
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
