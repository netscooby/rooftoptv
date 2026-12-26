// Slow-start cancellation and page departure use synthetic server responses.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined)});
  try {
    for (const action of ['stop', 'retry-stop', 'leave']) {
      const page = await browser.newPage();
      let releaseStart, markStarted, owner, stops = 0, polls = 0;
      const started = new Promise(resolve => {markStarted = resolve;});
      const gate = new Promise(resolve => {releaseStart = resolve;});
      const result = cancelled => ({token:owner, running:!cancelled, cancelled, rows:[], error:'', cleanup_failed:false});
      await page.route('http://fixture/**', async route => {
        const req = route.request(), url = new URL(req.url());
        assert.equal(url.search, '', 'No token may be placed in a URL');
        if (url.pathname === '/api/hdhr/lineup') return route.fulfill({json:[{guide:'1.1', name:'Synthetic One'}]});
        if (url.pathname === '/api/hdhr/stop') {
          assert.equal(req.postDataJSON().token, owner); stops++;
          if (action === 'retry-stop' && stops === 1) return route.abort();
          return route.fulfill({json:result(true)});
        }
        if (url.pathname === '/api/hdhr/scan' && req.method() === 'POST') {
          owner = req.postDataJSON().token; assert.match(owner, /^[0-9a-f]{32}$/); markStarted();
          await gate; return route.fulfill({json:result(false)}).catch(() => {});
        }
        if (url.pathname === '/api/hdhr/scan') {
          assert.equal(req.headers()['x-rooftoptv-scan-token'], owner); polls++;
          return route.fulfill({json:result(true)});
        }
        if (url.pathname === '/departed') return route.fulfill({body:'Synthetic destination', contentType:'text/html'});
        const file = path.join(__dirname, '../../web', url.pathname.slice(1));
        return route.fulfill({body:fs.readFileSync(file), contentType:file.endsWith('.js') ? 'application/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html'});
      });
      await page.goto('http://fixture/hdhr-scan.html');
      await page.getByLabel('1.1 · Synthetic One').check();
      await page.getByRole('button', {name:'Scan selected', exact:true}).click();
      await started;
      if (action !== 'leave') {
        await page.getByRole('button', {name:'Stop scan', exact:true}).click();
        while (!stops) await page.waitForTimeout(10);
        if (action === 'retry-stop') {
          await page.locator('#message').filter({hasText:/Failed|failed|Network|network/}).waitFor();
          assert.ok(await page.getByRole('button', {name:'Stop scan', exact:true}).isEnabled());
          await page.getByRole('button', {name:'Stop scan', exact:true}).click();
        }
        releaseStart();
        await page.getByText('Stopped · 0/0 stations processed', {exact:true}).waitFor();
        assert.ok(stops >= 2, 'Pending Stop is repeated when startup returns');
      } else {
        await page.goto('http://fixture/departed');
        for (let n = 0; !stops && n < 100; n++) await page.waitForTimeout(20);
        assert.ok(stops >= 1, 'Page departure sends cancellation before a start token response');
        releaseStart();
      }
      assert.equal(polls, 0, 'Canceled startup must not begin polling/renewing the lease');
      await page.close();
      console.log('PASS scan cancellation during startup: ' + action);
    }
  } finally {await browser.close();}
})().catch(error => {console.error(error); process.exitCode = 1;});
