const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined)});
  try {
    const page = await browser.newPage();
    let reads = 0, writes = 0, fail = false;
    const states = ['ready', 'queued', 'running', 'skipped', 'paused', 'failed', 'cancelled', 'unknown'];
    let log = Array.from({length:55}, (_, i) => ({id:'synthetic_' + i, title:i === 0 ? '<b>Synthetic recording</b>' : 'Synthetic recording ' + i,
      timestamp:1000-i, state:states[i % states.length], marker_count:0, progress:42, note:i === 5 ? 'Synthetic failure' : ''}));
    await page.route('http://fixture/**', async route => {
      const req = route.request(), url = req.url();
      if (url.endsWith('/api/lineup')) return route.fulfill({json:[]});
      if (url.endsWith('/api/config')) return route.fulfill({json:{items:[
        {key:'commercial_enabled', group:'Commercial analysis', label:'Analyze commercials', type:'bool', value:false, default:false, help:'Synthetic setting'},
        {key:'guide', group:'Guide', label:'Guide', type:'bool', value:false, default:false, help:''}
      ], path:'/fixture/config.json', writable:true, pending_restart:[], can_restart:false}});
      if (url.endsWith('/api/commercials')) {
        if (req.method() !== 'GET') writes++;
        reads++;
        return route.fulfill({status:fail ? 503 : 200, json:fail ? {error:'Synthetic unavailable'} : {enabled:false, available:true, log}});
      }
      return route.fulfill({body:fs.readFileSync(path.join(__dirname, '../../web/config.html'), 'utf8'), contentType:'text/html'});
    });
    await page.goto('http://fixture/config.html');
    const button = page.getByRole('button', {name:'View log', exact:true});
    await button.waitFor();
    assert.equal(reads, 0);
    assert.equal(await page.locator('#commercial-jobs').count(), 0);
    assert.equal(await button.evaluate(b => b.parentElement.nextElementSibling.textContent), 'Guide');
    await button.click();
    const rows = page.locator('#commercial-log-entries li');
    await page.waitForFunction(() => document.querySelectorAll('#commercial-log-entries li').length === 50);
    assert.equal(await rows.first().locator('strong').textContent(), '<b>Synthetic recording</b>');
    for (const text of ['Complete - 0 markers', 'Queued', 'Processing 42% complete', 'Skipped - Service not enabled', 'Paused while streaming or recording', 'Failed - Synthetic failure', 'Canceled', 'No analysis recorded']) {
      assert.ok((await rows.allTextContents()).some(row => row.includes(text)), text);
    }
    const desktop = await rows.first().evaluate(row => {
      const boxes = [...row.children].map(child => child.getBoundingClientRect());
      const dialog = document.querySelector('#commercial-log');
      return {height:row.getBoundingClientRect().height, tops:boxes.map(box => box.top), scrolls:dialog.scrollHeight > dialog.clientHeight};
    });
    assert.ok(desktop.height < 40, 'Ordinary desktop entries use a compact row');
    assert.ok(Math.max(...desktop.tops) - Math.min(...desktop.tops) < 4, 'Title, time and status share a desktop row');
    assert.ok(desktop.scrolls, 'The bounded dialog scrolls with 50 entries');
    await page.locator('#commercial-log').evaluate(dialog => { dialog.scrollTop = dialog.scrollHeight; });
    assert.ok(await rows.last().evaluate(row => {
      const dialog = document.querySelector('#commercial-log').getBoundingClientRect();
      const rect = row.getBoundingClientRect();
      return rect.bottom <= dialog.bottom && rect.top >= dialog.top;
    }), 'The final entry is reachable by scrolling');
    await page.setViewportSize({width:390, height:700});
    await page.locator('#commercial-log').evaluate(dialog => { dialog.scrollTop = 0; });
    const mobile = await rows.first().evaluate(row => {
      const title = row.querySelector('strong').getBoundingClientRect();
      const status = row.querySelector('.commercial-log-result').getBoundingClientRect();
      const dialog = document.querySelector('#commercial-log');
      return {wraps:status.top >= title.bottom, fits:dialog.scrollWidth <= dialog.clientWidth};
    });
    assert.ok(mobile.wraps && mobile.fits, 'Mobile status wraps without horizontal scrolling');
    if (process.env.LOG_SCREENSHOT) await page.screenshot({path:process.env.LOG_SCREENSHOT});
    await page.setViewportSize({width:1280, height:720});
    log = [];
    await page.evaluate(() => commercialStatus());
    assert.equal(await rows.first().textContent(), 'No completed recordings to report.');
    fail = true;
    await page.evaluate(() => commercialStatus());
    assert.equal(await page.locator('#commercial-status').textContent(), 'Synthetic unavailable');
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#commercial-log').evaluate(d => d.open), false);
    const before = reads;
    await page.evaluate(() => commercialStatus());
    assert.equal(reads, before);
    await button.click();
    await page.getByRole('button', {name:'Close', exact:true}).click();
    assert.equal(writes, 0);
    await page.setViewportSize({width:390, height:700});
    await button.click();
    assert.ok(await page.locator('#commercial-log').evaluate(d => d.getBoundingClientRect().width <= innerWidth));
    console.log('PASS commercial log: placement, read-only, limit, statuses, safe titles, refresh, errors, close, compact desktop rows, scrolling and mobile wrapping');
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
